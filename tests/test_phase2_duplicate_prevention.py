from __future__ import annotations

import json
import uuid
from unittest.mock import patch

from fastapi.testclient import TestClient

from code_review.db.database import get_session_factory
from code_review.db.models import ConversationRecord, MessageRecord
from code_review.web.app import app

client = TestClient(app)


class _CountingFakeClient:
    def __init__(self, chunks: list[str]):
        self._chunks = chunks
        self.calls = 0

    def is_available(self) -> bool:
        return True

    def stream_chat(self, _messages):
        self.calls += 1
        yield from self._chunks


def _parse_sse_events(body: str) -> list[tuple[str | None, str, dict]]:
    events: list[tuple[str | None, str, dict]] = []
    for block in body.strip().split("\n\n"):
        if not block.strip():
            continue
        evt_id: str | None = None
        evt_type = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("id:"):
                evt_id = line[3:].strip()
            elif line.startswith("event:"):
                evt_type = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((evt_id, evt_type, json.loads("\n".join(data_lines))))
    return events


def test_send_message_stream_deduplicates_client_request_id():
    create_resp = client.post("/api/conversations", json={"title": "Phase 2 Idempotency"})
    assert create_resp.status_code == 201
    conv_id = create_resp.json()["id"]

    req_id = f"req-{uuid.uuid4().hex}"
    fake = _CountingFakeClient(["Hello ", "world!"])

    with patch("code_review.web.routes.conversation_routes.get_llm_client", return_value=fake):
        resp1 = client.post(
            f"/api/conversations/{conv_id}/messages/stream",
            json={"content": "Explain mutex", "client_request_id": req_id},
        )
        assert resp1.status_code == 200
        events1 = _parse_sse_events(resp1.text)
        ack1 = next(d for _, t, d in events1 if t == "ack")
        done1 = next(d for _, t, d in events1 if t == "done")
        assert ack1["generation_id"] == done1["generation_id"]
        assert all(eid is not None for eid, _, _ in events1)

        # Replay exact same client_request_id (e.g., double submit or network retry)
        resp2 = client.post(
            f"/api/conversations/{conv_id}/messages/stream",
            json={"content": "Explain mutex", "client_request_id": req_id},
        )
        assert resp2.status_code == 200
        events2 = _parse_sse_events(resp2.text)
        done2 = next(d for _, t, d in events2 if t == "done")
        assert done2["message_id"] == done1["message_id"]
        assert done2.get("deduplicated") is True

    assert fake.calls == 1

    sf = get_session_factory()
    with sf() as db:
        msgs = (
            db.query(MessageRecord)
            .filter(MessageRecord.conversation_id == conv_id)
            .order_by(MessageRecord.created_at.asc())
            .all()
        )
        user_msgs = [m for m in msgs if m.role == "user"]
        asst_msgs = [m for m in msgs if m.role == "assistant"]
        assert len(user_msgs) == 1
        assert len(asst_msgs) == 1
        assert asst_msgs[0].content == "Hello world!"


def test_create_conversation_stream_deduplicates_client_request_id():
    req_id = f"new-req-{uuid.uuid4().hex}"
    fake = _CountingFakeClient(["Initial ", "answer."])

    with patch("code_review.web.routes.conversation_routes.get_llm_client", return_value=fake):
        r1 = client.post(
            "/api/conversations/stream",
            json={"initial_message": "Start here", "client_request_id": req_id},
        )
        assert r1.status_code == 200
        e1 = _parse_sse_events(r1.text)
        init1 = next(d for _, t, d in e1 if t == "init")
        done1 = next(d for _, t, d in e1 if t == "done")

        r2 = client.post(
            "/api/conversations/stream",
            json={"initial_message": "Start here", "client_request_id": req_id},
        )
        assert r2.status_code == 200
        e2 = _parse_sse_events(r2.text)
        init2 = next(d for _, t, d in e2 if t == "init")
        done2 = next(d for _, t, d in e2 if t == "done")

        assert init2["id"] == init1["id"]
        assert done2["message_id"] == done1["message_id"]
        assert done2.get("deduplicated") is True

    assert fake.calls == 1

    sf = get_session_factory()
    with sf() as db:
        convs = db.query(ConversationRecord).filter(ConversationRecord.id == init1["id"]).all()
        assert len(convs) == 1
        msgs = db.query(MessageRecord).filter(MessageRecord.conversation_id == init1["id"]).all()
        assert len([m for m in msgs if m.role == "user"]) == 1
        assert len([m for m in msgs if m.role == "assistant"]) == 1


def test_empty_completion_emits_error_without_persisting_fake_assistant_message():
    create_resp = client.post("/api/conversations", json={"title": "Empty Guard Test"})
    assert create_resp.status_code == 201
    conv_id = create_resp.json()["id"]

    fake = _CountingFakeClient(["   ", ""])
    with patch("code_review.web.routes.conversation_routes.get_llm_client", return_value=fake):
        resp = client.post(
            f"/api/conversations/{conv_id}/messages/stream",
            json={"content": "Ping"},
        )
        assert resp.status_code == 200
        events = _parse_sse_events(resp.text)
        err_evts = [d for _, t, d in events if t == "error"]
        done_evts = [d for _, t, d in events if t == "done"]
        assert len(err_evts) == 1
        assert err_evts[0]["error_code"] == "EMPTY_RESPONSE"
        assert done_evts == []

    sf = get_session_factory()
    with sf() as db:
        asst_msgs = (
            db.query(MessageRecord)
            .filter(MessageRecord.conversation_id == conv_id, MessageRecord.role == "assistant")
            .all()
        )
        assert len(asst_msgs) == 0
