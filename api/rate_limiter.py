import time
import ipaddress
import logging
from abc import ABC, abstractmethod
from typing import Dict, List, Tuple, Set, Optional
from fastapi import Request, HTTPException
from api.config import settings

logger = logging.getLogger(__name__)


class RateLimiterBackend(ABC):
    """Abstract base class for rate limiter backends."""

    @abstractmethod
    def is_allowed(self, key: str, limit: int, window_seconds: int) -> Tuple[bool, int]:
        """
        Returns (is_allowed, retry_after_seconds).
        """
        pass

    @abstractmethod
    def reset(self) -> None:
        """Reset internal rate limiter state (useful for tests)."""
        pass


class InMemoryRateLimiter(RateLimiterBackend):
    """
    In-memory sliding window rate limiter keyed by client identifier.
    Thread-safe for single-worker runtimes; periodically purges stale keys.
    """

    def __init__(self, purge_interval_seconds: Optional[int] = None):
        self.requests: Dict[str, List[float]] = {}
        self.last_purge = time.time()
        self.purge_interval = purge_interval_seconds if purge_interval_seconds is not None else settings.rate_limits.RATE_LIMIT_GC_INTERVAL_SECONDS

    def _purge_stale(self, current_time: float, max_age: Optional[float] = None):
        age_limit = max_age if max_age is not None else settings.rate_limits.RATE_LIMIT_GC_MAX_AGE_SECONDS
        if current_time - self.last_purge > self.purge_interval:
            stale_keys = [
                k for k, timestamps in self.requests.items()
                if not timestamps or timestamps[-1] < current_time - age_limit
            ]
            for k in stale_keys:
                del self.requests[k]
            self.last_purge = current_time

    def is_allowed(self, key: str, limit: int, window_seconds: int) -> Tuple[bool, int]:
        """
        Returns (is_allowed, retry_after_seconds).
        """
        current_time = time.time()
        self._purge_stale(current_time)

        timestamps = self.requests.get(key, [])
        cutoff = current_time - window_seconds
        valid_timestamps = [t for t in timestamps if t > cutoff]

        if len(valid_timestamps) < limit:
            valid_timestamps.append(current_time)
            self.requests[key] = valid_timestamps
            return True, 0
        else:
            oldest = valid_timestamps[0]
            retry_after = max(1, int(oldest + window_seconds - current_time))
            self.requests[key] = valid_timestamps
            return False, retry_after

    def reset(self) -> None:
        """Reset all in-memory rate limiter state."""
        self.requests.clear()


class RedisRateLimiter(RateLimiterBackend):
    """
    Distributed Redis-backed sliding window rate limiter.
    Uses an atomic Lua script to enforce strict rate limits across multiple processes/workers.
    Supports configurable fail-closed vs fail-open behavior on network errors.
    """

    LUA_SLIDING_WINDOW = """
    local key = KEYS[1]
    local now = tonumber(ARGV[1])
    local window = tonumber(ARGV[2])
    local limit = tonumber(ARGV[3])
    local clearBefore = now - window

    redis.call('ZREMRANGEBYSCORE', key, 0, clearBefore)
    local currentRequests = redis.call('ZCARD', key)
    if currentRequests < limit then
        redis.call('ZADD', key, now, now)
        redis.call('EXPIRE', key, math.ceil(window))
        return {1, 0}
    else
        local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
        local retryAfter = 1
        if #oldest > 0 then
            retryAfter = math.max(1, math.ceil(tonumber(oldest[2]) + window - now))
        end
        return {0, retryAfter}
    end
    """

    def __init__(self, redis_url: str, fail_closed: bool = True):
        self.redis_url = redis_url
        self.fail_closed = fail_closed
        self._redis = None
        self._script = None

    def _get_client(self):
        if self._redis is None:
            import redis
            self._redis = redis.from_url(self.redis_url, decode_responses=True)
            self._script = self._redis.register_script(self.LUA_SLIDING_WINDOW)
        return self._redis

    def is_allowed(self, key: str, limit: int, window_seconds: int) -> Tuple[bool, int]:
        try:
            client = self._get_client()
            now = time.time()
            res = self._script(keys=[f"rl:{key}"], args=[now, window_seconds, limit])
            allowed = bool(res[0])
            retry_after = int(res[1])
            return allowed, retry_after
        except Exception as e:
            logger.warning("Redis rate limiter error: %s", e)
            if self.fail_closed:
                return False, 60
            return True, 0

    def reset(self) -> None:
        try:
            client = self._get_client()
            keys = client.keys("rl:*")
            if keys:
                client.delete(*keys)
        except Exception as e:
            logger.warning("Redis reset error: %s", e)


def create_rate_limiter() -> RateLimiterBackend:
    """Instantiate configured rate limiter backend."""
    if settings.RATE_LIMIT_BACKEND == "redis" and settings.REDIS_URL:
        try:
            return RedisRateLimiter(
                redis_url=settings.REDIS_URL,
                fail_closed=settings.RATE_LIMIT_FAIL_CLOSED
            )
        except Exception as e:
            logger.warning("Failed to initialize RedisRateLimiter, falling back to InMemory: %s", e)
            return InMemoryRateLimiter()
    return InMemoryRateLimiter()


# Global rate limiter instance
limiter: RateLimiterBackend = create_rate_limiter()


def normalize_ip(raw_ip: str) -> Optional[str]:
    """
    Normalizes an IPv4 or IPv6 address string into canonical form.
    Strips surrounding brackets, port numbers, and returns None if malformed.
    """
    if not raw_ip or not isinstance(raw_ip, str):
        return None
    cleaned = raw_ip.strip()
    if not cleaned:
        return None

    # Handle [IPv6]:port or [IPv6]
    if cleaned.startswith("[") and "]" in cleaned:
        bracket_content = cleaned[1:cleaned.index("]")]
        cleaned = bracket_content
    elif ":" in cleaned and "." in cleaned:
        # IPv4 with port e.g. 192.168.1.1:8080
        cleaned = cleaned.split(":")[0]

    try:
        ip_obj = ipaddress.ip_address(cleaned)
        return str(ip_obj)
    except ValueError:
        # Could be a named hostname like 'localhost' or 'testclient'
        lower = cleaned.lower()
        if lower in ("localhost", "testclient"):
            return lower
        return None


def resolve_client_ip(request: Request, trusted_proxies: Optional[Set[str]] = None) -> str:
    """
    Resolves client IP following trusted proxy boundary rules:
    1. If request.client is None or empty, returns '127.0.0.1'.
    2. Identifies immediate peer IP (request.client.host).
    3. Normalizes peer IP.
    4. If immediate peer is NOT in trusted_proxies, uses immediate peer IP directly,
       completely ignoring any client-supplied X-Forwarded-For headers.
    5. If immediate peer IS in trusted_proxies, traverses the X-Forwarded-For chain
       from right to left: the first untrusted, valid IP from the right is the genuine client IP.
    6. If all addresses in the chain are trusted or invalid, falls back to immediate peer.
    """
    if trusted_proxies is None:
        trusted_proxies = settings.trusted_proxies_set

    # 1. Immediate socket peer
    peer_raw = request.client.host if request.client and request.client.host else "127.0.0.1"
    peer_norm = normalize_ip(peer_raw) or peer_raw.lower()

    # 2. If immediate peer is untrusted, NEVER trust X-Forwarded-For
    if peer_norm not in trusted_proxies:
        return peer_norm

    # 3. Peer is trusted reverse proxy -> inspect X-Forwarded-For
    forwarded = request.headers.get("x-forwarded-for")
    if not forwarded:
        return peer_norm

    # Split chain: e.g. "client, proxy1, proxy2"
    hops = [h.strip() for h in forwarded.split(",") if h.strip()]
    if not hops:
        return peer_norm

    # Walk from right to left to find the first untrusted hop
    for hop in reversed(hops):
        norm_hop = normalize_ip(hop)
        if not norm_hop:
            # Malformed entry in forwarded chain -> skip or ignore
            continue
        if norm_hop not in trusted_proxies:
            return norm_hop

    return peer_norm


def check_rate_limit(
    request: Request,
    key_prefix: str,
    limit: int,
    window_seconds: int = 60,
    trusted_proxies: Optional[Set[str]] = None
) -> None:
    """
    Extracts validated client IP, checks sliding window rate limit, and raises HTTP 429 if exceeded.
    """
    client_ip = resolve_client_ip(request, trusted_proxies)
    key = f"{key_prefix}:{client_ip}"
    allowed, retry_after = limiter.is_allowed(key, limit, window_seconds)
    if not allowed:
        raise HTTPException(
            status_code=429,
            detail="Too many requests. Please try again later.",
            headers={"Retry-After": str(retry_after)}
        )
