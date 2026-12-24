"""
Storage backend factory selected by STORAGE_BACKEND ('files' default, or 'postgres').
"""

from __future__ import annotations

import os
import threading
from typing import Optional

from storage.files_backend import build_files_repos
from storage.ports import RepoBundle

_LOCK = threading.Lock()
_CACHED_BACKEND: Optional[str] = None
_CACHED_BUNDLE: Optional[RepoBundle] = None
_CACHED_POOL_MGR = None


def get_repos() -> RepoBundle:
    global _CACHED_BACKEND, _CACHED_BUNDLE, _CACHED_POOL_MGR
    backend = (os.environ.get("STORAGE_BACKEND") or "files").strip().lower()
    with _LOCK:
        if _CACHED_BUNDLE is not None and _CACHED_BACKEND == backend:
            return _CACHED_BUNDLE
        if backend == "postgres":
            dsn = os.environ.get("DATABASE_URL") or os.environ.get("DATABASE_URL_TEST") or ""
            if not dsn:
                raise RuntimeError("STORAGE_BACKEND=postgres requires DATABASE_URL.")
            from storage.postgres_backend import build_postgres_repos

            bundle, pm = build_postgres_repos(dsn)
            _CACHED_POOL_MGR = pm
            _CACHED_BUNDLE = bundle
            _CACHED_BACKEND = backend
            return bundle
        bundle = build_files_repos()
        _CACHED_BUNDLE = bundle
        _CACHED_BACKEND = "files"
        return bundle


def reset_repos_cache() -> None:
    global _CACHED_BACKEND, _CACHED_BUNDLE, _CACHED_POOL_MGR
    with _LOCK:
        if _CACHED_POOL_MGR is not None:
            try:
                _CACHED_POOL_MGR.close()
            except Exception:
                pass
        _CACHED_POOL_MGR = None
        _CACHED_BUNDLE = None
        _CACHED_BACKEND = None
