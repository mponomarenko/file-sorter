#!/bin/bash
# Benchmark all classifier modes (logprob, systemone, chat) across models
# Usage: ./benchmark.sh [router_url]
# Example: ./benchmark.sh http://10.0.0.20:8090

set -euo pipefail

ROUTER="${1:-http://10.0.0.20:8090}"
VENV=".venv/bin/python"

if [[ ! -f "$VENV" ]]; then
    echo "Error: .venv not found. Run setup first."
    exit 1
fi

echo "=== File Sorter Classifier Benchmark ==="
echo "Router: $ROUTER"
echo "Date: $(date -u '+%Y-%m-%d %H:%M UTC')"
echo ""

export CLASSIFIER=manual

# Model lists per mode
LOGPROB_MODELS=("fast" "gemma3n:e4b" "qwen3-coder-30b-a3b")
CHAT_MODELS=("fast" "qwen3-coder-30b-a3b")

echo "## Logprob Mode"
echo ""
echo "| Model | Time (s) | Avg/file (s) | Accuracy |"
echo "|-------|----------|--------------|----------|"

for model in "${LOGPROB_MODELS[@]}"; do
    result=$($VENV - <<PY
import asyncio, time
from app.classifiers.logprob import LogprobClassifier
from tests.integration.acceptance_cases import ACCEPTANCE_CASES, case_outcome

async def bench():
    clf = LogprobClassifier("$ROUTER", "$model", "bench")
    times = []
    pass_n = 0
    for case in ACCEPTANCE_CASES:
        t0 = time.perf_counter()
        try:
            resp = await clf.classify(case.filename, f"D/{case.filename}", case.mime, case.sample, {})
            times.append(time.perf_counter() - t0)
            if case_outcome(case, str(resp.path)) == "pass":
                pass_n += 1
        except Exception:
            times.append(time.perf_counter() - t0)
    await clf.close()
    total = sum(times)
    avg = total / len(times) if times else 0
    print(f"{total:.2f}|{avg:.2f}|{pass_n}/{len(ACCEPTANCE_CASES)}")

asyncio.run(bench())
PY
) || continue
    
    IFS='|' read -r total avg accuracy <<< "$result"
    echo "| $model | $total | $avg | $accuracy |"
done

echo ""
echo "## Chat Mode"
echo ""
echo "| Model | Time (s) | Avg/file (s) | Accuracy |"
echo "|-------|----------|--------------|----------|"

for model in "${CHAT_MODELS[@]}"; do
    result=$($VENV - <<PY
import asyncio, time
from app.classifiers.openai import OpenAIClassifier
from tests.integration.acceptance_cases import ACCEPTANCE_CASES, case_outcome

async def bench():
    clf = OpenAIClassifier("$ROUTER", "$model", max_concurrency=1)
    times = []
    pass_n = 0
    for case in ACCEPTANCE_CASES:
        t0 = time.perf_counter()
        try:
            resp = await clf.classify(case.filename, f"D/{case.filename}", case.mime, case.sample, {})
            times.append(time.perf_counter() - t0)
            if case_outcome(case, str(resp.path)) == "pass":
                pass_n += 1
        except Exception:
            times.append(time.perf_counter() - t0)
    await clf.close()
    total = sum(times)
    avg = total / len(times) if times else 0
    print(f"{total:.2f}|{avg:.2f}|{pass_n}/{len(ACCEPTANCE_CASES)}")

asyncio.run(bench())
PY
) || continue
    
    IFS='|' read -r total avg accuracy <<< "$result"
    echo "| $model | $total | $avg | $accuracy |"
done

echo ""
echo "## Rate Limiting Tests"
echo ""
echo "Testing token bucket with LOGPROB_RATE_LIMIT=5.0, BURST=10"
echo ""

rate_test=$($VENV - <<PY
import asyncio, time
from app.classifiers.logprob import LogprobClassifier

async def test():
    clf = LogprobClassifier(
        "$ROUTER",
        "fast",
        "bench",
        rate_limit=5.0,
        burst=10,
    )
    
    times = []
    start = time.monotonic()
    for i in range(15):
        if clf.rate_limiter:
            await clf.rate_limiter.acquire()
        times.append(time.monotonic() - start)
    
    await clf.close()
    
    # First 10 should be instant (burst), then ~0.2s each
    burst_time = times[9] if len(times) > 9 else times[-1]
    sustained_start = times[10] if len(times) > 10 else times[-1]
    sustained_elapsed = sustained_start - burst_time
    
    print(f"Burst (10 req): {burst_time:.2f}s")
    print(f"Next 5 req: {sustained_elapsed:.2f}s (expected ~1.0s at 5/sec)")
    print(f"Actual sustained rate: {5/sustained_elapsed:.1f} req/sec" if sustained_elapsed > 0 else "N/A")

asyncio.run(test())
PY
) || echo "Rate limit test failed"

echo "$rate_test"
echo ""
echo "## Retry Logic Tests"
echo ""
echo "Testing 429 retry behavior (mock server returning 429)"
echo ""

retry_test=$($VENV - <<PY
import asyncio, httpx, respx, time
from app.classifiers.logprob import LogprobClassifier

async def test():
    clf = LogprobClassifier("http://fake", "test", "bench")
    call_count = 0
    call_times = []
    
    with respx.mock:
        def return_429(request):
            nonlocal call_count
            call_count += 1
            call_times.append(time.monotonic())
            return httpx.Response(429, json={"error": "rate limited"})
        
        respx.post("http://fake/v1/chat/completions").mock(side_effect=return_429)
        
        result = await clf.classify("test.pdf", "Downloads/test.pdf", "application/pdf", "test")
        
        print(f"Total attempts: {call_count} (expected 3)")
        for i in range(len(call_times)):
            if i == 0:
                print(f"  Attempt {i+1}: t=0.00s")
            else:
                delta = call_times[i] - call_times[i-1]
                print(f"  Attempt {i+1}: waited {delta:.2f}s")
        print(f"Final result: {result.path} (expected Unknown)")

asyncio.run(test())
PY
) || echo "Retry test failed"

echo "$retry_test"
echo ""
echo "=== Benchmark Complete ==="