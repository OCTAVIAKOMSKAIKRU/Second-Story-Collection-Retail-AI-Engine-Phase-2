import json

import pytest

from store.catalog import CatalogError, check_catalog, load_store
from store.privacy import scrub


def test_shipped_catalog_and_facts_pass_every_gate():
    store = load_store()
    assert store.synthetic is True, "sample catalogue must stay labelled synthetic"
    assert len(store.items) == 12


def test_gates_catch_bad_rows():
    good = {"id": "X1", "title": "t", "category": "Home", "grade": "A", "price_zar": 10, "condition_notes": "c",
            "story": "s", "status": "available", "intake_date": "2026-01-01"}
    rows = [good, dict(good), {**good, "id": "X2", "grade": "Z"}, {**good, "id": "X3", "price_zar": 0},
            {**good, "id": "X4", "price_zar": 9.5}, {**good, "id": "X5", "status": "lost"}, {"id": "X6"}]
    problems = check_catalog({"items": rows}, {"A", "B"})
    text = " | ".join(problems)
    for expected in ("X1: duplicate id", "X2: grade", "X3: price", "X4: price", "X5: status", "X6: missing"):
        assert expected in text


def test_bad_catalog_stops_the_app(tmp_path):
    bad = tmp_path / "catalog.json"
    bad.write_text(json.dumps({"items": [{"id": "only"}]}))
    with pytest.raises(CatalogError):
        load_store(catalog_path=str(bad))


def test_facts_no_longer_contradict_each_other():
    """Phase 2's training data promised both 7-9 day PAXI and '3-5 days, free over R1000'."""
    facts = {k: v for k, v in load_store().facts.items() if k != "_meta"}  # _meta documents the old contradiction
    text = json.dumps(facts)
    assert "3-5 days" not in text and "R1000" not in text


@pytest.mark.parametrize("raw, leaked", [
    ("my email is jane.doe@example.com", "jane.doe@example.com"),
    ("call me on 082 123 4567", "123 4567"),
    ("+27821234567 whatsapp", "821234567"),
    ("my id 8001015009087 is", "8001015009087"),
    ("card 4111 1111 1111 1111", "4111"),
])
def test_scrub_removes_personal_data(raw, leaked):
    assert leaked not in scrub(raw)


def test_scrub_keeps_ordinary_text_and_trims():
    assert scrub("Is the  microwave   scratched?") == "Is the microwave scratched?"
    assert len(scrub("x" * 1000)) == 200


def test_photo_gate():
    from store.catalog import check_photo
    good = {"photo": "README.md", "photo_source": "own", "photo_alt": "x"}
    assert any("ending in" in p for p in check_photo(good))                      # not an image type
    assert any("not found" in p for p in check_photo({**good, "photo": "nope.jpg"}))
    assert any("'own'" in p for p in check_photo({**good, "photo": "nope.jpg", "photo_source": "retailer site"}))
    assert any("photo_alt" in p for p in check_photo({**good, "photo": "nope.jpg", "photo_alt": " "}))
    assert any("file name" in p for p in check_photo({**good, "photo": "../../app.py"}))
