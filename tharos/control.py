"""Local control of the running TharOS: status, stop, restart (used by the tray and the settings window).

The supervisor and the bot already hold a localhost socket each as their single-instance lock
(LOCK_PORT_SUPERVISOR, LOCK_PORT_BOT). serve() makes that socket listen: a client connects, sends one
word ("status", "stop", "restart") and gets one JSON line back. Only 127.0.0.1 is reachable.
"""
from __future__ import annotations

import json
import logging
import socket
import threading

LOCK_PORT_SUPERVISOR, LOCK_PORT_BOT = 47630, 47631
log = logging.getLogger("tharos.control")


def serve(sock: socket.socket, handler) -> None:
    """Answer requests on `sock` (already bound) in a daemon thread. handler(cmd) -> dict."""
    sock.listen(4)

    def loop():
        while True:
            try:
                conn, _ = sock.accept()
            except OSError:
                return
            with conn:
                try:
                    conn.settimeout(2)
                    cmd = conn.recv(64).decode("ascii", "replace").strip().lower()
                    reply = handler(cmd) or {}
                except Exception as e:  # a bad request never takes the process down
                    log.warning("control request failed: %s", e)
                    reply = {"error": str(e)}
                try:
                    conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))
                except OSError:
                    pass

    threading.Thread(target=loop, name="control", daemon=True).start()


def request(port: int, cmd: str, timeout: float = 1.5) -> dict | None:
    """Send one command; the JSON reply, or None if nothing answers."""
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout) as s:
            s.sendall(cmd.encode("ascii"))
            data = b""
            while not data.endswith(b"\n"):
                chunk = s.recv(4096)
                if not chunk:
                    break
                data += chunk
        return json.loads(data or b"{}")
    except (OSError, ValueError):
        return None


def port_taken(port: int) -> bool:
    """True if some process holds the port (a TharOS built before the control channel included)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        s.bind(("127.0.0.1", port))
        return False
    except OSError:
        return True
    finally:
        s.close()
