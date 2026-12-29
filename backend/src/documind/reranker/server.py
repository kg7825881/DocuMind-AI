"""Runs a reranking model next to the application, for ``POST /rerank``.

On a Mac it must run outside Docker, which cannot use the graphics processor.
"""

import argparse
import json
import os
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

MODEL = "BAAI/bge-reranker-v2-m3"
# A fixed revision, so that scores and the threshold chosen for them stay valid.
REVISION = "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e"

_MAX_BODY_BYTES = 2 * 1024 * 1024
_MAX_DOCUMENTS = 100
# Longer text is cut. Passages have at most about 512 tokens, plus the question.
_MAX_TOKENS = 768
_BATCH = 8


class Scorer:
    def __init__(self) -> None:
        self._device = "mps" if torch.backends.mps.is_available() else "cpu"
        half = torch.float16 if self._device == "mps" else torch.float32
        self._tokenizer = AutoTokenizer.from_pretrained(MODEL, revision=REVISION)
        self._model = AutoModelForSequenceClassification.from_pretrained(
            MODEL, revision=REVISION, dtype=half
        )
        self._model.to(self._device).eval()
        self._lock = threading.Lock()
        self.score("warm up", ["so that the first question is not slow"])

    def score(self, query: str, documents: list[str]) -> list[float]:
        """Similar lengths are scored together, so little time is lost on padding."""
        order = sorted(range(len(documents)), key=lambda i: len(documents[i]))
        scores = [0.0] * len(documents)
        with self._lock, torch.inference_mode():
            for start in range(0, len(order), _BATCH):
                batch = order[start : start + _BATCH]
                inputs = self._tokenizer(
                    [(query, documents[i]) for i in batch],
                    padding=True,
                    truncation="only_second",
                    max_length=_MAX_TOKENS,
                    return_tensors="pt",
                ).to(self._device)
                values = self._model(**inputs).logits.view(-1).float().sigmoid().tolist()
                for index, value in zip(batch, values, strict=True):
                    scores[index] = value
            if self._device == "mps":
                # Otherwise it keeps more than a gigabyte, which the language model needs.
                torch.mps.empty_cache()
        return scores


class Handler(BaseHTTPRequestHandler):
    scorer: Scorer

    def do_GET(self) -> None:
        self._answer(200, {"model": MODEL})

    def do_POST(self) -> None:
        size = int(self.headers.get("Content-Length") or 0)
        if self.path != "/rerank" or not 0 < size <= _MAX_BODY_BYTES:
            return self._answer(400, {"error": "bad request"})
        try:
            body = json.loads(self.rfile.read(size))
            query, documents = str(body["query"]), [str(text) for text in body["documents"]]
        except (ValueError, KeyError, TypeError):
            return self._answer(400, {"error": "bad request"})
        if not 0 < len(documents) <= _MAX_DOCUMENTS:
            return self._answer(400, {"error": "bad request"})
        scores = self.scorer.score(query, documents)
        results = [{"index": i, "relevance_score": s} for i, s in enumerate(scores)]
        self._answer(200, {"model": MODEL, "results": results})

    def _answer(self, status: int, body: dict[str, Any]) -> None:
        data = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:
        """Nothing is logged: requests contain questions and documents."""


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8082)
    arguments = parser.parse_args()
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    print(f"Loading {MODEL} (2.3 GB, downloaded the first time)", flush=True)
    Handler.scorer = Scorer()
    print(f"Ready on http://{arguments.host}:{arguments.port}", flush=True)
    ThreadingHTTPServer((arguments.host, arguments.port), Handler).serve_forever()
