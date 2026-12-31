"""The AWS-free daily job: retries, the coverage guard, and row shape."""

from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import score_daily  # noqa: E402
from finsense_shared.sources.base import CollectedItem  # noqa: E402

FEED = "<rss><channel><item><title>{0} rises</title><link>https://n/{0}</link></item></channel></rss>"


def _too_many(url: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError(url, 429, "Too Many Requests", {}, None)


def _item(name: str) -> CollectedItem:
    return CollectedItem(title=name, url=f"https://n/{name}", text=name, source_type="news_rss")


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(score_daily.time, "sleep", lambda _s: None)


def test_collect_retries_rate_limits(monkeypatch):
    calls = []

    def fetch(url, timeout_s=8.0):
        calls.append(url)
        if len(calls) < 3:
            raise _too_many(url)
        return FEED.format("AAPL")

    monkeypatch.setattr(score_daily.news_rss, "_fetch_rss", fetch)
    items, errors = score_daily.collect(["AAPL"])
    assert [it.title for it in items["AAPL"]] == ["AAPL rises"]
    assert errors == {}
    assert score_daily.news_rss._fetch_rss is fetch


def test_collect_reports_exhausted_retries(monkeypatch):
    def fetch(url, timeout_s=8.0):
        raise _too_many(url)

    monkeypatch.setattr(score_daily.news_rss, "_fetch_rss", fetch)
    items, errors = score_daily.collect(["AAPL"])
    assert items == {"AAPL": []}
    assert "429" in next(iter(errors.values()))


def test_score_keeps_records_with_their_symbol(monkeypatch):
    def predict(texts, _context):
        return [
            {"probabilities": {"negative": 0.0, "neutral": 0.0, "positive": 1.0}}
            if "up" in t
            else {"probabilities": {"negative": 1.0, "neutral": 0.0, "positive": 0.0}}
            for t in texts
        ]

    handler = SimpleNamespace(model_fn=lambda _d: {}, predict_fn=predict)
    monkeypatch.setattr(score_daily, "load_serving_handler", lambda: handler)
    rows = score_daily.score({"A": [_item("up1"), _item("up2")], "B": [], "C": [_item("down")]}, "m")
    assert [(r["symbol"], r["score"], r["label"], r["article_count"]) for r in rows] == [
        ("A", 1.0, "positive", 2),
        ("C", -1.0, "negative", 1),
    ]
    assert rows[1]["recent_headlines"] == [{"title": "down", "url": "https://n/down"}]


def test_low_coverage_writes_nothing(monkeypatch, tmp_path):
    out = tmp_path / "sentiment.json"
    monkeypatch.setattr(score_daily, "collect", lambda symbols: ({s: [] for s in symbols}, {}))
    monkeypatch.setattr(sys, "argv", ["score_daily.py", "--model-dir", "m", "--out", str(out)])
    assert score_daily.main() == 1
    assert not out.exists()


def test_heatmap_defaults_are_scored():
    names = json.loads((score_daily.DATA_DIR / "ticker_names_us.json").read_text("utf-8"))
    source = (score_daily.REPO / "frontend/src/defaultHeatmapSymbols.ts").read_text("utf-8")
    defaults = [line.strip(" ',") for line in source.splitlines() if line.startswith("  '")]
    assert defaults and set(defaults) <= set(names)
