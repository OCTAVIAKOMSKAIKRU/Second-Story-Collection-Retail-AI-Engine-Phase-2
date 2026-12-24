"""Turn `dataform compile --json` into the BigQuery SQL a `dataform run` would execute, for a hand-run build.

Use it until the GCP Dataform repository and its schedule exist. It writes two scripts, tables first and
check views second, so a table build that fails stops before any check is replaced.

    dataform compile dataform --json > graph.json
    python scripts/check_dataform.py --compiled graph.json        # must pass first
    python scripts/dataform_build_sql.py graph.json out/           # writes out/1_tables.sql, out/2_checks.sql

Then run 1_tables.sql, then 2_checks.sql, in BigQuery (location africa-south1), and confirm with
db/bigquery/qa/retail_dataform_checks.sql: no check may say FAIL (NOT TESTED means it had no rows to check).

What it does, so the console reads clearly:
- tables get the model's description, partitioning, clustering and labels, plus data_class=synthetic while the
  source is the synthetic export (vars.raw_dataset), and repo=retail-ai-engine;
- every column gets its description in ONE statement per table (BigQuery rate-limits metadata updates per table);
- every check becomes a view in ssc_retail_assertions with a plain description; an empty view means it passed.
"""
import json
import re
import sys
from pathlib import Path


def lit(text):
    """A BigQuery string literal on one line."""
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'").replace("\n", " ") + "'"


def fq(target):
    return f"`{target['database']}.{target['schema']}.{target['name']}`"


def build_order(tables):
    """Tables in dependency order (each after the tables it reads)."""
    by_name = {fq(t["target"]): t for t in tables}
    done, order = set(), []

    def visit(t):
        key = fq(t["target"])
        if key in done:
            return
        done.add(key)
        for dep in t.get("dependencyTargets", []):
            if fq(dep) in by_name:
                visit(by_name[fq(dep)])
        order.append(t)

    for t in tables:
        visit(t)
    return order


def check_description(name):
    m = re.match(r"ssc_([a-z]+)_(core|marts)_([a-z_]+)_assertions_(uniqueKey|rowConditions)", name)
    if not m:
        return "Dataform check: lists the rows that break a rule. Empty means the check passed."
    what = ("the same key appearing twice" if m.group(4) == "uniqueKey"
            else "rows breaking a row rule or with a required value missing (column failing_row_condition says which)")
    return f"Check on ssc_{m.group(1)}_{m.group(2)}.{m.group(3)}: lists {what}. Empty means the check passed."


def main(graph_path, out_dir):
    graph = json.loads(Path(graph_path).read_text())
    raw = {d["target"]["schema"] for d in graph.get("declarations", [])}
    synthetic = any("synthetic" in s for s in raw)
    product = next(iter({t["target"]["schema"].split("_")[1] for t in graph["tables"]}))
    repo = {"retail": "retail-ai-engine", "finance": "finance-mvp", "home": "home-discovery"}[product]

    tables = ["SET @@location = 'africa-south1';"]
    for t in build_order(graph["tables"]):
        bq, desc = t.get("bigquery", {}), t.get("actionDescriptor", {})
        labels = dict(bq.get("labels", {}), repo=repo)
        if synthetic:
            labels["data_class"] = "synthetic"
        parts = [f"CREATE OR REPLACE TABLE {fq(t['target'])}"]
        if bq.get("partitionBy"):
            parts.append(f"PARTITION BY {bq['partitionBy']}")
        if bq.get("clusterBy"):
            parts.append("CLUSTER BY " + ", ".join(bq["clusterBy"]))
        parts.append(f"OPTIONS (description = {lit(desc.get('description', ''))}, labels = ["
                     + ", ".join(f"('{k}', '{v}')" for k, v in labels.items()) + "])")
        parts.append("AS " + t["query"].strip() + ";")
        tables.append("\n".join(parts))
        cols = desc.get("columns", [])
        if cols:
            tables.append(f"ALTER TABLE {fq(t['target'])}\n  " + ",\n  ".join(
                f"ALTER COLUMN {c['path'][0]} SET OPTIONS (description = {lit(c['description'])})" for c in cols) + ";")

    checks = ["SET @@location = 'africa-south1';"]
    for a in graph.get("assertions", []):
        desc = a.get("actionDescriptor", {}).get("description") or check_description(a["target"]["name"])
        labels = f"[('product', '{product}'), ('layer', 'assertions'), ('repo', '{repo}'), ('managed_by', 'dataform')]"
        checks.append(f"CREATE OR REPLACE VIEW {fq(a['target'])} OPTIONS (description = {lit(desc)}, labels = {labels})"
                      f" AS {a['query'].strip()};")

    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "1_tables.sql").write_text("\n".join(tables) + "\n")
    (out / "2_checks.sql").write_text("\n".join(checks) + "\n")
    print(f"{len(graph['tables'])} tables -> {out / '1_tables.sql'}; {len(graph.get('assertions', []))} checks -> "
          f"{out / '2_checks.sql'}")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    main(sys.argv[1], sys.argv[2])
