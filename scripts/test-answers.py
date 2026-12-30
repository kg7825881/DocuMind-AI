#!/usr/bin/env python3
"""Ask questions through a running, disposable stack, including its proxy.

It leaves a test organization behind, so CI runs it, and you should not run it against
data you want to keep. Needs only Python and Docker.
"""

import importlib.util
import json
import time
import urllib.request
from pathlib import Path
from typing import Any
from uuid import uuid4

spec = importlib.util.spec_from_file_location(
    "documents", Path(__file__).with_name("test-documents.py")
)
assert spec and spec.loader
documents = importlib.util.module_from_spec(spec)
spec.loader.exec_module(documents)

HANDBOOK = b"# Handbook\n\n## Refunds\n\nRefunds take 30 days.\n\n## Parking\n\nParking is free.\n"


def join(api: Any, invite: str, email: str) -> None:
    person = {"token": invite, "password": documents.PASSWORD, "display_name": "Test"}
    api.call("POST", "/auth/invites/accept", 204, person)
    login = api.call("POST", "/auth/login", 200, {"email": email, "password": documents.PASSWORD})
    api.token = login["access_token"]


def ask(api: Any, question: str) -> tuple[dict[str, Any], float, float]:
    """The events by name, and after how many seconds the first and last one arrived."""
    conversation = api.call("POST", "/conversations", 201, {})["id"]
    request = urllib.request.Request(
        f"{documents.WEB}/api/v1/conversations/{conversation}/messages",
        json.dumps({"content": question, "client_message_id": str(uuid4())}).encode(),
        {"Authorization": f"Bearer {api.token}", "Content-Type": "application/json"},
    )
    events: dict[str, Any] = {"text": ""}
    started, first = time.monotonic(), 0.0
    with urllib.request.urlopen(request, timeout=300) as response:
        for line in response:
            first = first or time.monotonic() - started
            if line.startswith(b"event: "):
                name = line[7:].decode().strip()
            elif line.startswith(b"data: "):
                data = json.loads(line[6:])
                events[name] = data
                events["text"] += data.get("text", "")
    return events, first, time.monotonic() - started


def main() -> None:
    admin, user = documents.Api(), documents.Api()
    name = f"answers{int(time.time())}"
    email = f"{name}@example.com"
    created = documents.run("make", "-s", "organization", f"NAME={name}", f"ADMIN={email}")
    join(admin, created.rpartition("#")[2], email)
    invited = {"email": f"user-{email}"}
    join(user, admin.call("POST", "/users/invites", 201, invited)["token"], f"user-{email}")

    collection = admin.call("POST", "/collections", 201, {"name": "Private"})["id"]
    form = documents.form("handbook.md", HANDBOOK, collection_id=collection)
    path = "/documents/" + admin.call("POST", "/documents", 202, form)["id"]
    documents.wait(
        "the document is processed",
        90,
        lambda: admin.call("GET", path, 200)["active_version"] == 1,
    )

    events, first, last = ask(admin, "How long do refunds take?")
    assert "30" in events["text"], events
    assert events["citation"]["quote"] == "Refunds take 30 days.", events
    assert events["done"]["grounding"] == "grounded", events
    assert events["done"]["degraded"] == [], events
    assert first < 2 or first < last / 2, "the proxy holds the answer back"
    print(f"ok    a cited answer: {events['text']!r} ({last:.1f} s)")

    events, _, _ = ask(user, "How long do refunds take?")
    assert events["done"]["grounding"] == "declined", events
    print("ok    someone without access gets no answer")

    events, _, _ = ask(admin, "Which planet has the most moons?")
    assert events["done"]["grounding"] == "declined", events
    print("ok    a question the documents do not cover is declined")


if __name__ == "__main__":
    main()
