"""Hand-labelling app for the eval set.

Start it from the repo root:   streamlit run scripts/label_app.py

One product at a time: the ingredients photo on the left (zoom slider, scrolls inside its box),
editable label fields on the right. Save writes back to eval/labels.jsonl (or the file named by
the LABELS_PATH environment variable). The app never shows a verdict from the rules engine, so
your judgement is your own. See docs/labelling_guide.md for the rules.
"""

from __future__ import annotations

import os
from pathlib import Path

import streamlit as st
from PIL import Image
from pydantic import ValidationError

from can_i_eat_this.config import DEFAULT_CONFIG_PATH, load_config
from can_i_eat_this.evalset.labels import (
    GOLD_VERDICTS,
    PHOTO_QUALITIES,
    LabelRow,
    LabelsError,
    lines_to_list,
    list_to_lines,
    load_rows,
    next_unchecked,
    save_rows,
)

ROOT = DEFAULT_CONFIG_PATH.parent
OFF_TEXT_OPTIONS = [None, False, True]
OFF_TEXT_LABELS = {
    None: "not set",
    False: "no: OFF text matches the photo",
    True: "yes: it differs",
}


def labels_path() -> Path:
    override = os.environ.get("LABELS_PATH")
    if override:
        return Path(override)
    path = load_config().eval.labels_path
    return path if path.is_absolute() else ROOT / path


def image_file(row: LabelRow) -> Path:
    path = Path(row.image_path)
    return path if path.is_absolute() else ROOT / path


def go_to(index: int) -> None:
    st.session_state.index = index


def go_next_unchecked() -> None:
    rows = load_rows(labels_path())
    found = next_unchecked(rows, after=st.session_state.index)
    if found is not None:
        st.session_state.index = found


def show_photo(row: LabelRow) -> None:
    path = image_file(row)
    if not path.is_file():
        st.warning(f"Photo not found: {path}")
        return
    zoom = st.slider("Zoom (%)", 50, 400, 200, step=10, key="zoom")
    with Image.open(path) as image:
        width = image.width
    with st.container(height=650):
        st.image(str(path), width=max(50, int(width * zoom / 100)))
    st.caption("Hover over the photo and use the full-screen button for a bigger view.")


def optional_select(label: str, options: list, current, key: str, names: dict | None = None):
    names = names or {}
    return st.selectbox(
        label,
        options,
        index=options.index(current),
        key=key,
        format_func=lambda value: names.get(value, "not set" if value is None else str(value)),
    )


def show_fields(row: LabelRow) -> LabelRow | None:
    code = row.barcode
    st.markdown("**Open Food Facts text** (may be wrong; copy from the photo instead)")
    st.text(row.off_ingredients_text)
    ingredients = st.text_area(
        "Ingredients as printed on the photo (one per line)",
        value=list_to_lines(row.ingredients),
        height=220,
        key=f"ingredients_{code}",
    )
    may_contain = st.text_area(
        "May contain / made in a factory that... (one per line)",
        value=list_to_lines(row.may_contain),
        height=90,
        key=f"may_contain_{code}",
    )
    quality = optional_select(
        "photo_quality", [None, *PHOTO_QUALITIES], row.photo_quality, f"photo_quality_{code}"
    )
    gold = optional_select(
        "gold_vegetarian", [None, *GOLD_VERDICTS], row.gold_vegetarian, f"gold_vegetarian_{code}"
    )
    off_wrong = optional_select(
        "off_text_wrong",
        OFF_TEXT_OPTIONS,
        row.off_text_wrong,
        f"off_text_wrong_{code}",
        OFF_TEXT_LABELS,
    )
    notes = st.text_input("Notes", value=row.notes, key=f"notes_{code}")
    checked = st.checkbox(
        "Checked by owner (counts towards the eval set)",
        value=row.checked_by_owner,
        key=f"checked_{code}",
    )
    try:
        return LabelRow(
            barcode=row.barcode,
            image_path=row.image_path,
            off_ingredients_text=row.off_ingredients_text,
            ingredients=lines_to_list(ingredients),
            may_contain=lines_to_list(may_contain),
            photo_quality=quality,
            gold_vegetarian=gold,
            off_text_wrong=off_wrong,
            notes=notes,
            checked_by_owner=checked,
        )
    except ValidationError as exc:
        st.session_state.invalid = "; ".join(e["msg"] for e in exc.errors())
        return None


def main() -> None:
    st.set_page_config(page_title="Label the eval set", layout="wide")
    path = labels_path()
    try:
        rows = load_rows(path)
    except LabelsError as exc:
        st.error(str(exc))
        st.stop()
    if not rows:
        st.warning(f"No labels found at {path}. Run: python scripts/make_drafts.py")
        st.stop()

    if "index" not in st.session_state:
        first = next_unchecked(rows, after=-1)
        st.session_state.index = first if first is not None else 0
    index = min(st.session_state.index, len(rows) - 1)
    row = rows[index]
    st.session_state.invalid = ""

    progress = st.empty()
    st.subheader(f"Product {row.barcode}  (row {index + 1} of {len(rows)})")

    nav = st.columns(3)
    nav[0].button("Previous", key="prev", on_click=go_to, args=(max(0, index - 1),))
    nav[1].button("Next", key="next", on_click=go_to, args=(min(len(rows) - 1, index + 1),))
    nav[2].button("Next unchecked", key="next_unchecked", on_click=go_next_unchecked)

    left, right = st.columns(2)
    with left:
        show_photo(row)
    with right:
        edited = show_fields(row)
        saved = st.button("Save", key="save", type="primary")
        if saved:
            if edited is None:
                st.error("Not saved: " + st.session_state.invalid)
            else:
                rows[index] = edited
                save_rows(path, rows)
                st.success("Saved.")

    done = sum(r.checked_by_owner for r in rows)
    progress.caption(f"{done} of {len(rows)} checked")


main()
