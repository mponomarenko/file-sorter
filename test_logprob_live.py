#!/usr/bin/env python3
"""Live smoke test for the logprob classifier against a chat-model endpoint.

Configuration comes from LOGPROB_URL and LOGPROB_CALLER. URL has optional
|workers|model suffix; if the model is omitted, CLASSIFIER_MODEL is used.
"""

import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))


async def main():
    os.environ.setdefault("CLASSIFIER", "manual")

    from app.classifiers.logprob import LogprobClassifier
    from app.config import AppConfig

    cfg = AppConfig.from_env()
    url, workers, endpoint_model = cfg.logprob_endpoints()[0]
    model = cfg.CLASSIFIER_MODEL or endpoint_model
    caller = cfg.LOGPROB_CALLER

    c = LogprobClassifier(url=url, model=model, caller_token=caller, max_concurrency=2)
    print(f"Checking availability of {model} at {url}...")
    if not c.ensure_available():
        print(f"FAIL: {model} not available at {url}")
        sys.exit(1)
    print(f"OK: endpoint serves {model}")

    criteria = c.criteria()
    print(f"Categories ({len(criteria)}):")
    for i, cat in enumerate(criteria):
        print(f"  {i}. {cat}")

    test_files = [
        ("invoice_2024.pdf", "application/pdf", "Tax invoice for consulting services"),
        ("vacation_photo.jpg", "image/jpeg", ""),
        ("main.py", "text/x-python", "def main():\n    print('hello')\n"),
        ("song.mp3", "audio/mpeg", ""),
    ]
    for name, mime, sample in test_files:
        r = await c.classify(
            name,
            f"Downloads/{name}",
            mime,
            sample,
            {"source_path": f"Downloads/{name}"},
        )
        score = r.metrics.get("logprob_score")
        print(f"  {name:25s} -> {str(r.path):40s} score={score}")

    await c.close()


if __name__ == "__main__":
    asyncio.run(main())
