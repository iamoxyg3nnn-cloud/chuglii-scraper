"""Checkpoint writes that fail must be retried, not just reported.

Regression for run 47568868968: during a Supabase 530 episode
``save_checkpoint`` printed "remote sync must be retried" and nothing retried
it, so the cursor only lived in the runner's local cache and the next session
resumed from the stale remote value.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from scraper import progress  # noqa: E402


@pytest.fixture(autouse=True)
def _isolated_pending(tmp_path, monkeypatch):
    monkeypatch.setattr(progress, "_PENDING_FILE", tmp_path / "pending_checkpoints.json")
    monkeypatch.setattr(progress, "_PENDING", {})
    monkeypatch.setattr(progress, "_PENDING_LOADED", False)
    monkeypatch.setattr(progress.time, "sleep", lambda _s: None)
    yield
    monkeypatch.setattr(progress, "_PENDING", {})
    monkeypatch.setattr(progress, "_PENDING_LOADED", False)


def test_failed_write_is_queued_and_flushed_later(tmp_path, monkeypatch):
    calls = []

    def flaky(key, state):
        calls.append(key)
        return len(calls) > 1  # first save fails, the retry succeeds

    monkeypatch.setattr(progress, "set_scraper_checkpoint", flaky)
    local = tmp_path / "checkpoint.json"

    assert progress.save_checkpoint("chinese_progress", {"page": 973}, local) is False
    assert "chinese_progress" in progress.pending_checkpoints()
    assert json.loads(local.read_text(encoding="utf-8"))["page"] == 973

    # The queue survives in a file, so a flush at the next cycle boundary works.
    assert progress.flush_pending_checkpoints(attempts=2) == 1
    assert progress.pending_checkpoints() == {}


def test_successful_write_clears_a_queued_entry(tmp_path, monkeypatch):
    monkeypatch.setattr(progress, "set_scraper_checkpoint", lambda key, state: False)
    progress.save_checkpoint("studios_progress", {"cursor": 1}, tmp_path / "c.json")
    assert "studios_progress" in progress.pending_checkpoints()

    monkeypatch.setattr(progress, "set_scraper_checkpoint", lambda key, state: True)
    assert progress.save_checkpoint("studios_progress", {"cursor": 2}, tmp_path / "c.json") is True
    assert "studios_progress" not in progress.pending_checkpoints()


def test_flush_keeps_entries_while_the_data_plane_is_down(tmp_path, monkeypatch):
    monkeypatch.setattr(progress, "set_scraper_checkpoint", lambda key, state: False)
    progress.save_checkpoint("fangsung_progress", {"cursor": 5}, tmp_path / "c.json")

    assert progress.flush_pending_checkpoints(attempts=2) == 0
    assert "fangsung_progress" in progress.pending_checkpoints()
    assert json.loads(progress._PENDING_FILE.read_text(encoding="utf-8"))["fangsung_progress"]["cursor"] == 5
