"""The parser service. Untrusted files are opened here and nowhere else.

It runs in a container with no way out to any network, no passwords, and limited
memory. It is told only the type of a file, and answers with the text found.
"""

import json
import os
import socket
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

# Where the image keeps the models for PDF pages.
MODELS_VARIABLE = "DOCUMIND_PARSER_MODELS"
PORT = 8080
# Leaves time for embedding within the 30 minutes a job may take.
TIME_LIMIT_SECONDS = 20 * 60

_TOO_COMPLEX = {
    "error": {"code": "too_complex", "detail": "The file is too complex to process safely"}
}


class ParserServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, host: str, port: int, *, time_limit: float = TIME_LIMIT_SECONDS) -> None:
        super().__init__((host, port), _Handler)
        self.time_limit = time_limit
        # One file at a time, so that memory use stays predictable.
        self.busy = threading.Lock()


class _Handler(BaseHTTPRequestHandler):
    server: ParserServer

    def do_GET(self) -> None:
        self._answer(b"{}")

    def do_POST(self) -> None:
        media_type = parse_qs(urlsplit(self.path).query)["type"][0]
        data = self.rfile.read(int(self.headers["Content-Length"]))
        with self.server.busy:
            answer = self._read(data, media_type)
        if answer is not None:
            self._answer(answer)

    def _read(self, data: bytes, media_type: str) -> bytes | None:
        """The answer, or None if the worker stopped waiting for it."""
        process = subprocess.Popen(  # noqa: S603
            [sys.executable, "-m", "documind.parser.read_file", media_type],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            # Without quoting the document, which libraries may do in their messages.
            stderr=subprocess.DEVNULL,
            env={
                "HOME": "/tmp",  # noqa: S108
                "HF_HUB_OFFLINE": "1",
                MODELS_VARIABLE: os.environ.get(MODELS_VARIABLE, ""),
            },
        )
        deadline = time.monotonic() + self.server.time_limit
        pending: bytes | None = data
        try:
            while True:
                try:
                    output, _ = process.communicate(pending, timeout=min(1, self.server.time_limit))
                except subprocess.TimeoutExpired:
                    pending = None  # already being sent
                    if self._is_abandoned():
                        return None
                    if time.monotonic() > deadline:
                        return json.dumps(_TOO_COMPLEX).encode()
                else:
                    if process.returncode != 0:
                        return json.dumps(_TOO_COMPLEX).encode()
                    return output
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()

    def _is_abandoned(self) -> bool:
        try:
            return not self.connection.recv(1, socket.MSG_PEEK | socket.MSG_DONTWAIT)
        except BlockingIOError:
            return False
        except OSError:
            return True

    def _answer(self, body: bytes) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        pass


def main() -> None:
    ParserServer("0.0.0.0", PORT).serve_forever()  # noqa: S104


if __name__ == "__main__":
    main()
