"""A small cross-process lock and atomic JSON files, for state that several processes change.

The bot, the TharOS MCP server (one per job) and the CLI tools may all write memory and schedules,
so every read-modify-write holds a lock file (msvcrt byte lock, released by Windows if the process
dies) and files are replaced atomically, never written in place.
"""
from __future__ import annotations

import contextlib
import json
import os
import time
from pathlib import Path

try:
    import msvcrt
except ImportError:  # pragma: no cover - TharOS runs on Windows
    msvcrt = None


@contextlib.contextmanager
def locked(lock_path: Path, timeout: float = 10.0):
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = open(lock_path, "a+b")
    got = False
    try:
        if msvcrt is not None:
            deadline = time.time() + timeout
            while True:
                try:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                    got = True
                    break
                except OSError:
                    if time.time() > deadline:
                        raise TimeoutError(f"{lock_path.name} is locked by another process")
                    time.sleep(0.05)
        yield
    finally:
        if got:
            try:
                fh.seek(0)
                msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            except OSError:
                pass
        fh.close()


def read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    tmp.write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    for _ in range(20):
        try:
            tmp.replace(path)
            return
        except PermissionError:   # a reader has it open on Windows
            time.sleep(0.05)
    tmp.replace(path)
