"""Bounded, repeatable downloads with shared bytes for concurrent responses."""
from contextlib import contextmanager
from dataclasses import dataclass
from threading import Lock
from time import monotonic


@dataclass
class _Download:
    filename: str
    content_type: str
    data: bytes
    expires_at: float
    readers: int = 0


class DownloadCache:
    def __init__(self, *, max_bytes=128 * 1024 * 1024, max_entries=16, ttl_seconds=300, clock=monotonic):
        self._max_bytes, self._max_entries, self._ttl = max_bytes, max_entries, ttl_seconds
        self._clock = clock
        self._entries: dict[str, _Download] = {}
        self._bytes = 0
        self._closed = False
        self._lock = Lock()

    def _remove(self, token):
        self._bytes -= len(self._entries.pop(token).data)

    def _prune(self, now):
        for token, entry in list(self._entries.items()):
            if not entry.readers and (self._closed or now >= entry.expires_at):
                self._remove(token)

    def prune(self):
        with self._lock:
            self._prune(self._clock())

    def close(self):
        with self._lock:
            self._closed = True
            self._prune(self._clock())

    def register(self, token, filename, content_type, data):
        size = len(data)
        if size > self._max_bytes:
            raise ValueError("导出文件超过 Web 下载缓存上限。")
        with self._lock:
            if self._closed:
                raise ValueError("Web 下载已关闭。")
            now = self._clock()
            self._prune(now)
            if token in self._entries:
                raise ValueError("下载链接标识已在使用。请重新导出。")
            count, used = len(self._entries), self._bytes
            victims = []
            for identity, entry in self._entries.items():
                if count < self._max_entries and used + size <= self._max_bytes:
                    break
                if not entry.readers:
                    count -= 1
                    used -= len(entry.data)
                    victims.append(identity)
            if count >= self._max_entries or used + size > self._max_bytes:
                raise ValueError("Web 下载缓存正在传输其他文件。请稍后重新导出。")
            for identity in victims:
                self._remove(identity)
            self._entries[token] = _Download(filename, content_type, data, now + self._ttl)
            self._bytes += size

    @contextmanager
    def lease(self, token):
        with self._lock:
            now = self._clock()
            self._prune(now)
            entry = self._entries.get(token)
            if self._closed or entry is None or now >= entry.expires_at:
                entry = None
            else:
                entry.readers += 1
        try:
            yield None if entry is None else (entry.filename, entry.content_type, entry.data)
        finally:
            if entry is not None:
                with self._lock:
                    entry.readers -= 1
                    if not entry.readers and (self._closed or self._clock() >= entry.expires_at):
                        self._remove(token)
