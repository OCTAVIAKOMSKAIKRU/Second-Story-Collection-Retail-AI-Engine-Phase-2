"""The Dataform project builds only in this product's own namespace (ssc_retail_* / retail_*) and reads clearly in GCP.

Runs without Node: the CI "Dataform" job adds the same check on the real compiled graph.
"""
import importlib.util
import re
import shutil
from pathlib import Path

import pytest

from store.events import EVENT_TYPES

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("check_dataform", ROOT / "scripts" / "check_dataform.py")
check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check)


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A throwaway copy of dataform/ that a test may break."""
    copy = tmp_path / "dataform"
    shutil.copytree(ROOT / "dataform", copy, ignore=shutil.ignore_patterns("node_modules", ".df-credentials.json"))
    monkeypatch.setattr(check, "DATAFORM", copy)
    monkeypatch.setattr(check, "ROOT", tmp_path)
    return copy


def test_the_repo_passes():
    assert check.check_sources("retail") == []


def test_settings_point_at_retail():
    s = check.settings()
    assert s["defaultProject"] == "gtm-5vw2v855-zgezz"
    assert s["defaultDataset"] == "ssc_retail_core"
    assert s["defaultAssertionDataset"] == "ssc_retail_assertions"
    assert s["vars"]["product"] == "retail"


def test_a_table_aimed_at_another_products_dataset_fails(project):
    f = project / "definitions" / "core" / "retail_users.sqlx"
    f.write_text(f.read_text().replace('schema: "ssc_retail_core"', 'schema: "ssc_finance_core"'))
    assert any("ssc_finance_core" in p for p in check.check_sources("retail"))


def test_the_other_projects_shop_datasets_are_off_limits(project):
    f = project / "definitions" / "core" / "retail_users.sqlx"
    f.write_text(f.read_text().replace('schema: "ssc_retail_core"', 'schema: "ssc_shop_core"'))
    problems = check.check_sources("retail")
    assert any("ssc_shop_core" in p for p in problems)


def test_an_unprefixed_table_fails(project):
    src = project / "definitions" / "marts" / "retail_daily_funnel.sqlx"
    src.rename(src.with_name("daily_funnel.sqlx"))
    assert any("must start with retail_" in p for p in check.check_sources("retail"))


def test_a_table_without_descriptions_or_labels_fails(project):
    f = project / "definitions" / "marts" / "retail_assistant_daily.sqlx"
    text = f.read_text().replace('product: "retail", ', "")
    f.write_text(text)
    assert any('product: "retail"' in p for p in check.check_sources("retail"))


def test_compiled_targets_outside_the_namespace_fail(project):
    graph = {
        "tables": [{
            "target": {"database": "gtm-5vw2v855-zgezz", "schema": "ssc_shop_core", "name": "shop_events"},
            "actionDescriptor": {"description": ""}, "bigquery": {"labels": {}},
        }],
        "assertions": [{"target": {"database": "other-project", "schema": "ssc_retail_core", "name": "x"}}],
        "declarations": [{"target": {"schema": "somewhere_else", "name": "events"}}],
    }
    problems = check.check_compiled(graph, "retail")
    assert any("dataset is not ssc_retail_" in p for p in problems)
    assert any("must start with retail_" in p for p in problems)
    assert any("no description" in p for p in problems)
    assert any("other-project" in p for p in problems)
    assert any("ssc_retail_assertions" in p for p in problems)
    assert any("declared source" in p for p in problems)


def test_event_types_match_the_shop():
    """retail_event_types_known is only right while its list equals the shop's own."""
    js = (ROOT / "dataform" / "includes" / "retail.js").read_text()
    block = re.search(r"const EVENT_TYPES = \[(.*?)\];", js, flags=re.S).group(1)
    assert sorted(re.findall(r'"([a-z_]+)"', block)) == sorted(EVENT_TYPES)


def test_every_named_check_is_in_the_confirmation_query():
    sql = (ROOT / "db" / "bigquery" / "qa" / "retail_dataform_checks.sql").read_text()
    names = {p.stem for p in (ROOT / "dataform" / "definitions" / "assertions").glob("*.sqlx")}
    assert names == {n for n in names if f"ssc_retail_assertions.{n}`" in sql}
