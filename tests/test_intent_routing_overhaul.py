"""Phase 8 regression suite for semantic intent classification, contextual follow-ups, and strict GitHub tool gating."""

from __future__ import annotations

import json
import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient

from code_review.db.database import get_db, init_database
from code_review.db.models import (
    ConversationRepositoryContextRecord,
    GitHubConnectionRecord,
    UserRecord,
)
from code_review.github.chat_orchestrator import is_full_repo_inspection_intent
from code_review.github.mode_router import (
    PR_SCOPED_TOOLS,
    REPO_INSPECTION_SCOPED_TOOLS,
    IntentClassifier,
    SemanticIntent,
    ToolExecutionRouter,
    ToolRequirementValidator,
    UserIntent,
)
from code_review.web.app import app
from code_review.web.auth import create_access_token
from code_review.web.crypto import encrypt_secret
from code_review.web.routes.conversation_routes import _build_system_prompt

client = TestClient(app)


@pytest.fixture(scope="module", autouse=True)
def _ensure_db():
    init_database()


def _create_connected_user() -> tuple[UserRecord, dict[str, str]]:
    gen = get_db()
    db = next(gen)
    try:
        user = UserRecord(
            id=str(uuid.uuid4()),
            email=f"intent_{uuid.uuid4().hex[:8]}@nexarion.dev",
            name="Intent Test User",
            github_connected=True,
            github_username="kaushalkr585-cmd",
            github_token="ghp_fake_token_for_routing_tests",
        )
        db.add(user)
        db.flush()
        conn = GitHubConnectionRecord(
            user_id=user.id,
            auth_method="oauth",
            github_account_id="99999",
            github_username="kaushalkr585-cmd",
            encrypted_access_token=encrypt_secret("ghp_fake_token_for_routing_tests"),
            connection_status="connected",
        )
        db.add(conn)
        db.commit()
        db.refresh(user)
        token = create_access_token({"sub": user.id, "email": user.email})
        return user, {"Authorization": f"Bearer {token}"}
    finally:
        gen.close()


def _parse_sse(raw_text: str) -> list[tuple[str, dict]]:
    events: list[tuple[str, dict]] = []
    for block in raw_text.strip().split("\n\n"):
        if not block.strip():
            continue
        evt_name = "message"
        data_lines: list[str] = []
        for line in block.splitlines():
            if line.startswith("event:"):
                evt_name = line[6:].strip()
            elif line.startswith("data:"):
                data_lines.append(line[5:].strip())
        if data_lines:
            events.append((evt_name, json.loads("\n".join(data_lines))))
    return events


def test_real_bug_deployed_and_test_shorthand_never_activates_github():
    user, headers = _create_connected_user()
    fake_llm = MagicMock()
    fake_llm.stream_chat.return_value = iter(
        ["That's awesome! Since I'm deployed now, anyone can try me out."]
    )

    with (
        patch("code_review.web.routes.conversation_routes.get_llm_client", return_value=fake_llm),
        patch("code_review.github.chat_orchestrator.GitHubService") as mock_gh,
    ):
        # Even in GitHub mode with an active repo selected & connected account with repos named Nexarion/test!
        conv_resp = client.post(
            "/api/conversations",
            json={"title": "GitHub Session", "mode": "github"},
            headers=headers,
        )
        assert conv_resp.status_code in (200, 201)
        conv_id = conv_resp.json()["id"]

        gen = get_db()
        db = next(gen)
        try:
            db.add(
                ConversationRepositoryContextRecord(
                    conversation_id=conv_id,
                    user_id=user.id,
                    repository_full_name="kaushalkr585-cmd/Nexarion",
                    default_branch="main",
                    selected_branch="main",
                )
            )
            db.commit()
        finally:
            gen.close()

        resp = client.post(
            f"/api/conversations/{conv_id}/messages/stream",
            json={
                "content": "I deployed u already anyone can test u",
                "mode": "github",
                "github_repo": "kaushalkr585-cmd/Nexarion",
            },
            headers=headers,
        )
        assert resp.status_code == 200
        mock_gh.assert_not_called()

    events = _parse_sse(resp.text)
    done_evt = next(d for name, d in events if name == "done")
    assert "which one should i inspect" not in done_evt["content"].lower()
    assert "deployed" in done_evt["content"].lower()


@pytest.mark.parametrize(
    "prompt,expected_semantic,expected_tools",
    [
        # TEST 1
        ("I deployed you already.", SemanticIntent.DEPLOYMENT_DISCUSSION, False),
        ("I deployed u already anyone can test u", SemanticIntent.DEPLOYMENT_DISCUSSION, False),
        # TEST 2
        ("Anyone can test you now.", SemanticIntent.DEPLOYMENT_DISCUSSION, False),
        # TEST 3
        ("How can I improve your performance?", SemanticIntent.PROJECT_DISCUSSION, False),
        ("How can I improve your UI?", SemanticIntent.PROJECT_DISCUSSION, False),
        ("What do you think about my project?", SemanticIntent.PROJECT_DISCUSSION, False),
        # TEST 4
        ("Inspect my Nexarion repository.", SemanticIntent.REPOSITORY_INSPECTION, True),
        # TEST 5
        ("Review my latest pull request.", SemanticIntent.PULL_REQUEST_REVIEW, True),
        # TEST 6
        ("Explain how your multi-agent architecture works.", SemanticIntent.KNOWLEDGE_QUESTION, False),
        # TEST 7
        ("Write a Python function to reverse a linked list.", SemanticIntent.CODE_GENERATION, False),
        ("Write a FastAPI authentication system", SemanticIntent.CODE_GENERATION, False),
        # TEST 8
        ("My deployment is failing. What should I check?", SemanticIntent.CODE_DEBUGGING, False),
        ("Why is my API returning 500?", SemanticIntent.CODE_DEBUGGING, False),
        # TEST 9
        ("Can you check my repository for this deployment error?", SemanticIntent.REPOSITORY_INSPECTION, True),
        # TEST 11
        ("I want to test you.", SemanticIntent.CASUAL_DISCUSSION, False),
        # Hinglish / informal / typo cases
        ("Bhai deploy kar diya ab koi bhi test kar sakta", SemanticIntent.DEPLOYMENT_DISCUSSION, False),
        ("I deployd you already", SemanticIntent.DEPLOYMENT_DISCUSSION, False),
        ("How are you doing?", SemanticIntent.GENERAL_CONVERSATION, False),
        ("Explain Python decorators", SemanticIntent.KNOWLEDGE_QUESTION, False),
    ],
)
def test_phase8_intent_matrix_and_tool_validation(prompt, expected_semantic, expected_tools):
    # Test BOTH normal mode and github mode (with connected repos named Nexarion and test)
    for mode in ("normal", "github"):
        res = IntentClassifier.analyze(
            prompt,
            mode=mode,
            explicit_repo="kaushalkr585-cmd/Nexarion" if mode == "github" else None,
            has_locked_repo=(mode == "github"),
            known_repo_names=["kaushalkr585-cmd/Nexarion", "kaushalkr585-cmd/test"],
        )
        check = ToolRequirementValidator.validate(res)
        assert res.semantic_intent == expected_semantic, (
            f"Prompt {prompt!r} in mode={mode} got {res.semantic_intent}, expected {expected_semantic}"
        )
        assert check.approved is expected_tools, (
            f"Prompt {prompt!r} tool approval expected {expected_tools}, got {check.approved}"
        )
        if not expected_tools:
            assert not is_full_repo_inspection_intent(prompt) or expected_semantic == SemanticIntent.PROJECT_DISCUSSION
            if expected_semantic in (
                SemanticIntent.DEPLOYMENT_DISCUSSION,
                SemanticIntent.KNOWLEDGE_QUESTION,
                SemanticIntent.CODE_GENERATION,
                SemanticIntent.CODE_DEBUGGING,
                SemanticIntent.CASUAL_DISCUSSION,
                SemanticIntent.GENERAL_CONVERSATION,
            ):
                assert is_full_repo_inspection_intent(prompt) is False


def test_phase8_test10_and_contextual_followups():
    # TEST 10: Deployment context follow-up
    deploy_history = [
        {"role": "user", "content": "I deployed Nexarion."},
        {"role": "assistant", "content": "That's awesome! Exciting to see it live."},
    ]
    followup = IntentClassifier.analyze("It's live now.", mode="github", history=deploy_history)
    assert followup.semantic_intent == SemanticIntent.DEPLOYMENT_DISCUSSION
    assert followup.resolved_from_context is True
    assert followup.requires_external_tools is False

    # Short error code follow-up ("500.") after API failure question
    debug_history = [
        {"role": "user", "content": "My API is failing."},
        {"role": "assistant", "content": "What error are you getting?"},
    ]
    code_followup = IntentClassifier.analyze("500.", mode="github", history=debug_history)
    assert code_followup.semantic_intent == SemanticIntent.CODE_DEBUGGING
    assert code_followup.resolved_from_context is True
    assert code_followup.requires_external_tools is False


def test_phase8_test12_attached_diff_never_calls_github():
    user, headers = _create_connected_user()
    diff = "diff --git a/app.py b/app.py\n+eval(user_input)\n"
    plan = ToolExecutionRouter.plan_chat_request(
        prompt="Find bugs in this attached diff.",
        requested_mode="github",
        user=user,
        diff_context=diff,
        explicit_repo="kaushalkr585-cmd/Nexarion",
        has_locked_repo=True,
    )
    assert plan.intent == UserIntent.ANALYZE_PROVIDED_CODE
    assert plan.use_github_orchestrator is False
    assert plan.allow_github_tools is False


def test_ambiguous_code_review_request_clarifies_without_github_calls():
    user, headers = _create_connected_user()
    with patch("code_review.github.chat_orchestrator.GitHubService") as mock_gh:
        resp = client.post(
            "/api/conversations/stream",
            json={"initial_message": "Can you review my code?", "mode": "github"},
            headers=headers,
        )
        assert resp.status_code == 200
        mock_gh.assert_not_called()

    events = _parse_sse(resp.text)
    done_evt = next(d for name, d in events if name == "done")
    assert "paste" in done_evt["content"].lower() or "attach" in done_evt["content"].lower()
    assert "which one should i inspect" not in done_evt["content"].lower()


def test_explicit_repo_and_pr_workflows_remain_intact():
    user, _ = _create_connected_user()
    gen = get_db()
    db = next(gen)
    try:
        repo_plan = ToolExecutionRouter.plan_chat_request(
            prompt="Inspect my Nexarion repository.",
            requested_mode="normal",
            db=db,
            user=user,
        )
        assert repo_plan.intent == UserIntent.GITHUB_REPO_INSPECTION
        assert repo_plan.allow_github_tools is True
        assert repo_plan.allowed_tools == REPO_INSPECTION_SCOPED_TOOLS

        pr_plan = ToolExecutionRouter.plan_chat_request(
            prompt="Review my latest pull request.",
            requested_mode="normal",
            db=db,
            user=user,
        )
        assert pr_plan.intent == UserIntent.GITHUB_PR_OPERATION
        assert pr_plan.allow_github_tools is True
        assert pr_plan.allowed_tools == PR_SCOPED_TOOLS
    finally:
        gen.close()


def test_nemotron_system_prompt_includes_intent_restraint_policy():
    prompt = _build_system_prompt()
    assert "INTENT INTERPRETATION & INTEGRATION RESTRAINT POLICY:" in prompt
    assert "Connected integrations are available capabilities, not mandatory actions." in prompt
    assert "Never fabricate tool execution or claim to have inspected files or repositories" in prompt
    assert "Never trigger creator-identity canned replies or dismiss technical questions" in prompt
    assert "Verified Architecture & Capability Honesty:" in prompt


@pytest.mark.parametrize(
    "prompt,expected_semantic,expected_route,expect_turn_guidance_phrase",
    [
        # 1. "How LangChain helps to develop you?" & informal variant from bug report
        (
            "how langchain helps to develop you ??",
            SemanticIntent.KNOWLEDGE_QUESTION,
            UserIntent.GENERAL_CODING,
            "Do NOT reject the question with a creator attribution",
        ),
        (
            "How LangChain helps to develop you?",
            SemanticIntent.KNOWLEDGE_QUESTION,
            UserIntent.GENERAL_CODING,
            "Do NOT reject the question with a creator attribution",
        ),
        # 2. "Who developed you?" -> genuine creator identity ask (no framework dismissal guidance)
        (
            "Who developed you?",
            SemanticIntent.GENERAL_CONVERSATION,
            UserIntent.CASUAL_CHAT,
            None,
        ),
        # 3. "How were you built?" / stack question
        (
            "How were you built?",
            SemanticIntent.KNOWLEDGE_QUESTION,
            UserIntent.GENERAL_CODING,
            "Nexarion's verified technical stack/architecture",
        ),
        (
            "what technologies were used to develop you?",
            SemanticIntent.KNOWLEDGE_QUESTION,
            UserIntent.GENERAL_CODING,
            "Nexarion's verified technical stack/architecture",
        ),
        # 4. "Can LangChain improve your capabilities?" / "can langchain make you smarter?"
        (
            "Can LangChain improve your capabilities?",
            SemanticIntent.KNOWLEDGE_QUESTION,
            UserIntent.GENERAL_CODING,
            "frameworks enhance workflows and integrations",
        ),
        (
            "can langchain make you smarter?",
            SemanticIntent.KNOWLEDGE_QUESTION,
            UserIntent.GENERAL_CODING,
            "frameworks enhance workflows and integrations",
        ),
        # 5. "How can I improve your architecture?" / "how do I make you better?"
        (
            "How can I improve your architecture?",
            SemanticIntent.PROJECT_DISCUSSION,
            UserIntent.GENERAL_CODING,
            None,
        ),
        (
            "how do I make you better?",
            SemanticIntent.PROJECT_DISCUSSION,
            UserIntent.GENERAL_CODING,
            None,
        ),
        # 6. "What model are you running?"
        (
            "What model are you running?",
            SemanticIntent.KNOWLEDGE_QUESTION,
            UserIntent.GENERAL_CODING,
            None,
        ),
        # 7. "Can you explain your multi-agent system?"
        (
            "Can you explain your multi-agent system?",
            SemanticIntent.KNOWLEDGE_QUESTION,
            UserIntent.GENERAL_CODING,
            None,
        ),
        # 8. "Can you modify your own code?"
        (
            "Can you modify your own code?",
            SemanticIntent.PROJECT_DISCUSSION,
            UserIntent.GENERAL_CODING,
            "do not autonomously modify or redeploy your own live production codebase",
        ),
    ],
)
def test_semantic_understanding_and_no_identity_override(
    prompt, expected_semantic, expected_route, expect_turn_guidance_phrase
):
    for mode in ("normal", "github"):
        res = IntentClassifier.analyze(
            prompt,
            mode=mode,
            explicit_repo="kaushalkr585-cmd/Nexarion" if mode == "github" else None,
            has_locked_repo=(mode == "github"),
            known_repo_names=["kaushalkr585-cmd/Nexarion", "kaushalkr585-cmd/langchain"],
        )
        check = ToolRequirementValidator.validate(res)
        assert res.semantic_intent == expected_semantic, (
            f"Prompt {prompt!r} in mode={mode} got {res.semantic_intent}, expected {expected_semantic}"
        )
        assert res.route_intent == expected_route
        assert res.requires_external_tools is False
        assert check.approved is False

    sys_prompt = _build_system_prompt(user_query=prompt)
    if expect_turn_guidance_phrase:
        assert "TURN-SPECIFIC SEMANTIC GUIDANCE:" in sys_prompt
        assert expect_turn_guidance_phrase in sys_prompt
    else:
        assert "TURN-SPECIFIC SEMANTIC GUIDANCE:" not in sys_prompt

    # Only genuine model questions disclose underlying runtime model breakdown
    if "model" in prompt.lower():
        assert "Underlying Model (EXPLICIT USER ASK ONLY):" in sys_prompt
    else:
        assert "Strict Internal LLM & Architecture Privacy:" in sys_prompt


def test_langchain_question_streams_without_github_or_duplicate_responses():
    user, headers = _create_connected_user()
    fake_llm = MagicMock()
    captured_messages = []

    def _capture_stream(msgs):
        captured_messages.append(msgs)
        yield "LangChain helps developers build AI assistants with tool calling, retrieval, and orchestration."

    fake_llm.stream_chat.side_effect = _capture_stream

    with (
        patch("code_review.web.routes.conversation_routes.get_llm_client", return_value=fake_llm),
        patch("code_review.github.chat_orchestrator.GitHubService") as mock_gh,
    ):
        resp = client.post(
            "/api/conversations/stream",
            json={
                "initial_message": "how langchain helps to develop you ??",
                "mode": "github",
                "client_request_id": f"sem-{uuid.uuid4().hex}",
            },
            headers=headers,
        )
        assert resp.status_code == 200
        mock_gh.assert_not_called()

    events = _parse_sse(resp.text)
    done_evts = [d for name, d in events if name == "done"]
    assert len(done_evts) == 1
    assert "LangChain" in done_evts[0]["content"]
    sys_msg = captured_messages[0][0]["content"]
    assert "Do NOT reject the question with a creator attribution" in sys_msg
