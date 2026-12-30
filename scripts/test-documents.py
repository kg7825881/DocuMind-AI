#!/usr/bin/env python3
"""Walk a document through a running, disposable stack, killing the worker on the way.

It leaves a test organization behind, so CI runs it, and you should not run it against
data you want to keep. Needs only Python and Docker.
"""

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

ROOT = Path(__file__).parents[1]
PASSWORD = "marble otter climbing lanterns"
# How much text the interrupted version has. Lower it when using a real, slower model.
PARAGRAPHS = int(os.environ.get("PARAGRAPHS", "8000"))


def web_port() -> str:
    found = re.search(r"^WEB_PORT=(\d+)", (ROOT / ".env").read_text(), re.MULTILINE)
    return os.environ.get("WEB_PORT") or (found[1] if found else "8080")


WEB = f"http://localhost:{web_port()}"


def run(*command: str) -> str:
    return subprocess.run(
        command, cwd=ROOT, check=True, text=True, stdout=subprocess.PIPE
    ).stdout.strip()


def sql(query: str) -> str:
    psql = ("psql", "-U", "postgres", "-d", "documind", "-Atc", query)
    return run("docker", "compose", "exec", "-T", "postgres", *psql)


class Api:
    token = ""

    def call(self, method: str, path: str, expected: int, body: Any = None) -> Any:
        data, content_type = None, "application/json"
        if isinstance(body, tuple):
            data, content_type = body
        elif body is not None:
            data = json.dumps(body).encode()
        headers = {
            "Authorization": f"Bearer {self.token}",
            "Content-Type": content_type,
            "Origin": WEB,
        }
        request = urllib.request.Request(f"{WEB}/api/v1{path}", data, headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                status, answer = response.status, response.read()
        except urllib.error.HTTPError as error:
            status, answer = error.code, error.read()
        if status != expected:
            raise SystemExit(f"FAIL  {method} {path}: {status}, expected {expected}: {answer!r}")
        is_json = answer[:1] in (b"{", b"[")
        return json.loads(answer) if is_json else answer


def form(name: str, content: bytes, **fields: str) -> tuple[bytes, str]:
    mark = uuid4().hex
    parts = [
        f'--{mark}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n{value}\r\n'.encode()
        for key, value in fields.items()
    ]
    head = f'--{mark}\r\nContent-Disposition: form-data; name="file"; filename="{name}"\r\n\r\n'
    body = b"".join([*parts, head.encode(), content, f"\r\n--{mark}--\r\n".encode()])
    return body, f"multipart/form-data; boundary={mark}"


def wait(what: str, seconds: float, done: Callable[[], bool]) -> None:
    started = time.monotonic()
    while not done():
        if time.monotonic() - started > seconds:
            raise SystemExit(f"FAIL  {what}: not after {seconds:.0f} seconds")
        time.sleep(0.1)
    print(f"ok    {what} ({time.monotonic() - started:.1f} s)", flush=True)


def check_parser_is_isolated() -> None:
    """Try, from inside the parser, what a hostile file could try."""
    attempt = """
import os, socket
def reaches(host, port):
    try:
        socket.create_connection((host, port), 3).close()
        return True
    except OSError:
        return False
places = [("postgres", 5432), ("storage", 8333), ("redis", 6379), ("api", 8000),
          ("host.docker.internal", 11434), ("172.17.0.1", 22), ("1.1.1.1", 443)]
assert reaches("127.0.0.1", 8080), "the test itself does not work"
assert not [place for place in places if reaches(*place)], "it reached another service"
assert not [name for name in os.environ if "PASSWORD" in name or "SECRET" in name or "URL" in name]
assert os.getuid() == 10002
"""
    run("docker", "compose", "exec", "-T", "parser", "python", "-c", attempt)
    print("ok    the parser reaches no other service and holds no passwords")


def main() -> None:
    check_parser_is_isolated()
    api = Api()
    name = f"docs{int(time.time())}"
    email = f"{name}@example.com"
    invite = run("make", "-s", "organization", f"NAME={name}", f"ADMIN={email}")
    person = {"token": invite.rpartition("#")[2], "password": PASSWORD, "display_name": "Test"}
    api.call("POST", "/auth/invites/accept", 204, person)
    login = api.call("POST", "/auth/login", 200, {"email": email, "password": PASSWORD})
    api.token = login["access_token"]
    collection = api.call("POST", "/collections", 201, {"name": "Test"})["id"]

    first = b"# Handbook\n\n## Refunds\n\nRefunds take 30 days.\n"
    path = (
        "/documents/"
        + api.call("POST", "/documents", 202, form("handbook.md", first, collection_id=collection))[
            "id"
        ]
    )

    def active(number: int) -> bool:
        latest = api.call("GET", path, 200)
        if latest["latest_version"]["status"] == "failed":
            raise SystemExit(f"FAIL  processing: {latest['latest_version']}")
        return bool(latest["active_version"] == number)

    wait("an upload is processed", 90, lambda: active(1))
    assert api.call("GET", f"{path}/content", 200) == first

    report = (ROOT / "backend/tests/files/report.pdf").read_bytes()
    uploaded = api.call("POST", "/documents", 202, form("r.pdf", report, collection_id=collection))
    pdf = f"/documents/{uploaded['id']}"

    def is_read() -> bool:
        latest = api.call("GET", pdf, 200)["latest_version"]
        if latest["status"] == "failed":
            raise SystemExit(f"FAIL  processing: {latest}")
        return bool(latest["status"] == "active")

    wait("a PDF is processed", 180, is_read)
    assert api.call("GET", pdf, 200)["latest_version"]["page_count"] == 2
    passages = api.call("GET", f"{pdf}/versions/1/preview", 200)["items"]
    regions = next(p for p in passages if p["heading_path"] == ["Regions"])
    assert (regions["page_start"], regions["page_end"]) == (2, 2)
    assert "| North | 1200 | 14 |" in regions["content"]
    assert not any("Acme internal" in p["content"] for p in passages), "page footers are noise"
    print("ok    its table and page numbers are right")

    text = "\n\n".join(
        f"Rule {n}: item {n} may be returned in {n} days." for n in range(PARAGRAPHS)
    )
    api.call("POST", f"{path}/versions", 202, form("new.txt", text.encode()))
    ours = f"v.document_id = '{path.rpartition('/')[2]}' AND v.version_no = 2"
    count = (
        f"SELECT count(*) FROM chunks c JOIN document_versions v ON v.id = version_id WHERE {ours}"
    )
    wait("the update is partly processed", 90, lambda: int(sql(count)) > 0)
    run("docker", "compose", "kill", "worker")
    assert api.call("GET", path, 200)["latest_version"]["status"] == "processing"
    assert api.call("GET", f"{path}/content", 200) == first
    print(f"ok    worker killed after {sql(count)} chunks; the old version still serves")

    # Do not wait the full five minutes for the dead worker's lease to run out.
    sql(
        "UPDATE jobs SET lease_expires_at = now() WHERE status = 'running' AND target_id ="
        f" (SELECT v.id FROM document_versions v WHERE {ours})"
    )
    run("docker", "compose", "start", "worker")
    wait("the scheduler has the update finished", 300, lambda: active(2))
    assert api.call("GET", f"{path}/content", 200) == text.encode()
    expected = api.call("GET", path, 200)["latest_version"]["chunk_count"]
    vectors = count.replace("chunks c", "chunk_embeddings e")
    assert int(sql(count)) == int(sql(vectors)) == expected
    print(f"ok    exactly {expected} chunks, each with a vector")

    api.call("DELETE", path, 204)
    api.call("GET", path, 404)
    api.call("GET", f"{path}/content", 404)
    print("ok    a deleted document is gone at once")
    wait("its chunks are purged", 90, lambda: int(sql(count)) == 0)


if __name__ == "__main__":
    main()
