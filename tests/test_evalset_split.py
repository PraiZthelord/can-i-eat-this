"""Tests for the dev/test split and the test-row hash check. No network, no LLM."""

import hashlib
import json
from collections import Counter

import pytest

from can_i_eat_this.evalset.labels import LabelRow, draft_row, save_rows
from can_i_eat_this.evalset.split import (
    SplitError,
    SplitFile,
    changed_test_rows,
    load_split,
    main,
    make_split,
    row_hash,
)
from tests.helpers_evalset import checked_row, record

VERDICTS = ["fits", "fits", "fits", "does_not_fit", "does_not_fit", "unsure"]
QUALITIES = ["clear", "clear", "clear", "partial", "blurry"]


def fake_rows(n=200, start=0):
    """Checked rows with a mix of verdicts and photo qualities (deterministic)."""
    rows = []
    for i in range(start, start + n):
        rows.append(
            checked_row(
                f"{6000000000000 + i}",
                gold_vegetarian=VERDICTS[i % len(VERDICTS)],
                photo_quality=QUALITIES[(i // 2) % len(QUALITIES)],
            )
        )
    return rows


def not_ingredients_row(code):
    return checked_row(
        code,
        photo_quality="not_ingredients",
        gold_vegetarian=None,
        ingredients=[],
        off_text_wrong=None,
    )


# --- eligibility and refusal ----------------------------------------------------------------


def test_refuses_with_fewer_than_80_eligible_rows():
    with pytest.raises(SplitError, match="80"):
        make_split(fake_rows(79))


def test_accepts_exactly_80_rows():
    split = make_split(fake_rows(80))
    assert len(split.dev) + len(split.test) == 80


def test_unchecked_rows_do_not_count_towards_the_minimum():
    rows = fake_rows(79) + [draft_row(record(f"{i}")) for i in range(50)]
    with pytest.raises(SplitError):
        make_split(rows)


def test_not_ingredients_rows_do_not_count_towards_the_minimum():
    rows = fake_rows(79) + [not_ingredients_row(f"{i}") for i in range(10)]
    with pytest.raises(SplitError):
        make_split(rows)


def test_split_covers_exactly_the_eligible_rows():
    eligible = fake_rows(100)
    ignored = [draft_row(record(f"{i}")) for i in range(1, 6)]
    ignored += [not_ingredients_row(f"{i}") for i in range(10, 15)]
    split = make_split(eligible + ignored)
    assert set(split.dev) | set(split.test) == {r.barcode for r in eligible}
    assert len(split.dev) + len(split.test) == len(eligible)


def test_dev_and_test_do_not_overlap_and_have_no_duplicates():
    split = make_split(fake_rows(150))
    assert not set(split.dev) & set(split.test)
    assert len(set(split.dev)) == len(split.dev)
    assert len(set(split.test)) == len(split.test)


# --- proportions and stratification ---------------------------------------------------------


def test_split_is_about_60_40():
    split = make_split(fake_rows(200))
    assert abs(len(split.dev) / 200 - 0.6) <= 0.02


def test_dev_fraction_comes_from_the_argument():
    split = make_split(fake_rows(200), dev_fraction=0.5)
    assert len(split.dev) == 100


def test_stratification_roughly_holds_for_verdict_and_quality():
    rows = fake_rows(300)
    split = make_split(rows)
    by_code = {r.barcode: r for r in rows}
    totals = Counter((r.gold_vegetarian, r.photo_quality) for r in rows)
    dev = Counter((by_code[c].gold_vegetarian, by_code[c].photo_quality) for c in split.dev)
    for stratum, n in totals.items():
        assert abs(dev[stratum] - 0.6 * n) <= 1, stratum  # floor or ceil of the 60% share


def test_every_stratum_with_two_or_more_rows_appears_in_both_halves():
    rows = fake_rows(300)
    split = make_split(rows)
    by_code = {r.barcode: r for r in rows}
    totals = Counter((r.gold_vegetarian, r.photo_quality) for r in rows)
    test = Counter((by_code[c].gold_vegetarian, by_code[c].photo_quality) for c in split.test)
    dev = Counter((by_code[c].gold_vegetarian, by_code[c].photo_quality) for c in split.dev)
    for stratum, n in totals.items():
        if n >= 3:
            assert dev[stratum] >= 1 and test[stratum] >= 1, stratum


def test_split_is_reproducible_with_the_same_seed():
    rows = fake_rows(120)
    assert make_split(rows, seed=7) == make_split(list(reversed(rows)), seed=7)


def test_different_seeds_give_different_splits():
    rows = fake_rows(120)
    assert make_split(rows, seed=1).test != make_split(rows, seed=2).test


def test_split_records_seed_and_fraction_and_strata():
    split = make_split(fake_rows(100), dev_fraction=0.6, seed=42)
    assert split.seed == 42
    assert split.dev_fraction == 0.6
    assert sum(s.dev + s.test for s in split.strata) == 100


# --- hashes ---------------------------------------------------------------------------------


def test_hashes_exist_for_every_test_row_and_only_test_rows():
    split = make_split(fake_rows(100))
    assert set(split.test_hashes) == set(split.test)


def test_row_hash_is_sha256_of_the_canonical_row_json():
    row = checked_row("42")
    canonical = json.dumps(
        row.model_dump(), sort_keys=True, ensure_ascii=False, separators=(",", ":")
    )
    assert row_hash(row) == hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    assert len(row_hash(row)) == 64


def test_unchanged_rows_pass_the_hash_check():
    rows = fake_rows(100)
    split = make_split(rows)
    assert changed_test_rows(split, rows) == []


def test_editing_a_test_row_is_detected():
    rows = fake_rows(100)
    split = make_split(rows)
    victim = split.test[0]
    edited = [
        r.model_copy(update={"gold_vegetarian": "unsure", "notes": "changed later"})
        if r.barcode == victim
        else r
        for r in rows
    ]
    assert changed_test_rows(split, edited) == [victim]


@pytest.mark.parametrize(
    "update",
    [
        {"notes": "x"},
        {"ingredients": ["water", "sugar", "extra"]},
        {"may_contain": ["nuts"]},
        {"off_text_wrong": True},
        {"off_ingredients_text": "something else"},
        {"image_path": "data/raw/images/other.jpg"},
    ],
)
def test_any_field_change_in_a_test_row_is_detected(update):
    rows = fake_rows(100)
    split = make_split(rows)
    victim = split.test[3]
    edited = [r.model_copy(update=update) if r.barcode == victim else r for r in rows]
    assert changed_test_rows(split, edited) == [victim]


def test_changing_photo_quality_of_a_test_row_is_detected():
    rows = fake_rows(100)
    split = make_split(rows)
    victim = split.test[3]
    edited = []
    for r in rows:
        if r.barcode == victim:
            other = "blurry" if r.photo_quality != "blurry" else "clear"
            r = r.model_copy(update={"photo_quality": other})
        edited.append(r)
    assert changed_test_rows(split, edited) == [victim]


def test_editing_a_dev_row_is_not_flagged():
    rows = fake_rows(100)
    split = make_split(rows)
    victim = split.dev[0]
    edited = [r.model_copy(update={"notes": "tweak"}) if r.barcode == victim else r for r in rows]
    assert changed_test_rows(split, edited) == []


def test_a_missing_test_row_is_reported():
    rows = fake_rows(100)
    split = make_split(rows)
    victim = split.test[0]
    assert changed_test_rows(split, [r for r in rows if r.barcode != victim]) == [victim]


def test_a_test_row_that_became_unchecked_is_reported():
    rows = fake_rows(100)
    split = make_split(rows)
    victim = split.test[0]
    edited = [
        r.model_copy(update={"checked_by_owner": False}) if r.barcode == victim else r
        for r in rows
    ]
    assert changed_test_rows(split, edited) == [victim]


# --- split.json and the command-line entry point --------------------------------------------


def write_labels(path, rows):
    save_rows(path, rows)


def test_main_writes_split_json_that_loads_back(tmp_path):
    labels, split_path = tmp_path / "labels.jsonl", tmp_path / "split.json"
    write_labels(labels, fake_rows(100))
    assert main(["--labels", str(labels), "--split", str(split_path)]) == 0
    split = load_split(split_path)
    assert isinstance(split, SplitFile)
    assert len(split.dev) + len(split.test) == 100
    assert split.seed == 42  # the default from config.yaml
    assert split.dev_fraction == 0.6


def test_main_refuses_with_fewer_than_80_rows_and_writes_nothing(tmp_path, capsys):
    labels, split_path = tmp_path / "labels.jsonl", tmp_path / "split.json"
    write_labels(labels, fake_rows(79))
    assert main(["--labels", str(labels), "--split", str(split_path)]) == 1
    assert not split_path.exists()
    assert "80" in capsys.readouterr().err


def test_main_will_not_overwrite_an_existing_split_without_force(tmp_path):
    labels, split_path = tmp_path / "labels.jsonl", tmp_path / "split.json"
    write_labels(labels, fake_rows(100))
    assert main(["--labels", str(labels), "--split", str(split_path)]) == 0
    first = split_path.read_bytes()
    write_labels(labels, fake_rows(120))
    assert main(["--labels", str(labels), "--split", str(split_path)]) == 1
    assert split_path.read_bytes() == first
    assert main(["--labels", str(labels), "--split", str(split_path), "--force"]) == 0
    assert split_path.read_bytes() != first


def test_main_verify_passes_then_fails_after_a_test_row_is_edited(tmp_path, capsys):
    labels, split_path = tmp_path / "labels.jsonl", tmp_path / "split.json"
    rows = fake_rows(100)
    write_labels(labels, rows)
    main(["--labels", str(labels), "--split", str(split_path)])
    assert main(["--labels", str(labels), "--split", str(split_path), "--verify"]) == 0
    victim = load_split(split_path).test[0]
    edited = [r.model_copy(update={"notes": "oops"}) if r.barcode == victim else r for r in rows]
    write_labels(labels, edited)
    assert main(["--labels", str(labels), "--split", str(split_path), "--verify"]) == 1
    assert victim in capsys.readouterr().err


def test_main_verify_without_a_split_file_fails(tmp_path):
    labels = tmp_path / "labels.jsonl"
    write_labels(labels, fake_rows(100))
    assert main(["--labels", str(labels), "--split", str(tmp_path / "x.json"), "--verify"]) == 1


def test_split_file_rejects_overlap_when_loaded(tmp_path):
    path = tmp_path / "split.json"
    path.write_text(
        json.dumps(
            {
                "seed": 1,
                "dev_fraction": 0.6,
                "dev": ["1", "2"],
                "test": ["2", "3"],
                "test_hashes": {"2": "a" * 64, "3": "b" * 64},
                "strata": [],
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(SplitError):
        load_split(path)


def test_label_row_type_is_used_for_splitting():
    assert isinstance(fake_rows(1)[0], LabelRow)
