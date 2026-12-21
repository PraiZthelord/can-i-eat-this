"""Download a sample of Open Food Facts products with English ingredients and a photo.

Uses the official v2 search API with a descriptive User-Agent and a polite delay between
requests. Output (git-ignored): products.jsonl, images/<barcode>.jpg and MANIFEST.json.

The run stops when `sample_size` products are kept, after `max_pages` search pages, when the
results run out, or at the first 503/429 (no retries: whatever was kept so far is saved).

Run:  python -m can_i_eat_this.data.download
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from datetime import date
from typing import Any, Protocol

import requests
from pydantic import BaseModel, Field

from can_i_eat_this.config import DataConfig, load_config

log = logging.getLogger(__name__)

SEARCH_URL = "https://world.openfoodfacts.org/api/v2/search"
PRODUCT_URL = "https://world.openfoodfacts.org/api/v2/product/"
DETAIL_FIELDS = "code,selected_images"
PAGE_SIZE = 100
REQUEST_TIMEOUT_SECONDS = 30
FIELDS = "code,product_name,ingredients_text_en,allergens_tags,selected_images"
SKIP_REASONS = (
    "skipped_invalid_barcode",
    "skipped_already_downloaded",
    "skipped_no_english_ingredients",
    "skipped_no_ingredients_image",
    "skipped_image_download_failed",
)


class Session(Protocol):
    def get(self, url: str, **kwargs: Any) -> Any: ...


class ServiceUnavailableError(Exception):
    """The server answered 503 (or 429): stop the run instead of retrying."""


class ProductRecord(BaseModel):
    barcode: str = Field(pattern=r"^\d+$")
    name: str
    ingredients_text_en: str = Field(min_length=1)
    allergens_tags: list[str]
    image_url: str
    image_path: str


class PageStats(BaseModel):
    page: int
    seen: int = 0
    kept: int = 0
    skipped_invalid_barcode: int = 0
    skipped_already_downloaded: int = 0
    skipped_no_english_ingredients: int = 0
    skipped_no_ingredients_image: int = 0
    skipped_image_download_failed: int = 0


class Manifest(BaseModel):
    """Counts describe the most recent run; records_total is the file's current size."""

    download_date: str
    source: str = "Open Food Facts (https://world.openfoodfacts.org)"
    country: str
    target_sample_size: int
    max_pages: int
    stopped_reason: str
    pages_fetched: int
    records_total: int
    new_records: int
    already_downloaded: int
    products_seen: int
    keep_rate: float  # new_records / products_seen
    skipped_invalid_barcode: int
    skipped_already_downloaded: int
    skipped_no_english_ingredients: int
    skipped_no_ingredients_image: int
    skipped_image_download_failed: int
    pages: list[PageStats]


def _english_ingredients(product: dict) -> str | None:
    text = product.get("ingredients_text_en")
    if isinstance(text, str) and text.strip():
        return text.strip()
    return None


def _ingredients_image_url(product: dict) -> str | None:
    """selected_images.ingredients.display.en, present only when an ingredients photo is chosen."""
    try:
        url = product["selected_images"]["ingredients"]["display"]["en"]
    except (KeyError, TypeError):
        return None
    return url.strip() if isinstance(url, str) and url.strip() else None


def _product_name(product: dict, barcode: str) -> str:
    return (product.get("product_name") or "").strip() or barcode


def _load_existing(cfg: DataConfig) -> dict[str, ProductRecord]:
    """Existing records whose image file is still on disk, keyed by barcode."""
    path = cfg.raw_dir / "products.jsonl"
    existing: dict[str, ProductRecord] = {}
    if not path.is_file():
        return existing
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        record = ProductRecord.model_validate_json(line)
        if (cfg.images_dir / f"{record.barcode}.jpg").is_file():
            existing[record.barcode] = record
    return existing


def _log_page(stats: PageStats) -> None:
    skips = ", ".join(
        f"{name.removeprefix('skipped_')}={getattr(stats, name)}"
        for name in SKIP_REASONS
        if getattr(stats, name)
    )
    log.info(
        "page %d: seen=%d kept=%d skipped: %s", stats.page, stats.seen, stats.kept, skips or "none"
    )


def download_sample(
    cfg: DataConfig,
    session: Session | None = None,
    sleep: Callable[[float], None] = time.sleep,
    today: date | None = None,
) -> Manifest:
    session = session or requests.Session()
    headers = {"User-Agent": cfg.user_agent}
    cfg.raw_dir.mkdir(parents=True, exist_ok=True)
    cfg.images_dir.mkdir(parents=True, exist_ok=True)

    records = _load_existing(cfg)
    already = len(records)
    pages: list[PageStats] = []

    def polite_get(url: str, params: dict | None = None) -> Any:
        response = session.get(
            url, params=params, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS
        )
        sleep(cfg.request_delay_seconds)
        if response.status_code in (429, 503):
            raise ServiceUnavailableError(f"HTTP {response.status_code} from {url}")
        response.raise_for_status()
        return response

    stopped = "max_pages_reached"
    for page in range(1, cfg.max_pages + 1):
        if len(records) >= cfg.sample_size:
            stopped = "sample_size_reached"
            break
        stats = PageStats(page=page)
        try:
            params = {
                "page": page,
                "page_size": PAGE_SIZE,
                "fields": FIELDS,
                "countries_tags_en": cfg.country,
            }
            products = polite_get(SEARCH_URL, params).json().get("products", [])
            if not products:
                stopped = "no_more_results"
                break
            pages.append(stats)
            for product in products:
                if len(records) >= cfg.sample_size:
                    break
                stats.seen += 1
                barcode = str(product.get("code", ""))
                if not barcode.isascii() or not barcode.isdigit():
                    stats.skipped_invalid_barcode += 1
                    continue
                if barcode in records:
                    stats.skipped_already_downloaded += 1
                    continue
                text = _english_ingredients(product)
                if text is None:
                    stats.skipped_no_english_ingredients += 1
                    continue
                # The search endpoint only returns the "front" image, so the ingredients photo
                # has to come from the per-product endpoint.
                try:
                    detail = polite_get(
                        f"{PRODUCT_URL}{barcode}", {"fields": DETAIL_FIELDS}
                    ).json()
                    image_url = _ingredients_image_url(detail.get("product") or {})
                except ServiceUnavailableError:
                    raise
                except Exception:
                    image_url = None
                if image_url is None:
                    stats.skipped_no_ingredients_image += 1
                    continue
                image_file = cfg.images_dir / f"{barcode}.jpg"
                try:
                    image_file.write_bytes(polite_get(image_url).content)
                except ServiceUnavailableError:
                    image_file.unlink(missing_ok=True)
                    raise
                except Exception:
                    image_file.unlink(missing_ok=True)
                    stats.skipped_image_download_failed += 1
                    continue
                records[barcode] = ProductRecord(
                    barcode=barcode,
                    name=_product_name(product, barcode),
                    ingredients_text_en=text,
                    allergens_tags=list(product.get("allergens_tags") or []),
                    image_url=image_url,
                    image_path=image_file.as_posix(),
                )
                stats.kept += 1
            _log_page(stats)
        except ServiceUnavailableError as exc:
            if stats.seen:  # failed mid-page (image 503): the page was fetched, partly processed
                _log_page(stats)
            log.warning("stopping early: %s", exc)
            stopped = "service_unavailable"
            break
    else:
        if len(records) >= cfg.sample_size:
            stopped = "sample_size_reached"

    (cfg.raw_dir / "products.jsonl").write_text(
        "".join(r.model_dump_json() + "\n" for r in records.values()), encoding="utf-8"
    )
    total = {name: sum(getattr(p, name) for p in pages) for name in SKIP_REASONS}
    seen = sum(p.seen for p in pages)
    new = len(records) - already
    manifest = Manifest(
        download_date=(today or date.today()).isoformat(),
        country=cfg.country,
        target_sample_size=cfg.sample_size,
        max_pages=cfg.max_pages,
        stopped_reason=stopped,
        pages_fetched=len(pages),
        records_total=len(records),
        new_records=new,
        already_downloaded=already,
        products_seen=seen,
        keep_rate=round(new / seen, 4) if seen else 0.0,
        pages=pages,
        **total,
    )
    (cfg.raw_dir / "MANIFEST.json").write_text(
        json.dumps(manifest.model_dump(), indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    manifest = download_sample(load_config().data)
    summary = manifest.model_dump(exclude={"pages"})
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
