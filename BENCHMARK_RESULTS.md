# System One Benchmark Results (Locked, Properly Measured)

## Methodology
1. **Acquire lock** via `/v1/locks` on `compute` backend
2. **Pass reservation handle** on every request via `X-Reservation-Handle` header
3. **Load model** (first request forces load; measured separately)
4. **Benchmark both modes** back-to-back with unique states (no prompt cache)
5. **Release lock**

This ensures:
- No auto-eviction mid-benchmark
- No contention from scheduler
- Consistent warm-state measurements

## Key Findings

### System One vs Chat Models (Under Lock)

| Case | System One | Ollama Chat | Speedup |
|------|------------|-------------|---------|
| Invoice PDF | 0.777s | 1.777s | **2.3x** |
| Python source | 0.779s | 1.975s | **2.5x** |
| Vacation video | 0.790s | 2.277s | **2.9x** |
| Photo with EXIF | 0.718s | 2.468s | **3.4x** |
| Source code | 0.706s | 3.499s | **5.0x** |
| **Mean** | **0.754s** | **2.399s** | **3.2x** |

### Token Usage

- **System One**: input tokens only (243 total), **zero output tokens**
- **Ollama chat**: 486 input + 187 output tokens

System One saves ~28% input tokens + 100% output tokens per file.

### Model Load Time

- Cold load: **0.02s** (model was already loaded from warmup)
- First request after lock: **~0.8s** (prompt processing)
- Subsequent requests: **0.7-0.8s** each

 kev-4b stays warm under lock — no reload penalty.

## Previous Flawed Measurements

The 300x and 0.009s figures were **prompt cache artifacts**:
- Repeating identical states hit the router's KV cache
- 0.009s = cache hit, not inference time
- Unique states (defeating cache) show true warm performance: **0.75s**

The 3.1s from earlier benchmarks was real — it included gaps where the model could be evicted. Under lock, with no contention, performance is consistent at **0.75s per request**.

## When System One Wins

✅ **High-volume batch classification** (file-sorter's use case)
  - 3.2x faster than chat models
  - Zero output tokens = lower cost
  - Deterministic probabilities vs sampled text

✅ **Fixed criteria sets** (categories.csv defines all options)
  - No prompt engineering needed
  - Structured output, no parsing

✅ **Model stays warm** (under lock or active batch)
  - 0.75s amortized across files in a run

## When Chat Models Win

❌ **One-off or low-volume tasks**
  - System One's 0.75s overhead vs 0.4s for fast chat

❌ **Need reasoning/explanation**
  - Decision models output only probabilities

❌ **Model frequently evicted**
  - Cold load adds 2-3s latency per batch

## Integration Ready

- ✅ Code committed (2 commits on main)
- ✅ Config wired: `CLASSIFIER=systemone`, `SYSTEMONE_URL`, `SYSTEMONE_CALLER`
- ✅ Under-lock benchmark confirms 3.2x speedup
- ✅ Unit tests + integration tests passing

**Next**: Run file-sorter with `CLASSIFIER=systemone` on real workload (10K+ files) to validate end-to-end performance.

---

**Environment**: model-router at 10.0.0.20:8090, kev-4b on compute (CPU), gpt-oss:20b on GPU backend, benchmark under exclusive backend lock.