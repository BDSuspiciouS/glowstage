"""Tiny HTTP/JSON helper (stdlib only) used by the network light drivers."""

from __future__ import annotations

import json
import urllib.error
import urllib.request


class HttpError(Exception):
    def __init__(self, status: int, message: str = ""):
        super().__init__(f"HTTP {status} {message}".strip())
        self.status = status


def http_json(method: str, url: str, payload=None, timeout: float = 3.0):
    data = json.dumps(payload).encode() if payload is not None else None
    headers = {"Content-Type": "application/json"} if data is not None else {}
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read()
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, e.reason) from None
    if not body:
        return None
    try:
        return json.loads(body)
    except ValueError:
        return None


class QuickHTTPServer(__import__("http.server").server.ThreadingHTTPServer):
    """ThreadingHTTPServer without looking up this PC's name when it starts. HTTPServer.server_bind
    asks the network for it (socket.getfqdn), and on a PC whose network is slow to answer that took
    five seconds, while the window waited for the phone remote to switch on. The name is only used
    in a header nobody here reads."""

    def server_bind(self):
        import socketserver
        socketserver.TCPServer.server_bind(self)
        host, port = self.server_address[:2]
        self.server_name, self.server_port = str(host), port
