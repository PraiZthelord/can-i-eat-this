"""Tests for the Open Food Facts downloader. All HTTP is faked; nothing touches the network."""

import io
import json
import logging
from datetime import date
from pathlib import Path

import pytest
from PIL import Image

from can_i_eat_this.config import DataConfig
from can_i_eat_this.data.download import (
    PRODUCT_URL,
    SEARCH_URL,
    download_sample,
    full_image_url,
    refetch_images,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
IMG_BASE = "https://images.example.test/"
FIELDS = "code,product_name,ingredients_text_en,allergens_tags,selected_images"


class FakeResponse:
    def __init__(self, json_data=None, content=b"", status_code=200):
        self._json = json_data
        self.content = content
        self.status_code = status_code

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._json


class FakeSession:
    """Serves search pages (by page number) and image bytes (by URL).

    fail_pages / fail_images make those requests return 503.
    """

    def __init__(self, pages, images=None, fail_pages=(), fail_images=(), fail_details=()):
        self.pages = pages
        self.images = images or {}
        self.fail_pages = set(fail_pages)
        self.fail_images = set(fail_images)
        self.fail_details = set(fail_details)
        self.calls = []

    def _find(self, code):
        for items in self.pages.values():
            for p in items:
                if p.get("code") == code:
                    return p
        return None

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": params, "headers": headers})
        if url.startswith(PRODUCT_URL):
            code = url.removeprefix(PRODUCT_URL)
            if code in self.fail_details:
                return FakeResponse(status_code=503)
            found = self._find(code)
            if found is None:
                return FakeResponse(json_data={"status": 0}, status_code=404)
            # The product endpoint returns the full selected_images, including "ingredients".
            detail = {"code": code, "selected_images": found.get("selected_images", {})}
            return FakeResponse(json_data={"code": code, "status": 1, "product": detail})
        if url.startswith(IMG_BASE):
            if url in self.fail_images:
                return FakeResponse(status_code=503)
            if url in self.images:
                return FakeResponse(content=self.images[url])
            return FakeResponse(status_code=404)
        page = (params or {}).get("page", 1)
        if page in self.fail_pages:
            return FakeResponse(status_code=503)
        # The real search endpoint only returns the "front" image in selected_images.
        slim = []
        for p in self.pages.get(page, []):
            p = dict(p)
            if "selected_images" in p:
                p["selected_images"] = {"front": p["selected_images"].get("front", {})}
            slim.append(p)
        return FakeResponse(json_data={"products": slim, "page": page})

    def search_pages(self):
        return [c["params"]["page"] for c in self.calls if c["url"] == SEARCH_URL]

    def detail_codes(self):
        urls = [c["url"] for c in self.calls]
        return [u.removeprefix(PRODUCT_URL) for u in urls if u.startswith(PRODUCT_URL)]


def product(code, text="water, sugar", image=True, name=None, with_images_dict=True, url=None):
    """A product shaped like the real v2 search response."""
    p = {
        "code": code,
        "product_name": name or f"Product {code}",
        "allergens_tags": ["en:milk"],
        "selected_images": {
            "front": {"display": {"en": f"{IMG_BASE}{code}_front.jpg"}},
        },
    }
    if text is not None:
        p["ingredients_text_en"] = text
    if image:
        p["selected_images"]["ingredients"] = {
            "display": {"en": url or f"{IMG_BASE}{code}.jpg"},
            "small": {"en": f"{IMG_BASE}{code}_small.jpg"},
        }
    if with_images_dict:
        p["images"] = {"1": {"sizes": {}}, "2": {"sizes": {}}, "front_en": {"imgid": "1"}}
    return p


def make_config(tmp_path, sample_size=10, max_pages=5):
    return DataConfig(
        raw_dir=tmp_path / "raw",
        images_dir=tmp_path / "raw" / "images",
        sample_size=sample_size,
        max_pages=max_pages,
        user_agent="test-agent/0.1 (tests)",
        country="united-kingdom",
        request_delay_seconds=0.5,
    )


def run(cfg, session, sleeps=None):
    sleeps = sleeps if sleeps is not None else []
    return download_sample(cfg, session=session, sleep=sleeps.append, today=date(2026, 1, 2))


def read_records(cfg):
    path = cfg.raw_dir / "products.jsonl"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]


def jpeg_bytes(width=40, height=20, colour=(200, 30, 30)):
    buffer = io.BytesIO()
    Image.new("RGB", (width, height), colour).save(buffer, format="JPEG")
    return buffer.getvalue()


def images_for(*codes):
    return {f"{IMG_BASE}{c}.jpg": jpeg_bytes() for c in codes}


def test_skips_products_without_english_ingredients(tmp_path):
    cfg = make_config(tmp_path)
    pages = {1: [product("111", text=None), product("222", text="   "), product("333")]}
    run(cfg, FakeSession(pages, images_for("111", "222", "333")))
    assert [r["barcode"] for r in read_records(cfg)] == ["333"]


def test_skips_products_without_ingredients_image(tmp_path):
    cfg = make_config(tmp_path)
    no_selected = product("333", image=False)
    del no_selected["selected_images"]
    pages = {
        1: [
            product("111", image=False),  # selected_images has only "front"
            no_selected,  # no selected_images at all (but numbered "images" present)
            product("222"),
        ]
    }
    run(cfg, FakeSession(pages, images_for("111", "222", "333")))
    assert [r["barcode"] for r in read_records(cfg)] == ["222"]


def test_ingredients_image_url_is_the_english_display_image(tmp_path):
    cfg = make_config(tmp_path)
    session = FakeSession({1: [product("111")]}, images_for("111"))
    run(cfg, session)
    assert read_records(cfg)[0]["image_url"] == f"{IMG_BASE}111.jpg"
    image_urls = [c["url"] for c in session.calls if c["url"].startswith(IMG_BASE)]
    assert image_urls == [f"{IMG_BASE}111.jpg"]


def test_ingredients_image_comes_from_product_endpoint_not_search(tmp_path):
    cfg = make_config(tmp_path)
    session = FakeSession({1: [product("111")]}, images_for("111"))
    run(cfg, session)
    assert session.detail_codes() == ["111"]
    detail = next(c for c in session.calls if c["url"] == f"{PRODUCT_URL}111")
    assert detail["params"] == {"fields": "code,selected_images"}
    assert detail["headers"]["User-Agent"] == "test-agent/0.1 (tests)"


def test_product_endpoint_only_called_for_candidates_with_english_ingredients(tmp_path):
    cfg = make_config(tmp_path)
    pages = {1: [product("111", text=None), product("222"), product("333", text="  ")]}
    session = FakeSession(pages, images_for("222"))
    run(cfg, session)
    assert session.detail_codes() == ["222"]


def test_product_endpoint_not_called_again_for_already_downloaded(tmp_path):
    cfg = make_config(tmp_path)
    pages = {1: [product("111"), product("222")]}
    run(cfg, FakeSession(pages, images_for("111", "222")))
    session = FakeSession(pages, images_for("111", "222"))
    run(cfg, session)
    assert session.detail_codes() == []


def test_product_not_found_on_detail_endpoint_is_skipped(tmp_path):
    cfg = make_config(tmp_path)
    session = FakeSession({1: [product("111"), product("222")]}, images_for("111", "222"))
    session.pages[1][0]["code"] = "111"
    session.fail_details = set()
    original_find = session._find
    session._find = lambda code: None if code == "111" else original_find(code)
    manifest = run(cfg, session)
    assert [r["barcode"] for r in read_records(cfg)] == ["222"]
    assert manifest.skipped_no_ingredients_image == 1


def test_503_on_product_endpoint_stops_run_and_keeps_earlier_products(tmp_path):
    cfg = make_config(tmp_path)
    pages = {1: [product("111"), product("222"), product("333")]}
    session = FakeSession(pages, images_for("111", "222", "333"), fail_details={"222"})
    manifest = run(cfg, session)
    assert manifest.stopped_reason == "service_unavailable"
    assert [r["barcode"] for r in read_records(cfg)] == ["111"]
    assert session.detail_codes() == ["111", "222"]


def test_every_detail_request_delays(tmp_path):
    cfg = make_config(tmp_path)
    sleeps: list[float] = []
    run(cfg, FakeSession({1: [product("111")]}, images_for("111")), sleeps)
    # search page 1 + product endpoint + image + empty search page 2 = 4 polite requests
    assert sleeps == [0.5] * 4


def test_search_request_uses_expected_params(tmp_path):
    cfg = make_config(tmp_path)
    session = FakeSession({1: [product("111")]}, images_for("111"))
    run(cfg, session)
    params = session.calls[0]["params"]
    assert params["fields"] == FIELDS
    assert params["page_size"] == 100
    assert params["countries_tags_en"] == "united-kingdom"
    assert "states_tags" not in params
    assert "languages_tags" not in params


def test_country_comes_from_config(tmp_path):
    cfg = make_config(tmp_path).model_copy(update={"country": "ireland"})
    session = FakeSession({1: [product("111")]}, images_for("111"))
    run(cfg, session)
    assert session.calls[0]["params"]["countries_tags_en"] == "ireland"


def test_every_record_has_barcode_and_existing_image(tmp_path):
    cfg = make_config(tmp_path)
    pages = {1: [product("111"), product("222")]}
    run(cfg, FakeSession(pages, images_for("111", "222")))
    records = read_records(cfg)
    assert len(records) == 2
    for r in records:
        assert r["barcode"]
        assert r["name"]
        assert r["ingredients_text_en"]
        assert r["allergens_tags"] == ["en:milk"]
        assert r["image_url"].startswith(IMG_BASE)
        assert Path(r["image_path"]).is_file()
        assert r["image_path"].endswith(f"{r['barcode']}.jpg")


def test_rerun_does_not_duplicate_or_redownload(tmp_path):
    cfg = make_config(tmp_path)
    pages = {1: [product("111"), product("222")]}
    images = images_for("111", "222")
    run(cfg, FakeSession(pages, images))
    first = (cfg.raw_dir / "products.jsonl").read_text(encoding="utf-8")

    second = FakeSession(pages, images)
    run(cfg, second)
    assert (cfg.raw_dir / "products.jsonl").read_text(encoding="utf-8") == first
    assert len(read_records(cfg)) == 2
    assert [c for c in second.calls if c["url"].startswith(IMG_BASE)] == []


def test_rerun_redownloads_missing_image_file(tmp_path):
    cfg = make_config(tmp_path)
    pages = {1: [product("111")]}
    images = images_for("111")
    run(cfg, FakeSession(pages, images))
    (cfg.images_dir / "111.jpg").unlink()
    run(cfg, FakeSession(pages, images))
    assert (cfg.images_dir / "111.jpg").is_file()
    assert len(read_records(cfg)) == 1


def test_stops_at_sample_size(tmp_path):
    cfg = make_config(tmp_path, sample_size=3)
    pages = {
        1: [product("111"), product("222")],
        2: [product("333"), product("444")],
        3: [product("555")],
    }
    session = FakeSession(pages, images_for("111", "222", "333", "444", "555"))
    manifest = run(cfg, session)
    assert len(read_records(cfg)) == 3
    assert session.search_pages() == [1, 2]
    assert manifest.stopped_reason == "sample_size_reached"


def test_stops_at_max_pages(tmp_path):
    cfg = make_config(tmp_path, sample_size=50, max_pages=2)
    pages = {i: [product(f"{i}0{j}") for j in range(2)] for i in range(1, 6)}
    codes = [p["code"] for plist in pages.values() for p in plist]
    session = FakeSession(pages, images_for(*codes))
    manifest = run(cfg, session)
    assert session.search_pages() == [1, 2]
    assert manifest.pages_fetched == 2
    assert manifest.stopped_reason == "max_pages_reached"
    assert len(read_records(cfg)) == 4


def test_stops_when_results_run_out(tmp_path):
    cfg = make_config(tmp_path, sample_size=50)
    manifest = run(cfg, FakeSession({1: [product("111")]}, images_for("111")))
    assert manifest.records_total == 1
    assert manifest.stopped_reason == "no_more_results"


def test_image_download_failure_skips_product(tmp_path):
    cfg = make_config(tmp_path)
    pages = {1: [product("111"), product("222")]}
    manifest = run(cfg, FakeSession(pages, images_for("222")))  # 111 -> 404
    assert [r["barcode"] for r in read_records(cfg)] == ["222"]
    assert manifest.skipped_image_download_failed == 1
    assert not (cfg.images_dir / "111.jpg").exists()


@pytest.mark.parametrize("bad", ["", "abc", "12 34", "../evil"])
def test_skips_invalid_barcodes(tmp_path, bad):
    cfg = make_config(tmp_path)
    manifest = run(cfg, FakeSession({1: [product(bad), product("222")]}, images_for("222")))
    assert [r["barcode"] for r in read_records(cfg)] == ["222"]
    assert manifest.skipped_invalid_barcode == 1


def test_every_request_sends_user_agent_and_delays(tmp_path):
    cfg = make_config(tmp_path)
    session = FakeSession({1: [product("111")]}, images_for("111"))
    sleeps = []
    run(cfg, session, sleeps)
    assert session.calls
    for call in session.calls:
        assert call["headers"]["User-Agent"] == "test-agent/0.1 (tests)"
    assert len(sleeps) == len(session.calls)
    assert all(s == 0.5 for s in sleeps)


def test_503_on_search_stops_run_and_keeps_earlier_pages(tmp_path):
    cfg = make_config(tmp_path)
    pages = {1: [product("111")], 2: [product("222")], 3: [product("333")]}
    session = FakeSession(pages, images_for("111", "222", "333"), fail_pages={2})
    manifest = run(cfg, session)
    assert [r["barcode"] for r in read_records(cfg)] == ["111"]
    assert manifest.stopped_reason == "service_unavailable"
    assert manifest.pages_fetched == 1  # the failed page 2 does not count as fetched
    assert session.search_pages() == [1, 2]  # page 2 tried once, no retry, no page 3
    assert (cfg.raw_dir / "MANIFEST.json").is_file()


def test_503_on_first_page_saves_empty_result_without_raising(tmp_path):
    cfg = make_config(tmp_path)
    session = FakeSession({1: [product("111")]}, images_for("111"), fail_pages={1})
    manifest = run(cfg, session)
    assert manifest.records_total == 0
    assert manifest.stopped_reason == "service_unavailable"
    assert session.search_pages() == [1]


def test_503_on_image_stops_run_and_keeps_earlier_products(tmp_path):
    cfg = make_config(tmp_path)
    pages = {1: [product("111"), product("222"), product("333")]}
    session = FakeSession(
        pages, images_for("111", "222", "333"), fail_images={f"{IMG_BASE}222.jpg"}
    )
    manifest = run(cfg, session)
    assert [r["barcode"] for r in read_records(cfg)] == ["111"]
    assert manifest.stopped_reason == "service_unavailable"
    assert not (cfg.images_dir / "222.jpg").exists()
    image_calls = [c["url"] for c in session.calls if c["url"].startswith(IMG_BASE)]
    assert image_calls == [f"{IMG_BASE}111.jpg", f"{IMG_BASE}222.jpg"]  # no retry, no 333


def test_per_page_stats_are_in_manifest_and_logged(tmp_path, caplog):
    cfg = make_config(tmp_path)
    pages = {
        1: [product("111"), product("222", text=None), product("333", image=False)],
        2: [product("444"), product("abc")],
    }
    caplog.set_level(logging.INFO, logger="can_i_eat_this.data.download")
    manifest = run(cfg, FakeSession(pages, images_for("111", "444")))

    p1, p2 = manifest.pages
    assert (p1.page, p1.seen, p1.kept) == (1, 3, 1)
    assert p1.skipped_no_english_ingredients == 1
    assert p1.skipped_no_ingredients_image == 1
    assert (p2.page, p2.seen, p2.kept) == (2, 2, 1)
    assert p2.skipped_invalid_barcode == 1

    messages = [r.getMessage() for r in caplog.records]
    assert any("page 1" in m and "seen=3" in m and "kept=1" in m for m in messages)
    assert any("page 2" in m and "seen=2" in m and "kept=1" in m for m in messages)


def test_manifest_has_date_totals_and_keep_rate(tmp_path):
    cfg = make_config(tmp_path)
    pages = {
        1: [
            product("111"),
            product("222", text=None),
            product("333", image=False),
            product("444"),
        ]
    }
    manifest = run(cfg, FakeSession(pages, images_for("111", "444")))
    on_disk = json.loads((cfg.raw_dir / "MANIFEST.json").read_text(encoding="utf-8"))
    assert on_disk["download_date"] == "2026-01-02"
    assert on_disk["records_total"] == 2
    assert on_disk["new_records"] == 2
    assert on_disk["products_seen"] == 4
    assert on_disk["pages_fetched"] == 1
    assert on_disk["skipped_no_english_ingredients"] == 1
    assert on_disk["skipped_no_ingredients_image"] == 1
    assert on_disk["keep_rate"] == 0.5
    assert manifest.records_total == 2


def test_attribution_file_credits_open_food_facts_with_both_licences():
    text = (REPO_ROOT / "ATTRIBUTION.md").read_text(encoding="utf-8")
    assert "Open Food Facts" in text
    assert "opendatacommons.org/licenses/odbl" in text
    assert "creativecommons.org/licenses/by-sa" in text


# --- full-size images -----------------------------------------------------------------------

DISPLAY = IMG_BASE + "{code}/ingredients_en.63.400.jpg"
FULL = IMG_BASE + "{code}/ingredients_en.63.full.jpg"


def test_full_image_url_swaps_only_the_400_suffix():
    assert full_image_url("https://x.test/a/ingredients_en.63.400.jpg") == (
        "https://x.test/a/ingredients_en.63.full.jpg"
    )
    # Anything else is left alone: we cannot guess another URL.
    assert full_image_url("https://x.test/a/ingredients_en.63.200.jpg") == (
        "https://x.test/a/ingredients_en.63.200.jpg"
    )
    assert full_image_url("https://x.test/a.400.jpg/b.jpg") == "https://x.test/a.400.jpg/b.jpg"


def test_download_saves_the_full_size_image_and_keeps_the_display_url(tmp_path):
    cfg = make_config(tmp_path)
    code = "111"
    pages = {1: [product(code, url=DISPLAY.format(code=code))]}
    full = jpeg_bytes(300, 120)
    session = FakeSession(pages, {FULL.format(code=code): full})
    run(cfg, session)
    image_urls = [c["url"] for c in session.calls if c["url"].startswith(IMG_BASE)]
    assert image_urls == [FULL.format(code=code)]  # the display image is never downloaded
    record = read_records(cfg)[0]
    assert record["image_url"] == FULL.format(code=code)
    assert record["display_image_url"] == DISPLAY.format(code=code)
    assert (record["image_width"], record["image_height"]) == (300, 120)
    assert (cfg.images_dir / "111.jpg").read_bytes() == full


def test_unreadable_image_bytes_are_skipped_and_leave_no_file(tmp_path):
    cfg = make_config(tmp_path)
    images = {f"{IMG_BASE}111.jpg": b"<html>not an image</html>", **images_for("222")}
    manifest = run(cfg, FakeSession({1: [product("111"), product("222")]}, images))
    assert [r["barcode"] for r in read_records(cfg)] == ["222"]
    assert manifest.skipped_image_download_failed == 1
    assert not (cfg.images_dir / "111.jpg").exists()


def test_records_from_before_full_size_images_still_load(tmp_path):
    cfg = make_config(tmp_path)
    write_old_records(cfg, ["111"])
    session = FakeSession({1: [product("111")]}, {})
    run(cfg, session)
    assert read_records(cfg)[0]["barcode"] == "111"
    assert [c for c in session.calls if c["url"].startswith(IMG_BASE)] == []


# --- re-fetching the existing images --------------------------------------------------------


def write_old_records(cfg, codes, small=(40, 10)):
    """products.jsonl rows and image files as the first (display-size) download left them."""
    cfg.images_dir.mkdir(parents=True, exist_ok=True)
    lines = []
    for code in codes:
        path = cfg.images_dir / f"{code}.jpg"
        path.write_bytes(jpeg_bytes(*small))
        lines.append(
            json.dumps(
                {
                    "barcode": code,
                    "name": f"Product {code}",
                    "ingredients_text_en": "water",
                    "allergens_tags": [],
                    "image_url": DISPLAY.format(code=code),
                    "image_path": path.as_posix(),
                }
            )
        )
    (cfg.raw_dir / "products.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def full_images(*codes, size=(900, 300)):
    return {FULL.format(code=c): jpeg_bytes(*size, colour=(10, 10, 200)) for c in codes}


def refetch(cfg, session, sleeps=None):
    sleeps = sleeps if sleeps is not None else []
    return refetch_images(cfg, session=session, sleep=sleeps.append)


def test_refetch_replaces_images_without_searching(tmp_path):
    cfg = make_config(tmp_path)
    write_old_records(cfg, ["111", "222"])
    session = FakeSession({}, full_images("111", "222"))
    result = refetch(cfg, session)
    assert result.refetched == 2
    assert [c["url"] for c in session.calls] == [FULL.format(code="111"), FULL.format(code="222")]
    for code in ("111", "222"):
        with Image.open(cfg.images_dir / f"{code}.jpg") as image:
            assert image.size == (900, 300)


def test_refetch_updates_records_but_keeps_paths_order_and_other_fields(tmp_path):
    cfg = make_config(tmp_path)
    write_old_records(cfg, ["222", "111"])
    before = read_records(cfg)
    refetch(cfg, FakeSession({}, full_images("111", "222")))
    after = read_records(cfg)
    assert [r["barcode"] for r in after] == ["222", "111"]
    for old, new in zip(before, after, strict=True):
        assert new["image_path"] == old["image_path"]
        assert new["name"] == old["name"]
        assert new["ingredients_text_en"] == old["ingredients_text_en"]
        assert new["image_url"] == FULL.format(code=old["barcode"])
        assert new["display_image_url"] == old["image_url"]
        assert (new["image_width"], new["image_height"]) == (900, 300)


def test_refetch_waits_after_every_request(tmp_path):
    cfg = make_config(tmp_path)
    write_old_records(cfg, ["111", "222", "333"])
    sleeps: list[float] = []
    refetch(cfg, FakeSession({}, full_images("111", "222", "333")), sleeps)
    assert sleeps == [0.5, 0.5, 0.5]


def test_refetch_sends_the_user_agent(tmp_path):
    cfg = make_config(tmp_path)
    write_old_records(cfg, ["111"])
    session = FakeSession({}, full_images("111"))
    refetch(cfg, session)
    assert session.calls[0]["headers"]["User-Agent"] == "test-agent/0.1 (tests)"


def test_refetch_stops_on_503_and_keeps_what_was_done(tmp_path):
    cfg = make_config(tmp_path)
    write_old_records(cfg, ["111", "222", "333"])
    fail = {FULL.format(code="222")}
    session = FakeSession({}, full_images("111", "222", "333"), fail_images=fail)
    result = refetch(cfg, session)
    assert result.stopped_reason == "service_unavailable"
    assert result.refetched == 1
    assert [c["url"] for c in session.calls] == [FULL.format(code="111"), FULL.format(code="222")]
    records = {r["barcode"]: r for r in read_records(cfg)}
    assert records["111"]["image_width"] == 900
    assert records["222"].get("image_width") is None
    assert records["222"]["image_url"] == DISPLAY.format(code="222")  # untouched
    with Image.open(cfg.images_dir / "222.jpg") as image:
        assert image.size == (40, 10)  # old image still there


def test_refetch_resumes_and_skips_images_already_replaced(tmp_path):
    cfg = make_config(tmp_path)
    write_old_records(cfg, ["111", "222", "333"])
    fail = {FULL.format(code="222")}
    refetch(cfg, FakeSession({}, full_images("111", "222", "333"), fail_images=fail))
    second = FakeSession({}, full_images("111", "222", "333"))
    result = refetch(cfg, second)
    assert [c["url"] for c in second.calls] == [FULL.format(code="222"), FULL.format(code="333")]
    assert result.already_done == 1
    assert result.refetched == 2
    assert result.stopped_reason == "completed"
    assert all(r["image_width"] == 900 for r in read_records(cfg))


def test_refetch_keeps_the_old_image_when_a_download_fails_or_is_not_an_image(tmp_path):
    cfg = make_config(tmp_path)
    write_old_records(cfg, ["111", "222", "333"])
    images = full_images("333")
    images[FULL.format(code="222")] = b"<html>error</html>"  # 111 is missing -> 404
    result = refetch(cfg, FakeSession({}, images))
    assert result.refetched == 1
    assert result.failed == 2
    assert result.stopped_reason == "completed"
    for code in ("111", "222"):
        with Image.open(cfg.images_dir / f"{code}.jpg") as image:
            assert image.size == (40, 10)
    assert {r["barcode"]: r.get("image_width") for r in read_records(cfg)} == {
        "111": None,
        "222": None,
        "333": 900,
    }


def test_refetch_does_not_touch_the_manifest(tmp_path):
    cfg = make_config(tmp_path)
    write_old_records(cfg, ["111"])
    (cfg.raw_dir / "MANIFEST.json").write_text('{"sentinel": 1}\n', encoding="utf-8")
    refetch(cfg, FakeSession({}, full_images("111")))
    assert (cfg.raw_dir / "MANIFEST.json").read_text(encoding="utf-8") == '{"sentinel": 1}\n'


def test_refetch_without_products_file_is_a_clear_error(tmp_path):
    cfg = make_config(tmp_path)
    with pytest.raises(FileNotFoundError, match="products.jsonl"):
        refetch(cfg, FakeSession({}, {}))
