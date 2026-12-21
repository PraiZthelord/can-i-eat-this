"""Shared fakes for the eval-set tests."""

from can_i_eat_this.data.download import ProductRecord
from can_i_eat_this.evalset.labels import LabelRow


def record(code="5000000000001", text="Water, Sugar (cane sugar), Salt."):
    return ProductRecord(
        barcode=code,
        name=f"Product {code}",
        ingredients_text_en=text,
        allergens_tags=[],
        image_url=f"https://example.test/{code}.jpg",
        image_path=f"data/raw/images/{code}.jpg",
    )


def checked_row(code="5000000000001", **overrides):
    data = {
        "barcode": code,
        "image_path": f"data/raw/images/{code}.jpg",
        "off_ingredients_text": "water, sugar",
        "ingredients": ["water", "sugar"],
        "may_contain": [],
        "photo_quality": "clear",
        "gold_vegetarian": "fits",
        "off_text_wrong": False,
        "notes": "",
        "checked_by_owner": True,
    }
    data.update(overrides)
    return LabelRow.model_validate(data)


def write_products(path, records):
    path.write_text("".join(r.model_dump_json() + "\n" for r in records), encoding="utf-8")
