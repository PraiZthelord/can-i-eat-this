"""Label rows for the eval set (eval/labels.jsonl) and the draft generator.

A draft row is only a starting point: the ingredients are the Open Food Facts text split on
commas, and every judgement field (photo_quality, gold_vegetarian, off_text_wrong) is left empty
for the owner. Nothing here reads or runs the rules engine, so no verdict can leak into a label.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from can_i_eat_this.data.download import ProductRecord

PhotoQuality = Literal["clear", "partial", "blurry", "not_ingredients"]
GoldVerdict = Literal["fits", "does_not_fit", "unsure"]

PHOTO_QUALITIES: tuple[str, ...] = ("clear", "partial", "blurry", "not_ingredients")
GOLD_VERDICTS: tuple[str, ...] = ("fits", "does_not_fit", "unsure")

_OPENING = "(["
_CLOSING = ")]"


class LabelsError(Exception):
    """A labels or products file is missing or has an invalid row."""


class LabelRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    barcode: str = Field(pattern=r"^\d+$")
    image_path: str = Field(min_length=1)
    off_ingredients_text: str
    ingredients: list[str]
    may_contain: list[str]
    photo_quality: PhotoQuality | None = None
    gold_vegetarian: GoldVerdict | None = None
    off_text_wrong: bool | None = None
    notes: str = ""
    checked_by_owner: bool = False

    @field_validator("ingredients", "may_contain")
    @classmethod
    def _items_not_blank(cls, items: list[str]) -> list[str]:
        if any(not item.strip() for item in items):
            raise ValueError("items must not be blank")
        return items

    @model_validator(mode="after")
    def _checked_rows_are_complete(self) -> LabelRow:
        if not self.checked_by_owner:
            return self
        if self.photo_quality is None:
            raise ValueError("a checked row needs photo_quality")
        if self.photo_quality == "not_ingredients":
            return self  # excluded from the eval set: no other judgement needed
        missing = [
            name
            for name, value in (
                ("gold_vegetarian", self.gold_vegetarian),
                ("off_text_wrong", self.off_text_wrong),
                ("ingredients", self.ingredients or None),
            )
            if value is None
        ]
        if missing:
            raise ValueError("a checked row needs " + ", ".join(missing))
        return self


def split_ingredients(text: str) -> list[str]:
    """Split label text on commas/semicolons that are not inside brackets (a draft only)."""
    items: list[str] = []
    current: list[str] = []
    depth = 0
    for char in text:
        if char in _OPENING:
            depth += 1
        elif char in _CLOSING:
            depth = max(0, depth - 1)
        if char in ",;" and depth == 0:
            items.append("".join(current))
            current = []
        else:
            current.append(char)
    items.append("".join(current))
    cleaned = (item.strip().rstrip(".").strip() for item in items)
    return [item for item in cleaned if item]


def lines_to_list(text: str) -> list[str]:
    return [line.strip() for line in text.splitlines() if line.strip()]


def list_to_lines(items: list[str]) -> str:
    return "\n".join(items)


def draft_row(product: ProductRecord) -> LabelRow:
    return LabelRow(
        barcode=product.barcode,
        image_path=product.image_path,
        off_ingredients_text=product.ingredients_text_en,
        ingredients=split_ingredients(product.ingredients_text_en),
        may_contain=[],
    )


def load_rows(path: Path | str) -> list[LabelRow]:
    path = Path(path)
    if not path.is_file():
        return []
    rows: list[LabelRow] = []
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rows.append(LabelRow.model_validate(json.loads(line)))
        except (json.JSONDecodeError, ValidationError) as exc:
            raise LabelsError(f"{path}: line {number}: {exc}") from exc
    return rows


def save_rows(path: Path | str, rows: list[LabelRow]) -> None:
    """Write all rows to a temporary file, then swap it in, so a crash cannot truncate labels."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(json.dumps(row.model_dump(), ensure_ascii=False) + "\n")
    os.replace(temporary, path)


@dataclass(frozen=True)
class DraftResult:
    added: int
    kept: int


def _load_products(path: Path) -> list[ProductRecord]:
    if not path.is_file():
        raise LabelsError(f"products file not found: {path} (run the download step first)")
    return [
        ProductRecord.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def make_drafts(products_path: Path | str, labels_path: Path | str) -> DraftResult:
    """Add a draft row for every downloaded product that has no row yet.

    Existing rows are never changed or removed, whether checked or not.
    """
    labels_path = Path(labels_path)
    products = _load_products(Path(products_path))
    existing = load_rows(labels_path)
    known = {row.barcode for row in existing}
    new_rows = []
    for product in products:
        if product.barcode not in known:
            known.add(product.barcode)
            new_rows.append(draft_row(product))
    if new_rows or not labels_path.is_file():
        save_rows(labels_path, [*existing, *new_rows])
    return DraftResult(added=len(new_rows), kept=len(existing))


def next_unchecked(rows: list[LabelRow], after: int) -> int | None:
    """Index of the next row not yet checked by the owner, wrapping round; None if none."""
    count = len(rows)
    for step in range(1, count + 1):
        index = (after + step) % count
        if not rows[index].checked_by_owner:
            return index
    return None
