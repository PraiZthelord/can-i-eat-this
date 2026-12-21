"""Tests for the eval-set label schema and the draft generator. No network, no LLM."""

import json

import pytest
from pydantic import ValidationError

from can_i_eat_this.evalset.labels import (
    LabelRow,
    LabelsError,
    draft_row,
    load_rows,
    make_drafts,
    next_unchecked,
    save_rows,
    split_ingredients,
)
from tests.helpers_evalset import checked_row, record, write_products

# --- schema ---------------------------------------------------------------------------------


def test_draft_row_is_valid_and_unchecked():
    row = draft_row(record())
    assert LabelRow.model_validate(row.model_dump()) == row
    assert row.checked_by_owner is False


def test_unknown_field_is_rejected():
    data = draft_row(record()).model_dump()
    data["verdict"] = "fits"
    with pytest.raises(ValidationError):
        LabelRow.model_validate(data)


@pytest.mark.parametrize("barcode", ["", "abc", "12 34", "12-34"])
def test_bad_barcode_is_rejected(barcode):
    data = draft_row(record()).model_dump()
    data["barcode"] = barcode
    with pytest.raises(ValidationError):
        LabelRow.model_validate(data)


@pytest.mark.parametrize("bad", ["maybe", "fit", "FITS", ""])
def test_bad_gold_vegetarian_is_rejected(bad):
    data = draft_row(record()).model_dump()
    data["gold_vegetarian"] = bad
    with pytest.raises(ValidationError):
        LabelRow.model_validate(data)


@pytest.mark.parametrize("bad", ["good", "unclear", ""])
def test_bad_photo_quality_is_rejected(bad):
    data = draft_row(record()).model_dump()
    data["photo_quality"] = bad
    with pytest.raises(ValidationError):
        LabelRow.model_validate(data)


@pytest.mark.parametrize("quality", ["clear", "partial", "blurry", "not_ingredients"])
@pytest.mark.parametrize("verdict", ["fits", "does_not_fit", "unsure"])
def test_all_allowed_values_validate(quality, verdict):
    row = checked_row(photo_quality=quality, gold_vegetarian=verdict)
    assert row.photo_quality == quality
    assert row.gold_vegetarian == verdict


def test_blank_ingredient_or_may_contain_item_is_rejected():
    with pytest.raises(ValidationError):
        checked_row(ingredients=["water", "  "])
    with pytest.raises(ValidationError):
        checked_row(may_contain=[""])


@pytest.mark.parametrize(
    "field, value",
    [
        ("photo_quality", None),
        ("gold_vegetarian", None),
        ("off_text_wrong", None),
        ("ingredients", []),
    ],
)
def test_checked_row_must_be_complete(field, value):
    with pytest.raises(ValidationError):
        checked_row(**{field: value})


def test_checked_not_ingredients_row_needs_no_gold_or_ingredients():
    row = checked_row(
        photo_quality="not_ingredients",
        gold_vegetarian=None,
        ingredients=[],
        off_text_wrong=None,
    )
    assert row.checked_by_owner is True


def test_unchecked_row_may_be_partly_filled():
    row = draft_row(record())
    row = row.model_copy(update={"photo_quality": "clear"})
    assert LabelRow.model_validate(row.model_dump()).gold_vegetarian is None


def test_rows_round_trip_through_jsonl(tmp_path):
    path = tmp_path / "labels.jsonl"
    rows = [draft_row(record("1")), checked_row("2")]
    save_rows(path, rows)
    assert load_rows(path) == rows
    assert len(path.read_text(encoding="utf-8").splitlines()) == 2


def test_load_rows_missing_file_is_empty(tmp_path):
    assert load_rows(tmp_path / "nope.jsonl") == []


def test_load_rows_reports_the_bad_line_number(tmp_path):
    path = tmp_path / "labels.jsonl"
    good = draft_row(record("1")).model_dump_json()
    path.write_text(good + "\n" + json.dumps({"barcode": "2"}) + "\n", encoding="utf-8")
    with pytest.raises(LabelsError, match="line 2"):
        load_rows(path)


def test_load_rows_rejects_invalid_json(tmp_path):
    path = tmp_path / "labels.jsonl"
    path.write_text("{not json\n", encoding="utf-8")
    with pytest.raises(LabelsError, match="line 1"):
        load_rows(path)


def test_save_rows_keeps_non_ascii_text_readable(tmp_path):
    path = tmp_path / "labels.jsonl"
    save_rows(path, [checked_row(ingredients=["crème fraîche"])])
    assert "crème fraîche" in path.read_text(encoding="utf-8")


# --- splitting OFF text into draft ingredients ----------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("water, sugar, salt", ["water", "sugar", "salt"]),
        ("Water, Sugar (cane sugar), Salt.", ["Water", "Sugar (cane sugar)", "Salt"]),
        (
            "chocolate (sugar, cocoa butter, milk powder), salt",
            ["chocolate (sugar, cocoa butter, milk powder)", "salt"],
        ),
        ("flour [wheat, (iron, niacin)], water", ["flour [wheat, (iron, niacin)]", "water"]),
        ("water; sugar", ["water", "sugar"]),
        ("  water ,  sugar  ,, ", ["water", "sugar"]),
        ("", []),
        ("   ", []),
        ("water (sugar, salt", ["water (sugar, salt"]),  # unbalanced bracket: no crash
        ("water, sugar)", ["water", "sugar)"]),
    ],
)
def test_split_ingredients(text, expected):
    assert split_ingredients(text) == expected


# --- drafts ---------------------------------------------------------------------------------


def test_draft_row_fields():
    row = draft_row(record("123", "Water, Salt."))
    assert row.barcode == "123"
    assert row.image_path == "data/raw/images/123.jpg"
    assert row.off_ingredients_text == "Water, Salt."
    assert row.ingredients == ["Water", "Salt"]
    assert row.may_contain == []
    assert row.notes == ""
    assert row.checked_by_owner is False


def test_drafts_never_prefill_gold_or_other_judgements(tmp_path):
    products = tmp_path / "products.jsonl"
    labels = tmp_path / "labels.jsonl"
    texts = ["beef, gelatine", "water", "x"]
    write_products(products, [record(str(i), t) for i, t in enumerate(texts, start=1)])
    make_drafts(products, labels)
    rows = load_rows(labels)
    assert len(rows) == 3
    for row in rows:
        assert row.gold_vegetarian is None
        assert row.photo_quality is None
        assert row.off_text_wrong is None
        assert row.checked_by_owner is False


def test_drafts_write_one_row_per_product_in_order(tmp_path):
    products = tmp_path / "products.jsonl"
    labels = tmp_path / "labels.jsonl"
    write_products(products, [record("3"), record("1"), record("2")])
    make_drafts(products, labels)
    assert [r.barcode for r in load_rows(labels)] == ["3", "1", "2"]


def test_drafts_creates_the_output_folder(tmp_path):
    products = tmp_path / "products.jsonl"
    write_products(products, [record("1")])
    make_drafts(products, tmp_path / "eval" / "labels.jsonl")
    assert (tmp_path / "eval" / "labels.jsonl").is_file()


def test_rerunning_drafts_keeps_checked_rows_untouched(tmp_path):
    products = tmp_path / "products.jsonl"
    labels = tmp_path / "labels.jsonl"
    write_products(products, [record("1"), record("2")])
    make_drafts(products, labels)
    rows = load_rows(labels)
    owner_row = checked_row(
        "1",
        off_ingredients_text="water, sugar",
        ingredients=["water", "sugar (as printed)"],
        notes="glare on the left",
        gold_vegetarian="unsure",
    )
    save_rows(labels, [owner_row, rows[1]])
    # The OFF text changes upstream; the owner's row must not.
    write_products(products, [record("1", "totally different"), record("2")])
    make_drafts(products, labels)
    again = load_rows(labels)
    assert again[0] == owner_row
    assert again[0].checked_by_owner is True


def test_rerunning_drafts_keeps_unchecked_edits_too(tmp_path):
    products = tmp_path / "products.jsonl"
    labels = tmp_path / "labels.jsonl"
    write_products(products, [record("1")])
    make_drafts(products, labels)
    update = {"notes": "half done", "photo_quality": "partial"}
    edited = load_rows(labels)[0].model_copy(update=update)
    save_rows(labels, [edited])
    make_drafts(products, labels)
    assert load_rows(labels) == [edited]


def test_rerunning_drafts_appends_only_new_products(tmp_path):
    products = tmp_path / "products.jsonl"
    labels = tmp_path / "labels.jsonl"
    write_products(products, [record("1"), record("2")])
    make_drafts(products, labels)
    write_products(products, [record("1"), record("2"), record("3")])
    result = make_drafts(products, labels)
    assert [r.barcode for r in load_rows(labels)] == ["1", "2", "3"]
    assert result.added == 1
    assert result.kept == 2


def test_rerunning_drafts_is_idempotent(tmp_path):
    products = tmp_path / "products.jsonl"
    labels = tmp_path / "labels.jsonl"
    write_products(products, [record("1"), record("2")])
    make_drafts(products, labels)
    before = labels.read_bytes()
    result = make_drafts(products, labels)
    assert labels.read_bytes() == before
    assert result.added == 0


def test_drafts_never_drop_rows_for_products_no_longer_downloaded(tmp_path):
    products = tmp_path / "products.jsonl"
    labels = tmp_path / "labels.jsonl"
    write_products(products, [record("1"), record("2")])
    make_drafts(products, labels)
    save_rows(labels, [checked_row("1"), load_rows(labels)[1]])
    write_products(products, [record("2")])
    make_drafts(products, labels)
    assert [r.barcode for r in load_rows(labels)] == ["1", "2"]


def test_drafts_without_products_file_is_a_clear_error(tmp_path):
    with pytest.raises(LabelsError, match="products"):
        make_drafts(tmp_path / "missing.jsonl", tmp_path / "labels.jsonl")


# --- navigation helper used by the label app ------------------------------------------------


def test_next_unchecked_finds_the_following_unchecked_row_and_wraps():
    rows = [checked_row("1"), draft_row(record("2")), checked_row("3"), draft_row(record("4"))]
    assert next_unchecked(rows, after=0) == 1
    assert next_unchecked(rows, after=1) == 3
    assert next_unchecked(rows, after=3) == 1  # wraps round to the first unchecked one


def test_next_unchecked_is_none_when_everything_is_checked():
    assert next_unchecked([checked_row("1"), checked_row("2")], after=0) is None
    assert next_unchecked([], after=0) is None
