from datetime import UTC, datetime, timedelta
import uuid

import pytest
from fastapi.testclient import TestClient

from code_review.db.database import get_db
from code_review.db.models import ConversationRecord, MessageRecord, UserRecord
from code_review.web.app import app
from code_review.web.auth import create_access_token


@pytest.fixture
def client() -> TestClient:
    return TestClient(app)


@pytest.fixture
def test_user() -> UserRecord:
    db = next(get_db())
    email = f"search_test_{uuid.uuid4().hex[:8]}@nexarion.dev"
    user = UserRecord(
        id=str(uuid.uuid4()),
        email=email,
        name="Search Tester",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@pytest.fixture
def other_user() -> UserRecord:
    db = next(get_db())
    email = f"search_other_{uuid.uuid4().hex[:8]}@nexarion.dev"
    user = UserRecord(
        id=str(uuid.uuid4()),
        email=email,
        name="Other User",
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


def test_conversation_search_requires_authentication(client: TestClient):
    res = client.get("/api/conversations/search?q=FastAPI")
    assert res.status_code == 401


def test_conversation_search_empty_query(client: TestClient, test_user: UserRecord):
    token = create_access_token({"sub": test_user.id, "email": test_user.email})
    response = client.get(
        "/api/conversations/search?q=   ",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200
    assert response.json() == []


def test_conversation_search_recent_previous_conversations(
    client: TestClient, test_user: UserRecord, other_user: UserRecord
):
    db = next(get_db())
    token = create_access_token({"sub": test_user.id, "email": test_user.email})
    now = datetime.now(UTC)

    c_newer = ConversationRecord(
        id=str(uuid.uuid4()),
        user_id=test_user.id,
        title="Newest Chat",
        updated_at=now,
    )
    c_archived = ConversationRecord(
        id=str(uuid.uuid4()),
        user_id=test_user.id,
        title="Archived Old Chat",
        is_archived=True,
        updated_at=now - timedelta(days=3),
    )
    c_other = ConversationRecord(
        id=str(uuid.uuid4()),
        user_id=other_user.id,
        title="Other User Recent Chat",
        updated_at=now,
    )
    db.add_all([c_newer, c_archived, c_other])
    db.commit()

    m1 = MessageRecord(
        id=str(uuid.uuid4()),
        conversation_id=c_newer.id,
        role="assistant",
        content="Latest AI answer preview for newest chat.",
        created_at=now,
    )
    db.add(m1)
    db.commit()

    res = client.get(
        "/api/conversations/search?q=&recent=true&include_archived=true",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200
    data = res.json()
    ids = [item["id"] for item in data]
    assert ids[:2] == [c_newer.id, c_archived.id]
    assert c_other.id not in ids
    assert data[0]["snippet"] == "Latest AI answer preview for newest chat."
    assert data[0]["role"] == "assistant"
    assert data[1]["is_archived"] is True


def test_conversation_search_title_and_message_matches(
    client: TestClient, test_user: UserRecord, other_user: UserRecord
):
    db = next(get_db())
    token = create_access_token({"sub": test_user.id, "email": test_user.email})
    other_token = create_access_token({"sub": other_user.id, "email": other_user.email})

    unique_keyword = f"QuantumCrypto_{uuid.uuid4().hex[:6]}"

    # Conversation 1: title matches keyword
    conv1 = ConversationRecord(
        id=str(uuid.uuid4()),
        user_id=test_user.id,
        title=f"Review of {unique_keyword} Module",
    )
    # Conversation 2: user message matches keyword
    conv2 = ConversationRecord(
        id=str(uuid.uuid4()),
        user_id=test_user.id,
        title="Architecture Discussion",
    )
    msg2 = MessageRecord(
        id=str(uuid.uuid4()),
        conversation_id=conv2.id,
        role="user",
        content=f"How should we implement the {unique_keyword} protocol in Rust?",
    )
    # Conversation 3: assistant AI code review response matches keyword
    conv_ai = ConversationRecord(
        id=str(uuid.uuid4()),
        user_id=test_user.id,
        title="Legacy Code Review",
    )
    msg_ai = MessageRecord(
        id=str(uuid.uuid4()),
        conversation_id=conv_ai.id,
        role="assistant",
        content=f"Security review finding: validate keys before invoking {unique_keyword} verification.",
    )
    # Conversation 4: belonging to other_user with the same keyword
    conv3 = ConversationRecord(
        id=str(uuid.uuid4()),
        user_id=other_user.id,
        title=f"Private {unique_keyword} Notes",
    )

    db.add_all([conv1, conv2, conv_ai, conv3])
    db.commit()
    db.add_all([msg2, msg_ai])
    db.commit()

    # Exact & case-insensitive partial search as test_user
    partial_lower = unique_keyword[:10].lower()
    res = client.get(
        f"/api/conversations/search?q={partial_lower}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200
    data = res.json()
    assert len(data) == 3

    ids = [item["id"] for item in data]
    assert conv1.id in ids
    assert conv2.id in ids
    assert conv_ai.id in ids
    assert conv3.id not in ids  # other user's conversation excluded!

    # Title match ranks first ahead of single-message matches
    assert data[0]["id"] == conv1.id

    # Check snippet & role for user and assistant matches
    conv2_item = next(item for item in data if item["id"] == conv2.id)
    assert conv2_item["match_type"] == "message"
    assert unique_keyword in conv2_item["snippet"]
    assert conv2_item["role"] == "user"

    conv_ai_item = next(item for item in data if item["id"] == conv_ai.id)
    assert conv_ai_item["match_type"] == "message"
    assert unique_keyword in conv_ai_item["snippet"]
    assert conv_ai_item["role"] == "assistant"

    # Search as other_user
    res_other = client.get(
        f"/api/conversations/search?q={unique_keyword}",
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert res_other.status_code == 200
    other_data = res_other.json()
    assert len(other_data) == 1
    assert other_data[0]["id"] == conv3.id


def test_conversation_search_multi_keyword_and_older_not_starved(
    client: TestClient, test_user: UserRecord
):
    db = next(get_db())
    token = create_access_token({"sub": test_user.id, "email": test_user.email})
    kw_a = f"FastToken_{uuid.uuid4().hex[:5]}"
    kw_b = f"Middleware_{uuid.uuid4().hex[:5]}"
    now = datetime.now(UTC)

    # One recent chat with 65 messages matching kw_a (previously starved older convs!)
    chatty_conv = ConversationRecord(
        id=str(uuid.uuid4()),
        user_id=test_user.id,
        title="High Volume Recent Chat",
        updated_at=now,
    )
    # Older conversation from 10 days ago matching kw_a in title and kw_b in AI response
    older_conv = ConversationRecord(
        id=str(uuid.uuid4()),
        user_id=test_user.id,
        title=f"Production {kw_a} Backend",
        updated_at=now - timedelta(days=10),
    )
    db.add_all([chatty_conv, older_conv])
    db.commit()

    chatty_msgs = [
        MessageRecord(
            id=str(uuid.uuid4()),
            conversation_id=chatty_conv.id,
            role="assistant",
            content=f"High-volume entry #{i} mentioning {kw_a} repeatedly.",
            created_at=now - timedelta(seconds=i),
        )
        for i in range(65)
    ]
    older_msg = MessageRecord(
        id=str(uuid.uuid4()),
        conversation_id=older_conv.id,
        role="assistant",
        content=f"Configuring async {kw_b} dependency injection properly.",
        created_at=now - timedelta(days=10),
    )
    db.add_all([*chatty_msgs, older_msg])
    db.commit()

    # Single keyword with small limit must still return BOTH distinct conversations
    res_single = client.get(
        f"/api/conversations/search?q={kw_a}&limit=5",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res_single.status_code == 200
    single_ids = [item["id"] for item in res_single.json()]
    assert chatty_conv.id in single_ids
    assert older_conv.id in single_ids

    # Multi-keyword split across title + message only matches older_conv
    res_multi = client.get(
        f"/api/conversations/search?q={kw_a} {kw_b}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res_multi.status_code == 200
    multi_data = res_multi.json()
    assert len(multi_data) == 1
    assert multi_data[0]["id"] == older_conv.id
    assert multi_data[0]["match_type"] == "both"
    assert kw_b in multi_data[0]["snippet"]


def test_conversation_search_escapes_sql_wildcards(
    client: TestClient, test_user: UserRecord
):
    db = next(get_db())
    token = create_access_token({"sub": test_user.id, "email": test_user.email})
    unique = uuid.uuid4().hex[:6]

    conv_literal = ConversationRecord(
        id=str(uuid.uuid4()),
        user_id=test_user.id,
        title=f"Coverage 100%_check_{unique}",
    )
    conv_other = ConversationRecord(
        id=str(uuid.uuid4()),
        user_id=test_user.id,
        title=f"Coverage 100Xcheck {unique}",
    )
    db.add_all([conv_literal, conv_other])
    db.commit()

    res = client.get(
        f"/api/conversations/search?q=100%25_check_{unique}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200
    data = res.json()
    assert len(data) == 1
    assert data[0]["id"] == conv_literal.id


def test_conversation_search_archived_filter(client: TestClient, test_user: UserRecord):
    db = next(get_db())
    token = create_access_token({"sub": test_user.id, "email": test_user.email})
    kw = f"ArchiveTest_{uuid.uuid4().hex[:6]}"

    conv_active = ConversationRecord(
        id=str(uuid.uuid4()),
        user_id=test_user.id,
        title=f"Active {kw}",
        is_archived=False,
    )
    conv_archived = ConversationRecord(
        id=str(uuid.uuid4()),
        user_id=test_user.id,
        title=f"Archived {kw}",
        is_archived=True,
    )
    db.add_all([conv_active, conv_archived])
    db.commit()

    # Default: include_archived=False
    res = client.get(
        f"/api/conversations/search?q={kw}",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res.status_code == 200
    results = res.json()
    assert len(results) == 1
    assert results[0]["id"] == conv_active.id
    assert results[0]["is_archived"] is False

    # With include_archived=true
    res_all = client.get(
        f"/api/conversations/search?q={kw}&include_archived=true",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert res_all.status_code == 200
    results_all = res_all.json()
    assert len(results_all) == 2
    archived_item = next(item for item in results_all if item["id"] == conv_archived.id)
    assert archived_item["is_archived"] is True
