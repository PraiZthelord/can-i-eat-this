"""Tests for scripts/label_app.py using Streamlit's headless AppTest. No network."""

from pathlib import Path

import pytest

pytest.importorskip("streamlit")

from streamlit.testing.v1 import AppTest  # noqa: E402

from can_i_eat_this.evalset.labels import draft_row, load_rows, save_rows  # noqa: E402
from tests.helpers_evalset import checked_row, record  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
APP = REPO_ROOT / "scripts" / "label_app.py"

# Option order in the app's selectboxes (index 0 is "not set").
QUALITY = ["clear", "partial", "blurry", "not_ingredients"]
VERDICT = ["fits", "does_not_fit", "unsure"]


def start(tmp_path, monkeypatch, rows):
    labels = tmp_path / "labels.jsonl"
    save_rows(labels, rows)
    monkeypatch.setenv("LABELS_PATH", str(labels))
    at = AppTest.from_file(str(APP), default_timeout=20)
    at.run()
    assert not at.exception, at.exception
    return at, labels


def drafts(*codes):
    return [draft_row(record(c, "Water, Salt.")) for c in codes]


def all_text(at):
    parts = [e.value for e in at.markdown] + [e.value for e in at.caption]
    parts += [e.value for e in at.subheader] + [e.value for e in at.text]
    return "\n".join(str(p) for p in parts)


def fill_and_save(at, code, quality="clear", verdict="fits", checked=True):
    at.text_area(key=f"ingredients_{code}").set_value("water\nsalt")
    at.selectbox(key=f"photo_quality_{code}").select_index(1 + QUALITY.index(quality))
    at.selectbox(key=f"gold_vegetarian_{code}").select_index(1 + VERDICT.index(verdict))
    at.selectbox(key=f"off_text_wrong_{code}").select_index(1)  # "no"
    at.checkbox(key=f"checked_{code}").set_value(checked)
    at.button(key="save").click()
    at.run()


def test_app_starts_and_shows_progress(tmp_path, monkeypatch):
    at, _ = start(tmp_path, monkeypatch, drafts("1", "2", "3"))
    assert "0 of 3 checked" in all_text(at)
    assert "1" in all_text(at)


def test_app_shows_the_open_food_facts_text_for_comparison(tmp_path, monkeypatch):
    at, _ = start(tmp_path, monkeypatch, drafts("1"))
    assert "Water, Salt." in all_text(at)


def test_ingredients_are_prefilled_one_per_line(tmp_path, monkeypatch):
    at, _ = start(tmp_path, monkeypatch, drafts("1"))
    assert at.text_area(key="ingredients_1").value == "Water\nSalt"


def test_save_writes_the_row_back_to_the_labels_file(tmp_path, monkeypatch):
    at, labels = start(tmp_path, monkeypatch, drafts("1", "2"))
    fill_and_save(at, "1", quality="partial", verdict="unsure")
    assert not at.exception
    rows = load_rows(labels)
    assert rows[0].ingredients == ["water", "salt"]
    assert rows[0].photo_quality == "partial"
    assert rows[0].gold_vegetarian == "unsure"
    assert rows[0].off_text_wrong is False
    assert rows[0].checked_by_owner is True
    assert rows[1] == draft_row(record("2", "Water, Salt."))  # other rows untouched
    assert "1 of 2 checked" in all_text(at)


def test_save_of_an_incomplete_checked_row_shows_an_error_and_writes_nothing(
    tmp_path, monkeypatch
):
    at, labels = start(tmp_path, monkeypatch, drafts("1"))
    before = labels.read_bytes()
    at.checkbox(key="checked_1").set_value(True)  # but no quality / gold / off_text_wrong
    at.button(key="save").click()
    at.run()
    assert at.error
    assert labels.read_bytes() == before


def test_may_contain_is_saved_one_per_line(tmp_path, monkeypatch):
    at, labels = start(tmp_path, monkeypatch, drafts("1"))
    at.text_area(key="may_contain_1").set_value("nuts\nmilk")
    fill_and_save(at, "1")
    assert load_rows(labels)[0].may_contain == ["nuts", "milk"]


def test_next_unchecked_skips_checked_rows(tmp_path, monkeypatch):
    rows = [checked_row("1"), checked_row("2"), *drafts("3", "4")]
    at, _ = start(tmp_path, monkeypatch, rows)
    # The app opens on the first unchecked row.
    assert at.text_area(key="ingredients_3").value == "Water\nSalt"
    at.button(key="next_unchecked").click()
    at.run()
    assert at.text_area(key="ingredients_4").value == "Water\nSalt"


def test_previous_and_next_buttons_move_one_row(tmp_path, monkeypatch):
    at, _ = start(tmp_path, monkeypatch, drafts("1", "2", "3"))
    at.button(key="next").click()
    at.run()
    assert at.text_area(key="ingredients_2")
    at.button(key="prev").click()
    at.run()
    assert at.text_area(key="ingredients_1")


def test_app_with_no_labels_file_shows_a_message_instead_of_crashing(tmp_path, monkeypatch):
    monkeypatch.setenv("LABELS_PATH", str(tmp_path / "missing.jsonl"))
    at = AppTest.from_file(str(APP), default_timeout=20)
    at.run()
    assert not at.exception
    assert at.warning or at.error or at.info


def test_missing_photo_does_not_crash(tmp_path, monkeypatch):
    at, _ = start(tmp_path, monkeypatch, drafts("1"))  # image_path points at nothing
    assert not at.exception
    assert at.warning


def test_the_app_never_uses_the_rules_engine():
    sources = [APP, *sorted((REPO_ROOT / "src" / "can_i_eat_this" / "evalset").glob("*.py"))]
    for path in sources:
        text = path.read_text(encoding="utf-8")
        assert "can_i_eat_this.rules" not in text, path
        assert "check_with_rules" not in text, path
