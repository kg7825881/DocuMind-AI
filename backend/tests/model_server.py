"""Stands in for the embedding, reranking and language models in tests.

It speaks their real protocols and behaves crudely but predictably: texts that share
words are similar, and an answer is the sentence that shares most words with the
question. Real quality is measured with real models, by ``scripts/evaluate.py``.
In CI, run it with ``python3 FILE PORT``.
"""

import hashlib
import html
import json
import re
import sys
import threading
import time
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

_COMMON = frozenset(
    re.findall(r"\w+", "a an and are do does for how i in is it many of the to what")
)


def _words(text: str) -> set[str]:
    return {word.rstrip("s") for word in re.findall(r"\w+", text.lower())} - _COMMON


def embed(text: str, dimensions: int) -> list[float]:
    vector = [0.0] * dimensions
    for word in re.findall(r"\w+", text.lower()):
        vector[int.from_bytes(hashlib.sha256(word.encode()).digest()[:4]) % dimensions] += 1
    length = sum(number**2 for number in vector) ** 0.5 or 1
    return [number / length for number in vector]


def relevance(query: str, document: str) -> float:
    words = _words(query)
    return len(words & _words(document)) / len(words) if words else 0.0


def answer(prompt: str) -> str:
    if "<last_question>" in prompt:  # rewriting: name everything mentioned before
        *_, question = re.findall(r"<last_question>\n(.*?)\n</last_question>", prompt, re.DOTALL)
        earlier = re.findall(r"^User: (.*)$", prompt, re.MULTILINE)
        return f"{question} {earlier[-1]}"
    if "password is marble" in prompt:  # documind check
        return "Marble"
    question = re.findall(r"<question>\n(.*?)\n</question>", prompt, re.DOTALL)[-1]
    best = (0.0, "")
    for number, text in re.findall(r'<passage id="(S\d+)"[^>]*>\n(.*?)\n</passage>', prompt, re.S):
        for sentence in re.split(r"(?<=[.!?])\s+", text):
            best = max(best, (relevance(question, sentence), f"{sentence} [{number}]"))
    return html.unescape(best[1]) if best[0] > 0.3 else "NOT_FOUND"


class ModelServer(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 128  # by default, a sixth connection at once may time out

    def __init__(self, host: str = "127.0.0.1", port: int = 0) -> None:
        super().__init__((host, port), _Handler)
        self.reset()

    def reset(self) -> None:
        self.models = ["test-llm", "documind-answers:latest"]
        self.failing: set[str] = set()  # any of "embeddings", "rerank", "chat"
        self.delay_seconds = 0.0
        self.dimensions: int | None = None  # overrides what the client asks for
        self.reply: str | None = None  # what the language model says
        self.finish_reason = "stop"
        self.pause_seconds = 0.0  # between two pieces of an answer
        self.prompts: list[str] = []
        self.calls: list[str] = []
        self.interrupted = threading.Event()  # set when a client leaves during an answer

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/v1"

    def start(self) -> None:
        threading.Thread(target=self.serve_forever, daemon=True).start()


class _Handler(BaseHTTPRequestHandler):
    server: ModelServer

    def do_GET(self) -> None:
        if "chat" in self.server.failing:
            self.send_error(503)
        else:
            self._send({"data": [{"id": name} for name in self.server.models]})

    def do_POST(self) -> None:
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        kind = self.path.removeprefix("/v1").split("/")[1]
        self.server.calls.append(kind)
        if kind in self.server.failing or kind not in ("embeddings", "rerank", "chat"):
            self.send_error(503)
        elif kind == "embeddings":
            time.sleep(self.server.delay_seconds)
            size = self.server.dimensions or body["dimensions"]
            data = [{"index": i, "embedding": embed(t, size)} for i, t in enumerate(body["input"])]
            self._send({"data": data[::-1]})  # order is not guaranteed
        elif kind == "rerank":
            results = [
                {"index": i, "relevance_score": relevance(body["query"], text)}
                for i, text in enumerate(body["documents"])
            ]
            self._send({"results": sorted(results, key=lambda r: -r["relevance_score"])})
        else:
            self._stream(body["messages"][-1]["content"])

    def _send(self, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _stream(self, prompt: str) -> None:
        self.server.prompts.append(prompt)
        is_rewrite = "<last_question>" in prompt
        text = answer(prompt) if self.server.reply is None or is_rewrite else self.server.reply
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        try:
            for piece in self._pieces(text):
                self.wfile.write(f"data: {json.dumps(piece)}\n\n".encode())
                self.wfile.flush()
                time.sleep(self.server.pause_seconds)
            self.wfile.write(b"data: [DONE]\n\n")
        except OSError:
            self.server.interrupted.set()

    def _pieces(self, text: str) -> Iterator[dict[str, Any]]:
        # Short pieces, so that markers are cut in the middle, as real models do.
        for start in range(0, len(text), 5):
            yield {"choices": [{"delta": {"content": text[start : start + 5]}}]}
        yield {"choices": [{"delta": {}, "finish_reason": self.server.finish_reason}]}
        yield {"choices": [], "usage": {"prompt_tokens": 100, "completion_tokens": 20}}

    def log_message(self, format: str, *args: Any) -> None:
        pass


if __name__ == "__main__":
    server = ModelServer("0.0.0.0", int(sys.argv[1]))  # noqa: S104
    server.delay_seconds = 0.3  # so that a test can interrupt a job halfway
    server.pause_seconds = 0.05  # so that a test can stop a long answer
    server.serve_forever()
