"""Small JSON cache: Redis when REDIS_URL is set, otherwise in-process."""

import json
import logging
import time
from functools import lru_cache
from typing import Any

import redis

from app.core.config import get_settings

log = logging.getLogger(__name__)


class Cache:
    def __init__(self, redis_url: str | None):
        self._redis = redis.Redis.from_url(redis_url, socket_timeout=1) if redis_url else None
        self._local: dict[str, tuple[float, str]] = {}

    @property
    def backend(self) -> str:
        return "redis" if self._redis else "memory"

    def get(self, key: str) -> Any | None:
        if self._redis:
            try:
                raw = self._redis.get(key)
                return json.loads(raw) if raw else None
            except redis.RedisError:
                log.warning("redis get failed", exc_info=True)
                return None
        hit = self._local.get(key)
        if hit and hit[0] > time.monotonic():
            return json.loads(hit[1])
        return None

    def set(self, key: str, value: Any, ttl: int) -> None:
        raw = json.dumps(value, default=str)
        if self._redis:
            try:
                self._redis.set(key, raw, ex=ttl)
            except redis.RedisError:
                log.warning("redis set failed", exc_info=True)
            return
        self._local[key] = (time.monotonic() + ttl, raw)

    def delete(self, key: str) -> None:
        if self._redis:
            try:
                self._redis.delete(key)
            except redis.RedisError:
                log.warning("redis delete failed", exc_info=True)
            return
        self._local.pop(key, None)

    def ping(self) -> bool:
        if not self._redis:
            return True
        try:
            return bool(self._redis.ping())
        except redis.RedisError:
            return False


@lru_cache
def get_cache() -> Cache:
    return Cache(get_settings().redis_url)
