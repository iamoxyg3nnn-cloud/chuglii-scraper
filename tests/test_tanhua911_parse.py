"""Unit and regression tests for 911tanhua.com listing, detail enrichment, and polishing."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scraper.categories.tanhua911 import categories as t911_cats  # noqa: E402
from scraper.categories.tanhua911 import polish as t911_polish  # noqa: E402
from scraper.categories.tanhua911.sources import tanhua911 as src  # noqa: E402


CARD_TMPL = """
<div class="video-item">
  <a class="flex relative overflow-hidden" href="/watch/{slug}/">
    <div class="poster bg-base2" data-url="/videos/{vid}/playback">
      <img class="w-full h-full" src="//static.gyzopjml.cc/static/web/images/loading_image.png?v=1"
           data-src="https://new2.adjykj.com/upload_01/upload/20261203/{vid}.jpeg.webp"
           data-fallback-src="https://pic.adjykj.com/upload_01/upload/20261203/{vid}.jpeg?auth_key=1796464627-0-0-abc"
           alt="{title}">
      <div class="w-full flex justify-between">
        <div class="cus-yellow-tag">探花视频</div>
        <div class="text-sm bg-black">{duration}</div>
      </div>
    </div>
  </a>
  <a class="my-1 line-clamp-2" href="/watch/{slug}/">{title}</a>
</div>
"""


def _listing_html(count: int = 2, slug_prefix: str = "fh-6ab") -> str:
    cards = "\n".join(
        CARD_TMPL.format(
            slug=f"{slug_prefix}{i}",
            vid=94366 - i,
            title=f"探花实录 测试标题 {i}",
            duration="24:38" if i == 0 else "12:01",
        )
        for i in range(count)
    )
    pager = '<ul class="cus-pagination"><a href="/category/tanhua-shipin/2/">2</a><a href="/category/tanhua-shipin/735/">735</a></ul>'
    filler = "<!-- " + "x" * 5200 + " -->"
    return f"<html><body data-page_key=\"video_category\">{cards}{pager}{filler}</body></html>"


def test_scrape_listing_parses_cards_and_pagination(monkeypatch):
    class Resp:
        status = 200
        via = "fetcher"
        challenge = False
        html_content = _listing_html(2)

    monkeypatch.setattr(src, "fetch_page", lambda url, **kw: Resp())
    items, detected_max = src.scrape_listing("tanhua-shipin", 1)
    assert len(items) == 2
    assert items[0]["source_post_id"] == "94366"
    assert items[0]["slug"] == "fh-6ab0"
    assert items[0]["thumbnail_url"] == "https://new2.adjykj.com/upload_01/upload/20261203/94366.jpeg.webp"
    assert items[0]["duration_seconds"] == 24 * 60 + 38
    assert items[0]["duration_formatted"] == "24:38"
    assert items[0]["region"] == "探花视频"
    assert items[0]["region_en"] == "Tanhua Videos"
    assert detected_max == 735


def test_scrape_listing_rejects_404_template_cards(monkeypatch):
    """Custom 404 pages still render 10 recommended .video-item cards; must return empty."""
    class Resp404:
        status = 200
        via = "fetcher"
        challenge = False
        html_content = _listing_html(1).replace('data-page_key="video_category"', 'data-page_key="error_404"')

    monkeypatch.setattr(src, "fetch_page", lambda url, **kw: Resp404())
    items, detected_max = src.scrape_listing("tanhua-shipin", 9999)
    assert items == []
    assert detected_max is None


def test_enrich_detail_skips_dead_expose_thumb_and_decoy_webm(monkeypatch):
    ld = {
        "@context": "http://schema.org",
        "@type": "VideoObject",
        "name": "测试视频标题",
        "thumbnailUrl": "https://expose.eisees.com/upload_01/upload/20261203/dead.png?auth_key=123",
        "uploadDate": "2026-12-03T10:26:27+00:00",
        "duration": "PT12M1S",
    }
    html = f"""
    <html>
      <head><script type="application/ld+json">{json.dumps(ld)}</script></head>
      <body>
        <video id="player" src="https://911tanhua.com/video/webm/onlx8pqknl34.webm"></video>
        <div id="mse" data-video_id="94372"
             data-poster="https://pic.adjykj.com/upload_01/upload/20261203/20261203.png?auth_key=999"
             data-video_tag_name="约炮,反差,制服"></div>
        <a href="/author/%E5%B0%8F%E5%AE%9D%E6%8E%A2%E8%8A%B1/">小宝探花</a>
        {"<!-- " + "y" * 2500 + " -->"}
      </body>
    </html>
    """

    class Resp:
        status = 200
        html_content = html

    monkeypatch.setattr(src, "fetch_page", lambda url, **kw: Resp())
    monkeypatch.setattr(src, "verify_playback", lambda pid, durl: True)

    card = {
        "source_site": "tanhua911",
        "source_post_id": "94372",
        "slug": "fh-6ab67668adc22",
        "title": "测试视频标题",
        "detail_url": "https://911tanhua.com/watch/fh-6ab67668adc22/",
        "thumbnail_url": "",
        "region": "制服诱惑",
        "region_en": "Uniform Temptation",
        "category_id": "zhifu-youhuo",
    }
    enriched = src.enrich_detail(card)
    assert not enriched.get("dead")
    assert enriched["full_video_url"] == "resolve"
    # Dead expose.eisees.com ignored; fell back cleanly to stripped #mse[data-poster]
    assert enriched["thumbnail_url"] == "https://pic.adjykj.com/upload_01/upload/20261203/20261203.png"
    assert enriched["duration_seconds"] == 721
    assert enriched["duration_formatted"] == "12:01"
    assert enriched["published_at"].startswith("2026-12-03T10:26:27")
    assert "小宝探花" in enriched["tags"] and "制服" in enriched["tags"]


def test_polish_sets_categories_and_blocks_underage(monkeypatch):
    monkeypatch.setattr(t911_polish, "translate_to_en", lambda t: "English Translated Title")
    rec = t911_polish.polish_tanhua911_record({
        "source_post_id": "93954",
        "slug": "onlx8pqknl34",
        "title": "极品测试标题",
        "detail_url": "https://911tanhua.com/watch/onlx8pqknl34/",
        "thumbnail_url": "https://new2.adjykj.com/upload_01/upload/20261127/test.jpeg.webp",
        "region": "探花视频",
        "region_en": "Tanhua Videos",
        "category_id": "tanhua-shipin",
        "tags": ["约炮", "嫩妹"],
    })
    assert rec["source_site"] == "tanhua911"
    assert rec["full_video_url"] == "resolve"
    assert rec["title_en"] == "English Translated Title"
    assert rec["categories"] == ["tanhua911", "tanhua-shipin"]
    assert rec["quality_score"] == 720

    with pytest.raises(ValueError):
        t911_polish.polish_tanhua911_record({
            "source_post_id": "1",
            "title": "未成年测试",
            "detail_url": "https://911tanhua.com/watch/bad/",
        })


def test_all_16_categories_registered():
    assert len(t911_cats.DEFAULT_CATEGORIES) == 16
    assert "xiaobao-tanhua" not in t911_cats.DEFAULT_CATEGORIES
