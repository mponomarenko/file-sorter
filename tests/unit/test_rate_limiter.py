"""Tests for rate limiter utilities."""

import time

import pytest

from app.rate_limiter import TokenBucket, FixedWindow


@pytest.mark.asyncio
async def test_token_bucket_burst():
    """Token bucket allows burst up to capacity."""
    limiter = TokenBucket(rate=2.0, burst=5)

    times = []
    for _ in range(5):
        start = time.monotonic()
        await limiter.acquire()
        times.append(time.monotonic() - start)

    # All 5 should be near-instant (burst available)
    assert all(t < 0.05 for t in times), f"Burst requests took too long: {times}"


@pytest.mark.asyncio
async def test_token_bucket_sustained_rate():
    """Token bucket sustains at configured rate after burst."""
    limiter = TokenBucket(rate=10.0, burst=1)  # 10/sec, no burst

    start = time.monotonic()
    for _ in range(5):
        await limiter.acquire()
    elapsed = time.monotonic() - start

    # 5 requests at 10/sec = ~0.5s (first is instant, then 4 more = 0.4s)
    assert 0.3 < elapsed < 0.7, f"5 requests at 10/sec took {elapsed:.2f}s"


@pytest.mark.asyncio
async def test_fixed_window_basic():
    """Fixed window allows max_requests per window."""
    limiter = FixedWindow(max_requests=3, window_seconds=1.0)

    start = time.monotonic()
    for _ in range(3):
        await limiter.acquire()

    elapsed = time.monotonic() - start

    # 3 requests should be instant (within capacity)
    assert elapsed < 0.1, f"3 requests within window took {elapsed:.2f}s"


@pytest.mark.asyncio
async def test_fixed_window_resets():
    """Fixed window resets after window_seconds."""
    limiter = FixedWindow(max_requests=2, window_seconds=0.5)

    # First window: 2 requests (instant)
    await limiter.acquire()
    await limiter.acquire()

    # Third request should wait
    start = time.monotonic()
    await limiter.acquire()
    elapsed = time.monotonic() - start

    # Should have waited ~0.5s for window reset
    assert 0.4 < elapsed < 0.7, f"Waited {elapsed:.2f}s for window reset"


@pytest.mark.asyncio
async def test_token_bucket_invalid_params():
    """Token bucket validates parameters."""
    with pytest.raises(ValueError):
        TokenBucket(rate=0, burst=10)

    with pytest.raises(ValueError):
        TokenBucket(rate=5.0, burst=0)


@pytest.mark.asyncio
async def test_fixed_window_invalid_params():
    """Fixed window validates parameters."""
    with pytest.raises(ValueError):
        FixedWindow(max_requests=0, window_seconds=60)

    with pytest.raises(ValueError):
        FixedWindow(max_requests=10, window_seconds=0)


@pytest.mark.asyncio
async def test_aidm_additive_increase():
    """AIMD: burst grows on success."""
    limiter = TokenBucket(rate=5.0, burst=10)

    assert limiter.burst == 10
    limiter.on_success()
    assert limiter.burst == 11
    limiter.on_success()
    assert limiter.burst == 12

    # Should cap at max_burst (2x initial = 20)
    for _ in range(20):
        limiter.on_success()
    assert limiter.burst == 20


@pytest.mark.asyncio
async def test_aidm_multiplicative_decrease():
    """AIMD: burst halves on failure."""
    limiter = TokenBucket(rate=5.0, burst=10)

    assert limiter.burst == 10
    limiter.on_failure()
    assert limiter.burst == 5
    limiter.on_failure()
    assert limiter.burst == 2
    limiter.on_failure()
    assert limiter.burst == 1  # Should floor at min_burst


@pytest.mark.asyncio
async def test_aidm_custom_bounds():
    """AIMD respects custom min/max bounds."""
    limiter = TokenBucket(rate=5.0, burst=10, min_burst=3, max_burst=15)

    # Test max cap
    for _ in range(10):
        limiter.on_success()
    assert limiter.burst == 15

    # Test min floor
    for _ in range(10):
        limiter.on_failure()
    assert limiter.burst == 3


@pytest.mark.asyncio
async def test_aidm_failure_drops_tokens():
    """AIMD: failure drops current tokens to prevent retry storm."""
    limiter = TokenBucket(rate=1.0, burst=5)

    # Consume all tokens
    for _ in range(5):
        await limiter.acquire()

    assert limiter.tokens < 1.0

    # Failure should drop tokens further
    limiter.on_failure()
    assert limiter.tokens <= limiter.burst
