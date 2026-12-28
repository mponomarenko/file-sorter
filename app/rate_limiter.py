"""Rate limiting utilities for classifier endpoints."""

import asyncio
import time
from abc import ABC, abstractmethod


class RateLimiter(ABC):
    """Abstract base class for rate limiters."""

    @abstractmethod
    async def acquire(self) -> None:
        """Acquire permission to make a request."""
        ...


class TokenBucket(RateLimiter):
    """Token bucket rate limiter with AIMD (Additive Increase, Multiplicative Decrease).

    Allows bursts up to bucket size, then sustains at rate tokens/second.
    Adjusts burst size based on success/failure feedback (AIMD algorithm).

    Example:
        limiter = TokenBucket(rate=5.0, burst=10)
        # Can do 10 requests immediately (burst)
        # Then sustains 5 requests per second
        await limiter.acquire()

        # On success: burst grows by 1 (additive increase)
        limiter.on_success()

        # On failure (429/503/529): burst halves (multiplicative decrease)
        limiter.on_failure()
    """

    def __init__(
        self, rate: float, burst: int, min_burst: int = 1, max_burst: int | None = None
    ):
        """Initialize token bucket.

        Args:
            rate: Sustained rate (tokens per second)
            burst: Maximum burst size (bucket capacity)
            min_burst: Minimum burst size (floor for AIMD)
            max_burst: Maximum burst size (ceiling for AIMD, defaults to 2x initial)
        """
        if rate <= 0:
            raise ValueError("rate must be positive")
        if burst < 1:
            raise ValueError("burst must be at least 1")

        self.rate = rate
        self.burst = burst
        self.min_burst = min_burst
        self.max_burst = max_burst or (burst * 2)
        self.tokens = float(burst)  # Start full
        self.last_update = time.monotonic()
        self._lock = asyncio.Lock()

    def on_success(self) -> None:
        """Additive increase: grow burst by 1 on success."""
        self.burst = min(self.max_burst, self.burst + 1)
        # Don't instantly add tokens, just allow larger bursts

    def on_failure(self) -> None:
        """Multiplicative decrease: halve burst on failure."""
        self.burst = max(self.min_burst, self.burst // 2)
        # Also drop current tokens to prevent immediate retry storm
        self.tokens = min(self.tokens, float(self.burst))

    async def acquire(self) -> None:
        """Acquire one token, waiting if necessary."""
        async with self._lock:
            while True:
                now = time.monotonic()
                elapsed = now - self.last_update
                self.last_update = now

                # Refill tokens based on elapsed time
                self.tokens = min(self.burst, self.tokens + elapsed * self.rate)

                if self.tokens >= 1.0:
                    # We have a token, consume it
                    self.tokens -= 1.0
                    return

                # Need to wait for next token
                wait_time = (1.0 - self.tokens) / self.rate
                await asyncio.sleep(wait_time)


class FixedWindow(RateLimiter):
    """Fixed window rate limiter.

    Allows max_requests per window seconds.

    Example:
        limiter = FixedWindow(max_requests=100, window_seconds=60)
        # Allows 100 requests per minute
        # Requests beyond 100 wait for next window
    """

    def __init__(self, max_requests: int, window_seconds: float):
        """Initialize fixed window limiter.

        Args:
            max_requests: Maximum requests per window
            window_seconds: Window size in seconds
        """
        if max_requests < 1:
            raise ValueError("max_requests must be at least 1")
        if window_seconds <= 0:
            raise ValueError("window_seconds must be positive")

        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self.window_start = time.monotonic()
        self.count = 0
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        """Acquire permission, waiting if necessary."""
        async with self._lock:
            while True:
                now = time.monotonic()

                # Check if we need to start a new window
                if now - self.window_start >= self.window_seconds:
                    self.window_start = now
                    self.count = 0

                if self.count < self.max_requests:
                    # We have capacity
                    self.count += 1
                    return

                # Wait for next window
                wait_time = self.window_seconds - (now - self.window_start)
                if wait_time > 0:
                    await asyncio.sleep(wait_time)
