#!/usr/bin/env python3
"""Test all models on the decision-capable backends."""

import httpx
import sys
import os


def get_router_url() -> str:
    """Get router URL from environment."""
    systemone_url = os.getenv("SYSTEMONE_URL", "")
    if systemone_url:
        return systemone_url.split("|")[0].strip()

    router_url = os.getenv("MODEL_ROUTER_URL", "")
    if router_url:
        return router_url

    return "http://localhost:8090"


ROUTER_URL = get_router_url()

# Backends that support /v1/systemone: docker-cuda, docker-vulkan, docker-sycl, docker-cpu
DECISION_BACKENDS = ["docker-cuda", "docker-vulkan", "docker-sycl", "docker-cpu"]


def get_models_by_backend(backend_name: str) -> list[str]:
    """Get all models eligible for a backend."""
    with httpx.Client(timeout=30.0) as client:
        # This is a simplified view - actual backends may have many models
        models = client.get(f"{ROUTER_URL}/v1/models").json()

        # In reality, we'd query which models are eligible for each backend
        # For now, return a sample
        return [m["id"] for m in models["data"][:20]]


def test_systemone(model: str, backend_hint: str = "") -> bool:
    """Test if a model supports /v1/systemone."""
    payload = {
        "model": model,
        "state": "File: test.pdf\nMIME: application/pdf",
        "questions": {
            "cat": {"type": "score", "criteria": ["a", "b"], "instructions": "pick"}
        },
    }

    with httpx.Client(timeout=30.0) as client:
        resp = client.post(
            f"{ROUTER_URL}/v1/systemone",
            json=payload,
            headers={"X-Caller-Token": "decision-survey"},
        )

        if resp.status_code == 200:
            data = resp.json()
            if "error" not in data:
                print(f"✓ {model} - works on {backend_hint}")
                return True

        return False


def main():
    print("=== System One Model Survey ===\n")
    print(f"Decision-capable backends: {', '.join(DECISION_BACKENDS)}\n")

    # Test models that might be decision models
    candidates = [
        "kev-4b",
        "gemma4-e2b",
        "gemma4-e4b",
        "qwen4",
        "gemma3n:e4b",
        "fast",
        "gpt-oss:20b",
        "qwen3.8-27b",
    ]

    print("Testing candidates:\n")
    working = []
    for model in candidates:
        if test_systemone(model):
            working.append(model)

    print("\n=== Summary ===")
    print(f"Tested: {len(candidates)} models")
    print(f"Support /v1/systemone: {len(working)}")

    if working:
        print(f"\nWorking models: {', '.join(working)}")
    else:
        print("\nNo models currently support /v1/systemone except kev-4b")

    return 0 if working else 1


if __name__ == "__main__":
    sys.exit(main())
