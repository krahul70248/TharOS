"""Minimal, dependency-free Telegram Bot API client with retries."""
from __future__ import annotations

import json
import mimetypes
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path


class TelegramError(Exception):
    def __init__(self, description: str, code: int | None = None):
        super().__init__(description)
        self.code = code


def _multipart(fields: dict, files: dict) -> tuple[bytes, str]:
    boundary = uuid.uuid4().hex
    out: list[bytes] = []
    for key, val in fields.items():
        if val is None:
            continue
        if isinstance(val, (dict, list)):
            val = json.dumps(val)
        out.append(
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{val}\r\n'.encode("utf-8")
        )
    for key, path in files.items():
        p = Path(path)
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        head = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"; filename="{p.name}"\r\n'
            f"Content-Type: {ctype}\r\n\r\n"
        ).encode("utf-8")
        out.append(head + p.read_bytes() + b"\r\n")
    out.append(f"--{boundary}--\r\n".encode())
    return b"".join(out), f"multipart/form-data; boundary={boundary}"


class Bot:
    def __init__(self, token: str):
        self.base = f"https://api.telegram.org/bot{token}/"
        self.file_base = f"https://api.telegram.org/file/bot{token}/"

    def call(self, method: str, params: dict | None = None, files: dict | None = None,
             timeout: float = 60, retries: int = 3):
        params = params or {}
        last_err: Exception | None = None
        for attempt in range(retries + 1):
            try:
                if files:
                    body, ctype = _multipart(params, files)
                else:
                    body, ctype = json.dumps(params).encode("utf-8"), "application/json"
                req = urllib.request.Request(self.base + method, data=body, headers={"Content-Type": ctype})
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    data = json.load(resp)
            except urllib.error.HTTPError as e:
                try:
                    data = json.load(e)
                except Exception:
                    data = {"ok": False, "description": f"HTTP {e.code}", "error_code": e.code}
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as e:
                last_err = e
                if attempt < retries:
                    time.sleep(min(2 ** attempt, 10))
                    continue
                raise TelegramError(f"network error: {e}") from e
            if data.get("ok"):
                return data.get("result")
            code = data.get("error_code")
            if code == 429 and attempt < retries:
                time.sleep((data.get("parameters") or {}).get("retry_after", 3) + 0.5)
                continue
            if code and code >= 500 and attempt < retries:
                time.sleep(2)
                continue
            raise TelegramError(data.get("description", "unknown error"), code)
        raise TelegramError(f"failed after retries: {last_err}")

    def download(self, file_path: str, timeout: float = 120) -> bytes:
        with urllib.request.urlopen(self.file_base + file_path, timeout=timeout) as resp:
            return resp.read()
