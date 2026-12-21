"""Download a sample of Open Food Facts products with English ingredients and a photo.

Uses the official v2 search API with a descriptive User-Agent and a polite delay between
requests. Output (git-ignored): products.jsonl, images/<barcode>.jpg and MANIFEST.json.

The run stops when `sample_size` products are kept, after `max_pages` search pages, when the
results run out, or at the first 503/429 (no retries: whatever was kept so far is saved).

Images are saved at full size: the ingredients image URL ends in ".400.jpg" (display size) and
the same URL ending in ".full.jpg" is the original upload. The display URL is kept in the record.

Run:  python -m can_i_eat_this.data.download
      python -m can_i_eat_this.data.download --refetch-images   (replace saved images, no search)
"""

from __future__ import annotations

import argparse
import io
import json
import logging
import time
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import Any, Protocol

import requests
from PIL import Image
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
    image_url: str  # the URL the saved file came from (full size once re-fetched)
    image_path: str
    # Added when images moved to full size; None in records from the first (display-size) run.
    display_image_url: str | None = None
    image_width: int | None = None
    image_height: int | None = None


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


def full_image_url(display_url: str) -> str:
    """The original upload for a display-size URL (".400.jpg" -> ".full.jpg"), else unchanged."""
    if display_url.endswith(".400.jpg"):
        return display_url.removesuffix(".400.jpg") + ".full.jpg"
    return display_url


def _image_size(content: bytes) -> tuple[int, int]:
    """Width and height of an image, or ValueError if the bytes are not a readable image."""
    try:
        with Image.open(io.BytesIO(content)) as image:
            image.verify()
        with Image.open(io.BytesIO(content)) as image:
            return image.size
    except Exception as exc:
        raise ValueError(f"not a readable image: {exc}") from exc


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


def _polite_getter(
    cfg: DataConfig, session: Session, sleep: Callable[[float], None]
) -> Callable[..., Any]:
    """GET with our User-Agent, a delay after every request, and 429/503 -> ServiceUnavailable."""
    headers = {"User-Agent": cfg.user_agent}

    def polite_get(url: str, params: dict | None = None) -> Any:
        response = session.get(
            url, params=params, headers=headers, timeout=REQUEST_TIMEOUT_SECONDS
        )
        sleep(cfg.request_delay_seconds)
        if response.status_code in (429, 503):
            raise ServiceUnavailableError(f"HTTP {response.status_code} from {url}")
        response.raise_for_status()
        return response

    return polite_get


def download_sample(
    cfg: DataConfig,
    session: Session | None = None,
    sleep: Callable[[float], None] = time.sleep,
    today: date | None = None,
) -> Manifest:
    session = session or requests.Session()
    cfg.raw_dir.mkdir(parents=True, exist_ok=True)
    cfg.images_dir.mkdir(parents=True, exist_ok=True)

    records = _load_existing(cfg)
    already = len(records)
    pages: list[PageStats] = []

    polite_get = _polite_getter(cfg, session, sleep)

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
                    display_url = _ingredients_image_url(detail.get("product") or {})
                except ServiceUnavailableError:
                    raise
                except Exception:
                    display_url = None
                if display_url is None:
                    stats.skipped_no_ingredients_image += 1
                    continue
                image_file = cfg.images_dir / f"{barcode}.jpg"
                full_url = full_image_url(display_url)
                try:
                    content = polite_get(full_url).content
                    width, height = _image_size(content)
                    image_file.write_bytes(content)  # only after the bytes proved to be an image
                except ServiceUnavailableError:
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
                    image_url=full_url,
                    image_path=image_file.as_posix(),
                    display_image_url=display_url,
                    image_width=width,
                    image_height=height,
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


class RefetchResult(BaseModel):
    total: int
    already_done: int
    refetched: int
    failed: int
    stopped_reason: str  # "completed" or "service_unavailable"


def refetch_images(
    cfg: DataConfig,
    session: Session | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> RefetchResult:
    """Replace the saved images with full-size ones, without searching again.

    Records and image paths stay the same (only image_url, display_image_url, image_width and
    image_height change), so labels that point at the image paths keep working. Records already
    re-fetched are skipped, so a run stopped by a 503/429 can simply be repeated. An image that
    fails to download or is not a readable image leaves the old image and record untouched.
    """
    path = cfg.raw_dir / "products.jsonl"
    if not path.is_file():
        raise FileNotFoundError(f"{path} not found: run the download first")
    session = session or requests.Session()
    polite_get = _polite_getter(cfg, session, sleep)
    records = [
        ProductRecord.model_validate_json(line)
        for line in path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]

    already = refetched = failed = 0
    stopped = "completed"
    for index, record in enumerate(records):
        if record.display_image_url is not None and record.image_width is not None:
            already += 1
            continue
        display_url = record.display_image_url or record.image_url
        full_url = full_image_url(display_url)
        try:
            content = polite_get(full_url).content
            width, height = _image_size(content)
        except ServiceUnavailableError as exc:
            log.warning("stopping early: %s", exc)
            stopped = "service_unavailable"
            break
        except Exception as exc:
            log.warning("kept the old image for %s: %s", record.barcode, exc)
            failed += 1
            continue
        Path(record.image_path).write_bytes(content)
        records[index] = record.model_copy(
            update={
                "image_url": full_url,
                "display_image_url": display_url,
                "image_width": width,
                "image_height": height,
            }
        )
        refetched += 1
        log.info("refetched %s: %dx%d", record.barcode, width, height)

    path.write_text("".join(r.model_dump_json() + "\n" for r in records), encoding="utf-8")
    return RefetchResult(
        total=len(records),
        already_done=already,
        refetched=refetched,
        failed=failed,
        stopped_reason=stopped,
    )


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Download an Open Food Facts sample.")
    parser.add_argument(
        "--refetch-images",
        action="store_true",
        help="replace the saved images with full-size ones, without searching again",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    cfg = load_config().data
    if args.refetch_images:
        print(json.dumps(refetch_images(cfg).model_dump(), indent=2))
        return
    manifest = download_sample(cfg)
    summary = manifest.model_dump(exclude={"pages"})
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
