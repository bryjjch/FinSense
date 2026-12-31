"""Score recent news for every named ticker and write one static JSON file.

Runs the same three steps as the AWS pipeline without calling AWS: the Google News
collector and the aggregation come from ``finsense_shared``, and the model runs through
the SageMaker serving handler in-process.

    python scripts/score_daily.py --model-dir path/to/model --out sentiment.json
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import sys
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO / "src" / "lambdas"))

from finsense_shared import aggregate_predictions  # noqa: E402
from finsense_shared.sources import news_rss  # noqa: E402
from finsense_shared.sources.base import CollectedItem  # noqa: E402
from finsense_shared.tickers.universe import DATA_DIR  # noqa: E402

# What the AWS pipeline collects per symbol: half of ingestion_max_articles (15), the
# other half being reserved for Reddit, which has no credentials configured.
ARTICLES_PER_SYMBOL = 7
FETCH_WORKERS = 2
# Google News answers bursts with 429, so back off before each retry.
RETRY_DELAYS_S = (5, 15, 45)
# Below this share of tickers with news, assume the feed is blocking us and write nothing.
MIN_COVERAGE = 0.8


def load_serving_handler() -> Any:
    """Import the endpoint's inference.py by path; it is not part of a package."""
    path = REPO / "src" / "sagemaker" / "serving" / "code" / "inference.py"
    spec = importlib.util.spec_from_file_location("finsense_serving", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def collect(symbols: list[str]) -> tuple[dict[str, list[CollectedItem]], dict[str, str]]:
    """Fetch every symbol's news. The collector hides fetch errors, so record them here."""
    errors: dict[str, str] = {}
    retries: list[str] = []
    fetch = news_rss._fetch_rss

    def one(symbol: str) -> list[CollectedItem]:
        return news_rss.collect_news_rss(symbol, max_items=ARTICLES_PER_SYMBOL)

    def recording_fetch(url: str, timeout_s: float = 8.0) -> str:
        for delay in (*RETRY_DELAYS_S, None):
            try:
                return fetch(url, timeout_s)
            except OSError as e:
                permanent = isinstance(e, urllib.error.HTTPError) and e.code not in (429, 500, 502, 503)
                if delay is None or permanent:
                    errors[url] = f"{type(e).__name__}: {e}"
                    raise
                retries.append(url)
                time.sleep(delay)
        raise AssertionError("unreachable")

    news_rss._fetch_rss = recording_fetch
    try:
        with ThreadPoolExecutor(FETCH_WORKERS) as pool:
            items = dict(zip(symbols, pool.map(one, symbols)))
        print(f"{len(retries)} retries")
        return items, errors
    finally:
        news_rss._fetch_rss = fetch


def score(items: dict[str, list[CollectedItem]], model_dir: str) -> list[dict[str, Any]]:
    """Run all texts in one pass, then roll the records up per symbol."""
    serving = load_serving_handler()
    context = serving.model_fn(model_dir)
    records = iter(serving.predict_fn([it.text for its in items.values() for it in its], context))
    now = int(time.time())
    rows = []
    for symbol, its in items.items():
        if not its:
            continue
        value, label, count = aggregate_predictions([next(records) for _ in its])
        rows.append(
            {
                "symbol": symbol,
                "score": round(value, 6),
                "label": label,
                "article_count": count,
                "recent_headlines": [{"title": it.title, "url": it.url} for it in its],
                "updated_at": now,
            }
        )
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()

    symbols = sorted(json.loads((DATA_DIR / "ticker_names_us.json").read_text("utf-8")))

    start = time.monotonic()
    items, errors = collect(symbols)
    covered = sum(1 for its in items.values() if its)
    texts = sum(len(its) for its in items.values())
    print(
        f"collected {texts} articles for {covered}/{len(symbols)} tickers "
        f"in {time.monotonic() - start:.1f}s, {len(errors)} fetch errors"
    )
    for message in sorted(set(errors.values())):
        print(f"  fetch error: {message}")
    print("  no news:", ", ".join(s for s, its in items.items() if not its) or "none")
    if covered < MIN_COVERAGE * len(symbols):
        print("too few tickers have news; not writing output", file=sys.stderr)
        return 1

    start = time.monotonic()
    rows = score(items, args.model_dir)
    print(f"loaded model and scored {texts} articles in {time.monotonic() - start:.1f}s")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps({"generated_at": int(time.time()), "rows": rows}), "utf-8")
    print(f"wrote {len(rows)} rows, {args.out.stat().st_size / 1024:.0f} KB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
