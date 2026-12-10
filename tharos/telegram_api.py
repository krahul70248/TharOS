"""Minimal, dependency-free Telegram Bot API client with retries."""
from __future__ import annotations

import http.client
import json
import mimetypes
import ssl
import threading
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
    """Each thread keeps one HTTPS connection to Telegram open and reuses it: a new connection
    costs a TLS handshake (~0.5 s from here), a reused one only the request itself."""
    HOST = "api.telegram.org"
    _ssl = ssl.create_default_context()

    def __init__(self, token: str):
        self.base = f"https://api.telegram.org/bot{token}/"
        self.file_base = f"https://api.telegram.org/file/bot{token}/"
        self._path = f"/bot{token}/"
        self._local = threading.local()

    def _conn(self, timeout: float) -> http.client.HTTPSConnection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = http.client.HTTPSConnection(self.HOST, timeout=timeout, context=self._ssl)
            self._local.conn = conn
        conn.timeout = timeout
        if conn.sock is not None:
            conn.sock.settimeout(timeout)
        return conn

    def _drop(self) -> None:
        conn = getattr(self._local, "conn", None)
        self._local.conn = None
        if conn is not None:
            try:
                conn.close()
            except OSError:
                pass

    def _post(self, method: str, body: bytes, ctype: str, timeout: float) -> dict:
        """One request on this thread's connection. A connection the server already closed fails at
        once on reuse, so that case is retried on a fresh one before counting as an error."""
        for fresh in (False, True):
            reused = getattr(self._local, "conn", None) is not None and not fresh
            try:
                conn = self._conn(timeout)
                conn.request("POST", self._path + method, body=body,
                             headers={"Content-Type": ctype, "Content-Length": str(len(body)),
                                      "Connection": "keep-alive"})
                resp = conn.getresponse()
                raw = resp.read()
                if resp.getheader("Connection", "").lower() == "close":
                    self._drop()
            except TimeoutError:
                self._drop()                       # the request may have arrived: never resend here
                raise
            except (http.client.HTTPException, OSError):
                self._drop()
                if reused:                         # stale keep-alive connection: the server hung up
                    continue
                raise
            try:
                return json.loads(raw.decode("utf-8"))
            except ValueError:
                return {"ok": False, "description": f"HTTP {resp.status}", "error_code": resp.status}
        raise OSError("no connection")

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
                data = self._post(method, body, ctype, timeout)
            except (http.client.HTTPException, TimeoutError, ConnectionError, OSError) as e:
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
