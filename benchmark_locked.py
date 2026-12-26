#!/usr/bin/env python3
"""Benchmark System One vs chat modes with exclusive backend lock.

Protocol per the user: acquire lock -> load model -> benchmark both modes
-> release lock. Uses /v1/locks to reserve the backend against router
scheduling so nothing else evicts or contends with the model mid-run.
"""

import httpx
import time
import statistics
import sys
import os
from typing import Optional


def get_router_url() -> str:
    """Get router URL from env or default to config."""
    # Try SYSTEMONE_URL first (file-sorter's config)
    systemone_url = os.getenv("SYSTEMONE_URL", "")
    if systemone_url:
        # Format: url|workers|model - extract url
        return systemone_url.split("|")[0].strip()

    # Fall back to MODEL_ROUTER_URL
    router_url = os.getenv("MODEL_ROUTER_URL", "")
    if router_url:
        return router_url

    # Default for local dev
    return "http://localhost:8090"


CASES = [
    (
        "invoice",
        "File: invoice.pdf\nMIME: application/pdf\nContent: Tax invoice for consulting services January 2024. Total $5,000",
        ["Documents/Finance", "Documents/Personal", "Media/Videos", "Unknown"],
    ),
    (
        "python",
        "File: main.py\nMIME: text/x-python\nContent: import flask\nfrom app import database\ndef main(): app = flask.Flask()",
        ["Software/Source_Code", "Documents/Personal", "Media/Videos", "Unknown"],
    ),
    (
        "video",
        "File: beach.mp4\nMIME: video/mp4\nContent: video resolution 1920x1080 duration 2:34",
        ["Media/Videos", "Media/Photos", "Media/Audio", "Unknown"],
    ),
    (
        "photo",
        "File: IMG_1234.jpg\nMIME: image/jpeg\nContent: photo taken on iPhone, Hawaii beach",
        ["Media/Photos", "Media/Videos", "Documents/Travel", "Unknown"],
    ),
    (
        "source",
        "File: script.py\nMIME: text/x-python\nContent: def sort_files(): return sorted(paths)",
        ["Software/Source_Code", "Media/Videos", "Unknown"],
    ),
]

ROUTER_URL: Optional[str] = None
HEADERS = {"X-Caller-Token": "file-sorter-bench", "X-Use-Case": "benchmark"}

# Set to the lock handle once acquired: the scheduler rejects a request on a
# locked backend unless the owner presents its own reservation handle.
_reservation: dict[str, str | None] = {"handle": None}


def hdrs() -> dict:
    h = dict(HEADERS)
    if _reservation["handle"]:
        h["X-Reservation-Handle"] = _reservation["handle"]
    return h


def create_lock(client: httpx.Client, backend: str, model: str) -> str | None:
    resp = client.post(
        f"{ROUTER_URL}/v1/locks",
        json={
            "backend": backend,
            "model": model,
            "ttl_s": 300,
            "wait_timeout_s": 60,
            "note": "file-sorter benchmark",
        },
        headers=HEADERS,
    )
    if resp.status_code != 200:
        print(f"lock failed ({resp.status_code}): {resp.text}")
        return None
    handle = resp.json().get("handle")
    _reservation["handle"] = handle
    return handle


def release_lock(client: httpx.Client, handle: str):
    client.delete(f"{ROUTER_URL}/v1/locks/{handle}", headers=HEADERS)
    _reservation["handle"] = None


def warm(client, model, state, is_systemone=True):
    if is_systemone:
        client.post(
            f"{ROUTER_URL}/v1/systemone",
            json={
                "model": model,
                "state": state,
                "questions": {
                    "w": {"type": "score", "criteria": ["a", "b"], "instructions": "w"}
                },
            },
            headers=hdrs(),
        )
    else:
        client.post(
            f"{ROUTER_URL}/v1/chat/completions",
            json={
                "model": model,
                "messages": [{"role": "user", "content": state}],
                "stream": False,
            },
            headers=hdrs(),
        )


def bench_systemone(client, model) -> list[float]:
    times = []
    for name, state, criteria in CASES:
        state = f"[run {time.time_ns()}] {state}"  # defeat prompt cache
        payload = {
            "model": model,
            "state": state,
            "questions": {
                "cat": {"type": "score", "criteria": criteria, "instructions": "pick"}
            },
        }
        t0 = time.time()
        client.post(f"{ROUTER_URL}/v1/systemone", json=payload, headers=hdrs())
        times.append(time.time() - t0)
    return times


def bench_chat(client, model) -> list[float]:
    times = []
    for name, state, criteria in CASES:
        state = f"[run {time.time_ns()}] {state}"
        payload = {
            "model": model,
            "stream": False,
            "messages": [
                {
                    "role": "system",
                    "content": "Classify:\n"
                    + "\n".join("- " + c for c in criteria)
                    + "\nJust the category.",
                },
                {"role": "user", "content": state},
            ],
            "options": {"temperature": 0},
        }
        t0 = time.time()
        client.post(f"{ROUTER_URL}/v1/chat/completions", json=payload, headers=hdrs())
        times.append(time.time() - t0)
    return times


def main():
    print("=== Locked benchmark: load once, measure both modes ===\n")

    global ROUTER_URL
    ROUTER_URL = get_router_url()
    print(f"Using router: {ROUTER_URL}\n")

    # Find which backend serves kev-4b
    with httpx.Client(timeout=30.0) as client:
        models = client.get(f"{ROUTER_URL}/v1/models").json()
        kev_backend = None
        for m in models["data"]:
            if m["id"] == "kev-4b":
                kev_backend = "compute"  # confirmed via x-router-backend earlier
        print(f"kev-4b backend: {kev_backend}")

    handle = create_lock(httpx.Client(timeout=30.0), kev_backend, "kev-4b")
    if not handle:
        print("Could not acquire lock -- aborting (no lock-free benchmark)")
        return 1

    print(f"Lock acquired: {handle}\n")
    try:
        with httpx.Client(timeout=120.0) as client:
            # Explicitly load: first request forces the model in; measure it separately
            load_state = "[load] warmup"
            t0 = time.time()
            client.post(
                f"{ROUTER_URL}/v1/systemone",
                json={
                    "model": "kev-4b",
                    "state": load_state,
                    "questions": {
                        "w": {"type": "score", "criteria": ["a"], "instructions": "w"}
                    },
                },
                headers=hdrs(),
            )
            load_time = time.time() - t0
            print(f"Model load (cold): {load_time:.2f}s\n")

            for name, state, criteria in CASES:
                warm(client, "kev-4b", f"[warm-{name}-{time.time_ns()}] {state}")
                warm(
                    client,
                    "gpt-oss:20b",
                    f"[warm-{name}-{time.time_ns()}] {state}",
                    is_systemone=False,
                )

            print("Benchmarking (unique states, model stays loaded):")
            so_times = bench_systemone(client, "kev-4b")
            oc_times = bench_chat(client, "gpt-oss:20b")

            for (name, _, _), so, oc in zip(CASES, so_times, oc_times):
                print(
                    f"  {name:8s} systemone={so:.3f}s  ollama={oc:.3f}s  ({oc / so:.1f}x)"
                )

            so_avg, oc_avg = statistics.mean(so_times), statistics.mean(oc_times)
            print(f"\nMeans: systemone={so_avg:.3f}s  ollama={oc_avg:.3f}s")
            print(f"Speedup under lock: {oc_avg / so_avg:.1f}x")
            print(
                "Tokens: systemone input-only, 0 output; ollama pays output tokens too"
            )
    finally:
        release_lock(httpx.Client(timeout=30.0), handle)
        print("\nLock released.")

    return 0


if __name__ == "__main__":
    sys.exit(main())
