"""Small atomic JSON persistence for ephemeral MCP runtime state across reconnects.

Persists pending end-turn markers, order/play/levy receipts, and async start
tickets under ``<DATA>/runtime/`` so reconnecting or restarting the MCP server
does not lose in-flight receipts. Failures degrade silently without blocking play.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import time
from typing import Any


def _runtime_dir() -> Path:
    from . import paths
    return paths.HOME / 'data' / 'runtime'


def _save_atomic(path: Path, payload: Any) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.tmp')
        tmp.write_text(json.dumps(payload, ensure_ascii=False, allow_nan=False), encoding='utf-8')
        os.replace(tmp, path)
    except Exception:
        pass


def _load_json(path: Path) -> Any:
    try:
        if path.is_file():
            return json.loads(path.read_text(encoding='utf-8'))
    except Exception:
        pass
    return None


def save_pending_turn(state: dict[str, Any] | None) -> None:
    path = _runtime_dir() / 'pending_turn.json'
    if not state or not state.get('pending'):
        try:
            path.unlink(missing_ok=True)
        except Exception:
            pass
        return
    _save_atomic(path, {**state, 'saved_at': time.time()})


def load_pending_turn(max_age_seconds: float = 3600.0) -> dict[str, Any] | None:
    data = _load_json(_runtime_dir() / 'pending_turn.json')
    if not isinstance(data, dict) or not data.get('pending'):
        return None
    if time.time() - float(data.get('saved_at') or 0) > max_age_seconds:
        return None
    return data


def save_receipt(bucket: str, ticket: str, record: dict[str, Any], max_items: int = 256) -> None:
    """Persist a single ticket receipt into a bounded per-bucket JSON file."""
    path = _runtime_dir() / f'{bucket}_receipts.json'
    store = _load_json(path)
    if not isinstance(store, dict):
        store = {}
    store[ticket] = {'saved_at': time.time(), 'record': record}
    if len(store) > max_items:
        keys = sorted(store.keys(), key=lambda k: float((store[k] or {}).get('saved_at') or 0))[-max_items:]
        store = {k: store[k] for k in keys}
    _save_atomic(path, store)


def load_receipt(bucket: str, ticket: str, max_age_seconds: float = 7200.0) -> dict[str, Any] | None:
    store = _load_json(_runtime_dir() / f'{bucket}_receipts.json')
    if not isinstance(store, dict) or ticket not in store:
        return None
    entry = store.get(ticket)
    if not isinstance(entry, dict):
        return None
    if time.time() - float(entry.get('saved_at') or 0) > max_age_seconds:
        return None
    rec = entry.get('record')
    return rec if isinstance(rec, dict) else None
