#!/usr/bin/env python3
"""Classifier acceptance suite: run the shared cases against live modes.

Exercises chat (openai-compatible), logprob, and systemone classifier modes
against the same acceptance cases (tests/integration/acceptance_cases.py)
and prints a per-mode pass/fail matrix.

Each mode reads its endpoint from the environment; unset modes are skipped:
    LOGPROB_URL=http://router:8090|4|warm-scorer       (logprob mode)
    SYSTEMONE_URL=http://router:8090|4|kev-4b          (systemone mode)
    OPENAI_CLASSIFIER_URL=http://router:8090|4|model   (chat mode)
    SYSTEMONE_CALLER/LOGPROB_CALLER: caller token for router attribution

Exit code is 0 when every case that ran passed or was 'unknown' verdict
(needs review), 1 on hard failures.
"""

import asyncio
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
os.environ.setdefault("CLASSIFIER", "manual")
os.environ.setdefault("SOURCES", str(ROOT / "tests" / "data" / "src1"))

from tests.integration.acceptance_cases import ACCEPTANCE_CASES, case_outcome


def _first_endpoint(raw: str) -> tuple[str, int, str]:
    parts = raw.split("|")
    url = parts[0].strip()
    workers = int(parts[1]) if len(parts) > 1 else 4
    model = parts[2].strip() if len(parts) > 2 else ""
    if not model:
        raise SystemExit(f"Model name required in endpoint entry: {raw}")
    return url, workers, model


async def run_mode(classifier, cases) -> dict:
    results = {}
    for case in cases:
        resp = await classifier.classify(
            case.filename,
            f"Downloads/{case.filename}",
            case.mime,
            case.sample,
            {"source_path": f"Downloads/{case.filename}"},
        )
        path_str = str(resp.path)
        verdict = case_outcome(case, path_str)
        results[case.name] = (verdict, path_str, resp.metrics.get("logprob_score"))
    return results


async def main():
    cases = ACCEPTANCE_CASES
    modes: list[tuple[str, object]] = []

    logprob_url = os.environ.get("LOGPROB_URL")
    if logprob_url:
        from app.classifiers.logprob import LogprobClassifier

        url, workers, model = _first_endpoint(logprob_url.split(",")[0])
        modes.append(
            (
                f"logprob({model}@{url})",
                LogprobClassifier(
                    url=url,
                    model=model,
                    caller_token=os.environ.get("LOGPROB_CALLER", "file-sorter"),
                    max_concurrency=workers,
                ),
            )
        )

    systemone_url = os.environ.get("SYSTEMONE_URL")
    if systemone_url:
        from app.classifiers.systemone import SystemOneClassifier

        url, workers, model = _first_endpoint(systemone_url.split(",")[0])
        modes.append(
            (
                f"systemone({model}@{url})",
                SystemOneClassifier(
                    url=url,
                    model=model,
                    caller_token=os.environ.get("SYSTEMONE_CALLER", "file-sorter"),
                    max_concurrency=workers,
                ),
            )
        )

    chat_url = os.environ.get("OPENAI_CLASSIFIER_URL")
    if chat_url:
        from app.classifiers.openai import OpenAIClassifier

        url, workers, model = _first_endpoint(chat_url.split(",")[0])
        modes.append(
            (
                f"chat({model}@{url})",
                OpenAIClassifier(
                    url=url,
                    model=model,
                    max_concurrency=workers,
                ),
            )
        )

    if not modes:
        print("No classifier endpoints configured; nothing to run.")
        print("Set LOGPROB_URL, SYSTEMONE_URL, or OPENAI_CLASSIFIER_URL.")
        return 2

    exit_code = 0
    for mode_name, classifier in modes:
        print(f"\n=== {mode_name} ===")
        if not classifier.ensure_available():
            print("  SKIP: endpoint not available")
            continue
        results = await run_mode(classifier, cases)
        await classifier.close()
        for case in cases:
            verdict, path_str, _ = results[case.name]
            mark = {"pass": "PASS", "fail": "FAIL", "unknown": "UNSURE"}[verdict]
            detail = path_str
            if verdict != "pass":
                detail += f"  (expected {case.expect or case.acceptable})"
            print(f"  [{mark}] {case.name:22s} -> {detail}")
            if verdict == "fail":
                exit_code = 1

    print(f"\nSummary: {len(modes)} configured mode(s); exit={exit_code}")
    return exit_code


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
