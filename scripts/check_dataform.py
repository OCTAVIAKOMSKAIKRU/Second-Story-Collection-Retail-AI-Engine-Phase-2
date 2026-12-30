"""Check that the Dataform project only builds inside its own product namespace, and that it reads clearly in GCP.

Every Second Story product owns one namespace, so two products' builds (or two pipelines for one product) can never
write into each other's tables:

    product   datasets               tables
    retail    ssc_retail_<layer>     retail_<thing>      this repo (the shop), in gtm-5vw2v855-zgezz
    home      homes_<layer>          homes_<thing>       Home Discovery's own warehouse/, same project
    finance   finance_<layer>        finance_<thing>     Finance MVP's own warehouse/, in its own project

Layers: raw, core, marts, assertions. ssc_shop_* belongs to another Dataform project ("second-story-warehouse") and
must never be a target here.

Two modes:
    python scripts/check_dataform.py                         # reads dataform/ directly (no Node needed)
    python scripts/check_dataform.py --compiled graph.json   # also checks `dataform compile --json` output

Exit 0 when clean; otherwise prints one line per problem and exits 1.
"""
import argparse
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATAFORM = ROOT / "dataform"
PRODUCTS = {"retail", "finance", "home"}
LAYERS = {"raw", "core", "marts", "assertions"}
OWNED_BY_OTHERS = ("ssc_shop_core", "ssc_shop_marts", "ssc_shop_assertions", "ssc_shop_raw")


def settings():
    """The few keys we need from workflow_settings.yaml (flat YAML, read without a YAML library)."""
    out, vars_ = {}, {}
    in_vars = False
    for line in (DATAFORM / "workflow_settings.yaml").read_text().splitlines():
        line = line.split("#", 1)[0].rstrip()
        if not line:
            continue
        m = re.match(r"^(\s*)([A-Za-z_]+):\s*(.*)$", line)
        if not m:
            continue
        indent, key, value = m.groups()
        value = value.strip().strip('"')
        if not indent:
            in_vars = key == "vars"
            if not in_vars:
                out[key] = value
        elif in_vars:
            vars_[key] = value
    out["vars"] = vars_
    return out


def dataset_ok(name, product):
    m = re.fullmatch(r"ssc_([a-z]+)_([a-z]+)", name or "")
    return bool(m) and m.group(1) == product and m.group(2) in LAYERS


def config_block(text):
    m = re.search(r"config\s*\{(.*?)\n\}", text, flags=re.S)
    return m.group(1) if m else ""


def check_sources(product):
    """Static checks on settings and .sqlx files."""
    problems = []
    s = settings()
    if s.get("vars", {}).get("product") != product:
        problems.append(f"workflow_settings.yaml: vars.product must be {product!r}")
    for key in ("defaultDataset", "defaultAssertionDataset"):
        if not dataset_ok(s.get(key), product):
            problems.append(f"workflow_settings.yaml: {key}={s.get(key)!r} is not ssc_{product}_<layer>")
    if s.get("defaultAssertionDataset") != f"ssc_{product}_assertions":
        problems.append(f"workflow_settings.yaml: assertions must go to ssc_{product}_assertions")

    for path in sorted((DATAFORM / "definitions").rglob("*.sqlx")):
        rel = path.relative_to(ROOT)
        text = path.read_text()
        cfg = config_block(text)
        if not path.stem.startswith(f"{product}_"):
            problems.append(f"{rel}: file (and so table) name must start with {product}_")
        kind = re.search(r'type:\s*"(\w+)"', cfg)
        kind = kind.group(1) if kind else ""
        schema = re.search(r'schema:\s*"([^"]+)"', cfg)
        if schema and not dataset_ok(schema.group(1), product):
            problems.append(f"{rel}: schema {schema.group(1)!r} is not ssc_{product}_<layer>")
        if not re.search(r'description:\s*"[^"]{20,}', cfg):
            problems.append(f"{rel}: needs a plain description (shown in the GCP console)")
        if kind in ("table", "incremental", "view"):
            labels = re.search(r"labels:\s*\{([^}]*)\}", cfg)
            if not labels or f'product: "{product}"' not in labels.group(1):
                problems.append(f'{rel}: labels must include product: "{product}"')
            if not labels or 'managed_by: "dataform"' not in labels.group(1):
                problems.append(f'{rel}: labels must include managed_by: "dataform"')
            if "columns: {" not in cfg:
                problems.append(f"{rel}: needs a columns block describing every output column")
        for ref in re.findall(r'ref\("([^"]+)"\)', text):
            if not ref.startswith(f"{product}_") and not _is_raw_source(ref):
                problems.append(f"{rel}: ref({ref!r}) is outside the {product} namespace")
        for other in OWNED_BY_OTHERS:
            if other in text:
                problems.append(f"{rel}: mentions {other}, which another project owns")
    return problems


RAW_TABLES = {"events", "orders", "order_items", "payments", "refunds", "fulfilments", "returns"}


def _is_raw_source(name):
    return name in RAW_TABLES


def check_compiled(graph, product):
    """Checks on `dataform compile --json`: where every action really lands."""
    problems = []
    s = settings()
    project, raw = s.get("defaultProject"), s["vars"].get("raw_dataset")
    for kind in ("tables", "assertions", "operations"):
        for action in graph.get(kind, []):
            t = action["target"]
            where = f"{t['schema']}.{t['name']}"
            if t.get("database") != project:
                problems.append(f"{where}: builds in project {t.get('database')!r}, not {project!r}")
            if not dataset_ok(t["schema"], product):
                problems.append(f"{where}: dataset is not ssc_{product}_<layer>")
            if kind == "assertions":
                if t["schema"] != f"ssc_{product}_assertions":
                    problems.append(f"{where}: assertions must land in ssc_{product}_assertions")
                if not (t["name"].startswith(f"{product}_") or t["name"].startswith(f"ssc_{product}_")):
                    problems.append(f"{where}: assertion name outside the {product} namespace")
            elif not t["name"].startswith(f"{product}_"):
                problems.append(f"{where}: table name must start with {product}_")
            if kind == "tables":
                desc = action.get("actionDescriptor", {})
                if len(desc.get("description", "")) < 20:
                    problems.append(f"{where}: no description")
                labels = action.get("bigquery", {}).get("labels", {})
                if labels.get("product") != product or labels.get("managed_by") != "dataform":
                    problems.append(f"{where}: labels must include product={product} and managed_by=dataform")
    for d in graph.get("declarations", []):
        t = d["target"]
        if t["schema"] != raw:
            problems.append(f"declared source {t['schema']}.{t['name']} is not in vars.raw_dataset ({raw})")
    return problems


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--compiled", help="path to `dataform compile --json` output")
    args = ap.parse_args(argv)
    product = settings()["vars"].get("product", "")
    if product not in PRODUCTS:
        print(f"vars.product {product!r} is not one of {sorted(PRODUCTS)}")
        return 1
    problems = check_sources(product)
    if args.compiled:
        problems += check_compiled(json.loads(Path(args.compiled).read_text()), product)
    for p in problems:
        print(p)
    if not problems:
        print(f"Dataform namespace check passed: everything builds in ssc_{product}_* as {product}_*.")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
