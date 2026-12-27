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
    """Token bucket rate limiter.

    Allows bursts up to bucket size, then sustains at rate tokens/second.

    Example:
        limiter = TokenBucket(rate=5.0, burst=10)
        # Can do 10 requests immediately (burst)
        # Then sustains 5 requests per second
        await limiter.acquire()
    """

    def __init__(self, rate: float, burst: int):
        """Initialize token bucket.

        Args:
            rate: Sustained rate (tokens per second)
            burst: Maximum burst size (bucket capacity)
        """
        if rate <= 0:
            raise ValueError("rate must be positive")
        if burst < 1:
            raise ValueError("burst must be at least 1")

        self.rate = rate
        self.burst = burst
        self.tokens = float(burst)  # Start full
        self.last_update = time.monotonic()
        self._lock = asyncio.Lock()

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
