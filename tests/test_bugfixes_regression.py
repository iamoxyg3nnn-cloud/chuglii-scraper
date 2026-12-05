"""Regression tests for bugs identified and fixed across the scraper fleet."""
from __future__ import annotations

import base64
import json
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


# ─── 1. BornToBeFuck timestamped HLS + 404 vs UNAVAILABLE ───────────────────

def test_btb_resolve_stream_state_matches_timestamped_index(monkeypatch):
    from scraper.categories.onlyfans.sources import borntobefuck as btb

    frag_html = (
        '<video><source src="https://content.zavastream.com/uuid-1/uuid-2/index.1774644263.m3u8"></video>'
    )
    monkeypatch.setattr(btb, "player_fragment", lambda vid: frag_html)
    monkeypatch.setattr(btb, "parse_master", lambda u: [{"embed_url": u, "quality_score": 720}])

    master, servers, unreadable = btb.resolve_stream_state("25247")
    assert unreadable is False
    assert master == "https://content.zavastream.com/uuid-1/uuid-2/index.1774644263.m3u8"
    assert len(servers) == 1


def test_btb_404_returns_none_not_unavailable(monkeypatch):
    from scraper.categories.onlyfans.sources import borntobefuck as btb

    def fake_fetch(url, **kwargs):
        fake_fetch.last_status = 404
        return None

    fake_fetch.last_status = 404
    monkeypatch.setattr(btb, "fetch_page", fake_fetch)

    assert btb.scrape_metadata_from_watch("25256") is None
    assert btb.player_fragment("25256") is None

    def fake_err(url, **kwargs):
        fake_err.last_status = 502
        return None

    fake_err.last_status = 502
    monkeypatch.setattr(btb, "fetch_page", fake_err)

    assert btb.scrape_metadata_from_watch("25257") is btb.UNAVAILABLE
    assert btb.player_fragment("25257") is btb.UNAVAILABLE


# ─── 2. uxj838238 query URLs, dynamic ID resolution & 栏目ID错误 ────────────

def test_uxj_parse_item_url_supports_php_and_html():
    from scraper.categories.chinese.sources import uxj838238 as u

    assert u.parse_item_url("/video.php?id=128607005") == ("128607005", "video")
    assert u.parse_item_url("https://uxj.838238.xyz/torrent.php?id=12285597496235005") == (
        "12285597496235005",
        "torrent",
    )
    assert u.parse_item_url("/video/1286070496.html") == ("1286070496", "video")
    assert u.parse_item_url("/torrent/998877.html") == ("998877", "torrent")


def _wrap_uxj_inner(inner_html: str) -> str:
    b64 = base64.b64encode(inner_html.encode("utf-8")).decode("ascii")[::-1]
    return (
        "<script>function f1(x){var y = window.atob(x);return y;}"
        f"var v = f1('{b64}'.split('').reverse().join(''));</script>" + (" " * 900)
    )


def test_uxj_dynamic_category_disambiguation_and_err_msg(monkeypatch):
    from scraper.categories.chinese.sources import uxj838238 as u
    from scraper.categories.listing_errors import ListingUnavailable

    tpl_links = (
        '<a href="/list.php?id=200015&page=1"><script>d(\''
        + base64.b64encode("国产精品".encode()).decode()
        + '\')</script></a>'
        '<a href="/list.php?id=180015&page=1"><script>d(\''
        + base64.b64encode("网黄女神".encode()).decode()
        + '\')</script></a>'
        '<a href="/list.php?id=10016&page=1"><script>d(\''
        + base64.b64encode("国产专区".encode()).decode()
        + '\')</script></a>'
        '<a href="/list.php?id=70016&page=1"><script>d(\''
        + base64.b64encode("网黄女神".encode()).decode()
        + '\')</script></a>'
    )
    tpl_js = f"var _h = '{base64.b64encode(tpl_links.encode()).decode()}';"
    home_html = _wrap_uxj_inner("loadScript('/js/i12345.js', 'h', ()=>{});")

    list_payload = {
        "p": {"t": 1140},
        "cn": "网黄女神",
        "ci": "180015",
        "l": {"a": [{"url": "/video.php?id=555005", "title": "Test Video", "pic": "https://img/1.jpg"}]},
    }
    list_html = _wrap_uxj_inner(
        "<script>var j_b64 = '"
        + base64.b64encode(json.dumps(list_payload).encode()).decode()
        + "';</script>"
    )
    err_html = _wrap_uxj_inner('<div class="err-page"><p class="err-msg">栏目ID错误。</p></div>')

    u._LIVE_CAT_MAP.clear()
    u._LIVE_CAT_FETCHED_AT = 0.0

    class Resp:
        def __init__(self, txt):
            self.status = 200
            self.html_content = txt

    seen_urls = []

    def fake_fetch(url, **kw):
        seen_urls.append(url)
        if url.endswith("/"):
            return Resp(home_html)
        if "/js/i12345.js" in url:
            return Resp(tpl_js)
        if "id=180015&page=1" in url:
            return Resp(list_html)
        return Resp(err_html)

    monkeypatch.setattr(u, "fetch_page", fake_fetch)

    live_map = u.discover_live_category_ids(force_refresh=True)
    assert live_map[("网黄女神", "video")] == "180015"
    assert live_map[("网黄女神", "torrent")] == "70016"

    items, total = u.scrape_listing("20090496", 1)
    assert total == 1140
    assert len(items) == 1
    assert items[0]["source_post_id"] == "555005"
    assert items[0]["category_id"] == "20090496"
    assert any("list.php?id=180015&page=1" in url for url in seen_urls)

    # Stale/error response raises ListingUnavailable rather than returning [] (true end = 0)
    with pytest.raises(ListingUnavailable):
        u.scrape_listing("20030496", 1)


# ─── 3. net.py: _proxy_get 404/origin error & no double proxy call ───────────

def test_net_proxy_get_preserves_404_and_rejects_origin_error(monkeypatch, tmp_path):
    from scraper import net

    monkeypatch.setattr(net, "_HTTP_DIR", tmp_path / "http")
    monkeypatch.setattr(net, "_CF_DIR", tmp_path / "cf")
    monkeypatch.setattr(net, "PROXY_FALLBACK", True)
    monkeypatch.setattr(net, "PROXY_ATTEMPTS_PER_FETCH", 3)

    events = []

    class Pool:
        def get_proxy(self, target_url=None, rotate=False, exclude=None):
            return "http://9.9.9.9:8080"

        def report_failure(self, proxy, url=None):
            events.append(("fail", proxy))

        def report_success(self, proxy, url=None, latency=0):
            events.append(("ok", proxy))

        def ensure_for_host(self, url):
            return False

    monkeypatch.setattr(net, "_proxy_pool", lambda: Pool())

    # 1) HTTP 200 origin error must NOT succeed through proxy
    monkeypatch.setattr(
        net,
        "_plain_get",
        lambda *a, **k: net.Page(url=a[0], status=200, body=b"", error=True),
    )
    assert net._proxy_get("https://origin-err.test/p/1", 5.0, None, None, "origin-err.test") is None
    assert all(ev[0] == "fail" for ev in events)

    # 2) HTTP 404 through proxy IS returned and marks proxy healthy (not evicted)
    events.clear()
    monkeypatch.setattr(
        net,
        "_plain_get",
        lambda *a, **k: net.Page(url=a[0], status=404, body=b""),
    )
    p404 = net._proxy_get("https://madouhd.cc/category/cate3/99/", 5.0, None, None, "madouhd.cc")
    assert p404 is not None and p404.status == 404 and p404.via == "proxy"
    assert events == [("ok", "http://9.9.9.9:8080")]


def test_net_blocked_host_does_not_double_call_proxy_get(monkeypatch, tmp_path):
    from scraper import net

    monkeypatch.setattr(net, "_HTTP_DIR", tmp_path / "http")
    monkeypatch.setattr(net, "_CF_DIR", tmp_path / "cf")
    monkeypatch.setattr(net, "HOST_MIN_INTERVAL", 0.0)
    monkeypatch.setattr(net, "PROXY_FALLBACK", True)
    net._BLOCKED_HOSTS.clear()
    net._BLOCKED_HOSTS["blocked.test"] = time.time()

    proxy_calls = []
    monkeypatch.setattr(net, "_proxy_get", lambda *a, **k: proxy_calls.append(a) or None)
    monkeypatch.setattr(net, "_plain_get", lambda *a, **k: net.Page(url=a[0], status=403, body=b"", challenge=True))
    monkeypatch.setattr(net, "_solve_cloudflare", lambda *a, **k: None)

    page = net.fetch("https://blocked.test/x", retries=3)
    assert page is not None and page.challenge is True
    assert len(proxy_calls) == 1, f"expected 1 _proxy_get call, got {len(proxy_calls)}"


# ─── 4. proxy_pool.py: newest-first pick & no tautology re-probe ────────────

def test_proxy_pool_picks_newest_lowest_latency_and_skips_fresh_reprobe(monkeypatch, tmp_path):
    from scraper import proxy_pool

    monkeypatch.setattr(proxy_pool, "STATE_PATH", tmp_path / "state.json")
    pool = proxy_pool.AutoProxyPool()
    pool.ensure_started = lambda *a, **k: True

    now = time.time()
    pool._entries["http://old-stale:80"] = {
        "hosts": {"madouhd.cc": now - 1000},
        "ok": 2,
        "fail": 0,
        "last_ok": now - 1000,
        "latency": 50,
    }
    pool._entries["http://fresh-fast:80"] = {
        "hosts": {"madouhd.cc": now - 5},
        "ok": 1,
        "fail": 0,
        "last_ok": now - 5,
        "latency": 120,
    }
    assert pool.get_proxy("https://madouhd.cc/cat/1") == "http://fresh-fast:80"

    # refresh() skips already-fresh entries when new candidates exist
    probed = []
    monkeypatch.setattr(pool, "harvest_candidates", lambda *a, **k: ["http://fresh-fast:80", "http://new-cand:80"])
    monkeypatch.setattr(pool, "_probe_proxy", lambda cand, tgt=None: probed.append(cand) or cand)
    monkeypatch.setattr(proxy_pool, "MIN_PER_HOST", 5)

    pool.refresh(targets=["https://madouhd.cc/cat/1"], max_probes=10, workers=1)
    assert "http://new-cand:80" in probed
    assert "http://fresh-fast:80" not in probed


# ─── 5. Translation exponential backoff & bounded backfill ──────────────────

def test_translate_exponential_backoff_and_backfill_early_stop(monkeypatch, tmp_path):
    from scraper.categories.chinese import translate as tr
    from scraper.categories._translate_common import run_backfill_batch

    monkeypatch.setattr(tr, "_CACHE_PATH", tmp_path / "tr.json")
    monkeypatch.setattr(tr, "_cache", {})
    monkeypatch.setattr(tr, "_cache_loaded", True)
    monkeypatch.setattr(tr, "_fail_streak", 0)
    monkeypatch.setattr(tr, "_endpoint_down_until", 0.0)
    monkeypatch.setattr(tr.time, "sleep", lambda s: None)
    monkeypatch.setattr(tr.urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("429")))

    # Hit streak limit -> cooldown 60s; then reset down_until and hit 1 more failure -> 120s
    for i in range(tr._FAIL_STREAK_LIMIT):
        tr.translate_to_en(f"中文标题{i}", retries=1)
    first_cool = tr.cooldown_remaining()
    assert 50 <= first_cool <= 65

    tr._endpoint_down_until = 0.0
    tr.translate_to_en("中文标题next", retries=1)
    second_cool = tr.cooldown_remaining()
    assert second_cool >= first_cool * 1.5, f"expected escalated cooldown, got {first_cool} -> {second_cool}"

    # run_backfill_batch stops cleanly after max_throttle_cycles instead of looping all 500
    calls = []
    ok, fail = run_backfill_batch(
        [{"source_post_id": str(i), "title": f"标题{i}"} for i in range(100)],
        translate_fn=lambda t: calls.append(t) or None,
        save_cache_fn=lambda: None,
        flush_fn=lambda b: len(b),
        build_item_fn=lambda r, en: {"id": r["source_post_id"], "title_en": en},
        cooldown_remaining_fn=lambda: 30.0,
        max_minutes=1.0,
        sleep_seconds=0.0,
        max_throttle_cycles=2,
    )
    assert ok == 0
    assert len(calls) < 10


# ─── 6. live_worker has_frame & 404 handling ────────────────────────────────

def test_live_worker_refresh_frames_sets_has_frame_true(monkeypatch):
    from scraper import live_worker as lw

    patches = []

    class FakeSession:
        def get(self, url, params=None, **kw):
            # Step 1 asks has_frame=eq.false -> return 1 row
            if (params or {}).get("has_frame") == "eq.false":
                return SimpleNamespace(json=lambda: [{"id": 999}])
            return SimpleNamespace(json=lambda: [])

        def patch(self, url, json=None, params=None, **kw):
            patches.append(json)
            return SimpleNamespace(status_code=200)

    monkeypatch.setattr(lw, "sb", lambda: ("https://sb.test", FakeSession()))
    monkeypatch.setattr(lw, "probe_quality_and_frame", lambda vid: ("720p", b"\xff\xd8jpegbytes"))

    lw.refresh_frames(5)
    assert len(patches) == 1
    assert patches[0]["has_frame"] is True
    assert patches[0]["frame_jpeg"].startswith("\\x")


def test_live_worker_ignores_404_tail_pages(monkeypatch):
    from scraper import live_worker as lw

    logs = []
    monkeypatch.setattr(lw, "log", lambda m: logs.append(m))

    def fake_get(url):
        if url.endswith("/live/3/") or url.endswith("/live/4/"):
            raise lw.HttpStatusError(404, "GET failed: upstream 404")
        return '<a class="realtime-card" href="/video/123/" aria-label="Show"><img data-src="https://img/a.jpg"></a>'

    monkeypatch.setattr(lw, "http_get", fake_get)
    streams = lw.scrape_catalogue()
    assert len(streams) == 1 and streams[0]["id"] == "123"
    assert not any("404" in line for line in logs)
