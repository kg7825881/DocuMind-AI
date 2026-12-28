"""An OpenAI-compatible embedding service for tests.

Texts that share words get similar vectors, so it behaves like a crude model. Real
quality is measured with a real model. In CI, run it with ``python3 FILE PORT``.
"""

import hashlib
import json
import re
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


def embed(text: str, dimensions: int) -> list[float]:
    vector = [0.0] * dimensions
    for word in re.findall(r"\w+", text.lower()):
        vector[int.from_bytes(hashlib.sha256(word.encode()).digest()[:4]) % dimensions] += 1
    length = sum(number**2 for number in vector) ** 0.5 or 1
    return [number / length for number in vector]


class EmbeddingServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        super().__init__((host, port), _Handler)
        self.failing = False
        self.delay_seconds = 0.0
        self.dimensions: int | None = None  # overrides what the client asks for

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/v1"

    def start(self) -> None:
        threading.Thread(target=self.serve_forever, daemon=True).start()


class _Handler(BaseHTTPRequestHandler):
    server: EmbeddingServer

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.server.failing or self.path != "/v1/embeddings":
            self.send_error(503)
            return
        time.sleep(self.server.delay_seconds)
        size = self.server.dimensions or body["dimensions"]
        data = [{"index": i, "embedding": embed(t, size)} for i, t in enumerate(body["input"])]
        answer = json.dumps({"data": data[::-1]}).encode()  # order is not guaranteed
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(answer)))
        self.end_headers()
        self.wfile.write(answer)

    def log_message(self, format: str, *args: Any) -> None:
        pass


if __name__ == "__main__":
    server = EmbeddingServer("0.0.0.0", int(sys.argv[1]))  # noqa: S104
    server.delay_seconds = 0.3  # so that a test can interrupt a job halfway
    server.serve_forever()
