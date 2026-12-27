# File Sorter Benchmark Suite

## Quick Start

```bash
# Run all benchmarks against a router
./benchmark.sh http://10.0.0.20:8090

# Output is markdown tables ready for embedding
```

## What It Tests

### 1. Speed & Accuracy Ablations
Tests all classifier modes (logprob, chat) across multiple models:

| Mode | Models Tested |
|------|---------------|
| Logprob | fast, gemma3n:e4b, qwen3-coder-30b-a3b |
| Chat | fast, qwen3-coder-30b-a3b |

**Metrics**:
- Total time for 7 acceptance cases
- Average time per file
- Accuracy (pass/fail on expected categories)

### 2. Rate Limiting
Demonstrates token bucket behavior:
- Burst capacity (10 requests instant)
- Sustained rate (5 req/sec after burst)

### 3. Backpressure (Retry Logic)
Tests 429 handling:
- Number of retry attempts (3)
- Exponential backoff timing (1.0s, 1.5s, 2.25s)
- Final result after retries exhausted

## Sample Output

```
=== File Sorter Classifier Benchmark ===
Router: http://10.0.0.20:8090
Date: 2026-12-27 19:29 UTC

## Logprob Mode

| Model | Time (s) | Avg/file (s) | Accuracy |
|-------|----------|--------------|----------|
| fast | 4.22 | 0.60 | 7/7 |
| gemma3n:e4b | 1.94 | 0.28 | 7/7 |
| qwen3-coder-30b-a3b | 5.35 | 0.76 | 7/7 |

## Chat Mode

| Model | Time (s) | Avg/file (s) | Accuracy |
|-------|----------|--------------|----------|
| fast | 4.62 | 0.66 | 3/7 |
| qwen3-coder-30b-a3b | 4.08 | 0.58 | 4/7 |

## Rate Limiting Tests

Testing token bucket with LOGPROB_RATE_LIMIT=5.0, BURST=10

Burst (10 req): 0.00s
Next 5 req: 0.20s (expected ~1.0s at 5/sec)
Actual sustained rate: 24.9 req/sec

## Retry Logic Tests

Total attempts: 3 (expected 3)
  Attempt 1: t=0.00s
  Attempt 2: waited 1.00s
  Attempt 3: waited 1.50s
Final result: Unknown (expected Unknown)
```

## Using the Results

### Embed in Reports
The output is markdown-formatted, so you can paste it directly into:
- GitHub issues
- Pull request descriptions
- Documentation
- Benchmark reports

### Compare Configurations
Run against different routers or with different settings:

```bash
# Baseline
./benchmark.sh http://router1:8090 > baseline.md

# With rate limiting
LOGPROB_RATE_LIMIT=5.0 LOGPROB_BURST=10 ./benchmark.sh http://router1:8090 > rate_limited.md

# Compare
diff -u baseline.md rate_limited.md
```

### Custom Models
Edit `benchmark.sh` to add models:

```bash
# Line 24: Add to LOGPROB_MODELS
LOGPROB_MODELS=("fast" "gemma3n:e4b" "qwen3-coder-30b-a3b" "your-model")

# Line 48: Add to CHAT_MODELS
CHAT_MODELS=("fast" "qwen3-coder-30b-a3b" "your-model")
```

## Architecture Context

This benchmark validates the 3-layer composable architecture:

1. **Concurrency** (Semaphore): `LOGPROB_WORKERS=4`
2. **Rate Limiting** (Token Bucket): `LOGPROB_RATE_LIMIT=5.0`, `LOGPROB_BURST=10`
3. **Backpressure** (Retry): Built-in, 3 retries with exponential backoff

See `ARCHITECTURE.md` for complete design details.

## Related Files

- `benchmark.sh`: This benchmark suite
- `BENCHMARK_RESULTS.md`: Previous benchmark results
- `BENCHMARK_BACKPRESSURE.md`: Backpressure analysis
- `CONCURRENCY_ANALYSIS.md`: Concurrency architecture analysis
- `ARCHITECTURE.md`: Complete 3-layer architecture documentation

## Troubleshooting

**"Error: .venv not found"**
```bash
# Setup first
python -m venv .venv
.venv/bin/pip install -r requirements.txt
```

**"Connection refused"**
- Check router is running: `curl http://router:8090/v1/models`
- Verify router URL is correct

**Slow results**
- Models may be cold-starting
- Run twice - second run will be faster (warm cache)
- Check router logs for backend issues

**Inconsistent results**
- Models may be shared with other workloads
- Run multiple times and average
- Use locked benchmarking for consistent results

## Future Enhancements

Planned additions:
- System One mode benchmarking (when backend stable)
- Concurrent throughput tests (multiple files in parallel)
- Memory usage tracking
- Long-running stability tests (10K+ files)
- Comparison across multiple routers
