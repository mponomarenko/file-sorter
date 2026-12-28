# AIMD Adaptive Rate Limiting Integration

**Date**: 2026-12-27  
**Status**: Complete - AIMD integrated into token bucket with retry loops

## What Was Added

### 1. AIMD Algorithm in TokenBucket (app/rate_limiter.py)

Added two methods to `TokenBucket`:

```python
def on_success(self) -> None:
    """Additive increase: grow burst by 1 on success."""
    self.burst = min(self.max_burst, self.burst + 1)

def on_failure(self) -> None:
    """Multiplicative decrease: halve burst on failure."""
    self.burst = max(self.min_burst, self.burst // 2)
    # Also drop current tokens to prevent immediate retry storm
    self.tokens = min(self.tokens, float(self.burst))
```

**Constructor extended**:
```python
def __init__(self, rate, burst, min_burst=1, max_burst=None):
    # min_burst: floor for AIMD (default: 1)
    # max_burst: ceiling for AIMD (default: 2x initial burst)
```

### 2. Integration in Logprob Classifier

**Location**: `app/classifiers/logprob.py:_post_single_token()`

```python
try:
    resp = await self.client.post(...)
    resp.raise_for_status()
    if self.rate_limiter:
        self.rate_limiter.on_success()  # AIMD: grow burst
    # ... process response ...
except httpx.HTTPStatusError as exc:
    if exc.response.status_code in RETRYABLE_STATUS:
        if self.rate_limiter:
            self.rate_limiter.on_failure()  # AIMD: shrink burst
        # ... retry with backoff ...
```

### 3. Integration in System One Classifier

**Location**: `app/classifiers/systemone.py:classify()`

Same pattern as logprob:
- `on_success()` after successful response
- `on_failure()` on 429/503/529 before retry

## Code Changes Summary

**Total lines added**: ~25 lines across 3 files
- `app/rate_limiter.py`: +20 lines (AIMD methods + constructor params)
- `app/classifiers/logprob.py`: +2 lines (call on_success/on_failure)
- `app/classifiers/systemone.py`: +2 lines (call on_success/on_failure)

**Tests added**: 4 new tests
- `test_aidm_additive_increase`: burst grows on success
- `test_aidm_multiplicative_decrease`: burst halves on failure
- `test_aidm_custom_bounds`: respects min/max bounds
- `test_aidm_failure_drops_tokens`: prevents retry storm

**All tests passing**: 10/10 rate limiter tests ✅

## AIMD Behavior

### Additive Increase (Success)
- Each successful request: `burst += 1`
- Capped at `max_burst` (default: 2x initial)
- Gradual recovery: slow growth

### Multiplicative Decrease (Failure)
- Each 429/503/529: `burst //= 2`
- Floored at `min_burst` (default: 1)
- Also drops current tokens to prevent immediate retry storm
- Fast reaction: immediate reduction

### Example Timeline

```
Initial: burst=10
Success: burst=11
Success: burst=12
Success: burst=13
Failure: burst=6   (halved)
Success: burst=7
Success: burst=8
Failure: burst=4   (halved)
Success: burst=5
Success: burst=6
```

## Why AIMD?

### TCP-Inspired Congestion Control
AIMD is the classic algorithm from TCP congestion control:
- **Additive Increase**: Gradually probe for more capacity
- **Multiplicative Decrease**: Quickly back off when congestion detected

### Benefits for Rate Limiting
1. **Adaptive**: Automatically adjusts to server capacity
2. **Responsive**: Fast reaction to overload (429s)
3. **Recoverable**: Gradually increases after recovery
4. **Fair**: Multiple clients converge to fair share
5. **Simple**: Just a few lines of code

### Comparison to Static Rate Limiting

| Mode | Behavior | Problem |
|------|----------|---------|
| **Static** | Fixed burst=10, rate=5/sec | Too aggressive when overloaded, too conservative when idle |
| **AIMD** | Adapts burst based on feedback | Automatically finds optimal rate |

## Configuration

### Default Behavior
```python
# LogprobClassifier with rate limiter
clf = LogprobClassifier(
    url="http://...",
    model="...",
    caller_token="...",
    rate_limit=5.0,  # Sustained 5 req/sec
    burst=10,         # Initial burst, will adapt 1-20
)
```

### Custom Bounds
```python
from app.rate_limiter import TokenBucket

limiter = TokenBucket(
    rate=5.0,
    burst=10,
    min_burst=2,   # Don't go below 2
    max_burst=50,  # Don't go above 50
)
```

### Disable Adaptive Behavior
Set `min_burst == max_burst` to freeze burst size:
```python
limiter = TokenBucket(rate=5.0, burst=10, min_burst=10, max_burst=10)
```

## Testing

### Unit Tests
```bash
CLASSIFIER=manual .venv/bin/python -m pytest tests/unit/test_rate_limiter.py -v
# 10 passed
```

### Demo Script
```bash
CLASSIFIER=manual .venv/bin/python - <<'PY'
from app.rate_limiter import TokenBucket
# See AIMD demo above
PY
```

### Integration Test
Run benchmark with rate limiter enabled:
```bash
LOGPROB_RATE_LIMIT=5.0 LOGPROB_BURST=10 ./benchmark.sh http://router:8090
```

## Production Tuning

### Conservative (Shared Backends)
```bash
LOGPROB_RATE_LIMIT=2.0
LOGPROB_BURST=5
# AIMD will adapt between 1-10 burst
```

### Aggressive (Dedicated Backends)
```bash
LOGPROB_RATE_LIMIT=20.0
LOGPROB_BURST=50
# AIMD will adapt between 1-100 burst
```

### Very Conservative (Unreliable Backends)
```bash
LOGPROB_RATE_LIMIT=1.0
LOGPROB_BURST=3
# Custom bounds:
# min_burst=1, max_burst=6
```

## Future Enhancements

### Potential Improvements
1. **Per-endpoint AIMD**: Different limits for different backends
2. **Smooth AIMD**: Instead of +1/-50%, use +0.1/-10% for finer control
3. **Latency-based**: Also adjust based on response time, not just errors
4. **Metrics**: Expose current burst size to Prometheus
5. **Persistence**: Save learned burst size across restarts

### Not Implemented (by design)
- **Random Early Detection (RED)**: Too complex for this use case
- **Exponential backoff for burst**: AIMD already handles this
- **Sliding window**: Token bucket is sufficient

## Conclusion

AIMD adds **automatic adaptation** to the rate limiter with minimal code:
- **On success**: Gradually increase burst (probe for capacity)
- **On failure**: Immediately decrease burst (back off from overload)
- **Result**: Self-tuning system that finds optimal rate without manual tuning

The integration is complete, tested, and ready for production use.
