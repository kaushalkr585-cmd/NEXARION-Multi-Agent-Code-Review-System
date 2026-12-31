from __future__ import annotations

import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Any, Literal

from sqlalchemy.orm import Session

from code_review.db.models import UserRecord
from code_review.github.auth_resolver import ResolvedGitHubAuth, resolve_user_github_context
from code_review.github.tools import VALID_TOOL_NAMES

ChatMode = Literal["normal", "github"]
VALID_CHAT_MODES: frozenset[str] = frozenset({"normal", "github"})


class UserIntent(StrEnum):
    CASUAL_CHAT = "casual_chat"
    GENERAL_CODING = "general_coding"
    ANALYZE_PROVIDED_CODE = "analyze_provided_code"
    EDUCATIONAL_GITHUB = "educational_github"
    GITHUB_REPO_LIST = "github_repo_list"
    GITHUB_REPO_INSPECTION = "github_repo_inspection"
    GITHUB_PR_OPERATION = "github_pr_operation"


class SemanticIntent(StrEnum):
    GENERAL_CONVERSATION = "general_conversation"
    GREETING = "greeting"
    CASUAL_DISCUSSION = "casual_discussion"
    KNOWLEDGE_QUESTION = "knowledge_question"
    CODING_QUESTION = "coding_question"
    CODE_GENERATION = "code_generation"
    CODE_DEBUGGING = "code_debugging"
    CODE_EXPLANATION = "code_explanation"
    REPOSITORY_INSPECTION = "repository_inspection"
    SECURITY_AUDIT = "security_audit"
    PULL_REQUEST_REVIEW = "pull_request_review"
    GITHUB_ACTION = "github_action"
    DEPLOYMENT_DISCUSSION = "deployment_discussion"
    PROJECT_DISCUSSION = "project_discussion"
    CLARIFICATION_REQUIRED = "clarification_required"


@dataclass(frozen=True)
class IntentClassificationResult:
    semantic_intent: SemanticIntent
    route_intent: UserIntent
    requires_external_tools: bool = False
    needs_clarification: bool = False
    clarification_message: str | None = None
    resolved_from_context: bool = False
    confidence: float = 0.9
    reason: str = ""


@dataclass(frozen=True)
class ToolRequirementCheck:
    actual_goal: str
    requires_external_info: bool
    tool_necessary: bool
    serves_request_directly: bool
    approved: bool
    reason: str


EXPLICIT_REPO_RE = re.compile(r"\b([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)\b")
GITHUB_URL_RE = re.compile(r"https?://github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)")
GITHUB_PR_URL_RE = re.compile(
    r"https?://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/pull/\d+",
    re.IGNORECASE,
)

CASUAL_GREETING_RE = re.compile(
    r"^\s*(?:hi|hello|hey|yo|sup|good morning|good afternoon|good evening|"
    r"how are you(?: doing)?|how's it going|what's up|wassup|namaste|"
    r"kaise ho|kya haal(?: hai)?|sab theek|thanks|thank you|thx|ty|ok|okay|cool|nice|awesome|great|bye)"
    r"(?:[\s,!]+(?:there|nexarion|how are you(?: doing)?|how's it going|what's up|man|bro|bhai|yaar|team))?[!.? ]*$",
    re.IGNORECASE,
)

_SHORTHAND_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bu\b", re.IGNORECASE), "you"),
    (re.compile(r"\bur\b", re.IGNORECASE), "your"),
    (re.compile(r"\br\b", re.IGNORECASE), "are"),
    (re.compile(r"\bpls\b|\bplz\b", re.IGNORECASE), "please"),
    (re.compile(r"\bthx\b|\bty\b", re.IGNORECASE), "thanks"),
    (re.compile(r"\b(?:deployd|deploued|deploied|deloyed)\b", re.IGNORECASE), "deployed"),
    (re.compile(r"\b(?:repositary|repositry|respository)\b", re.IGNORECASE), "repository"),
    (re.compile(r"\b(?:vulnerablity|vulns)\b", re.IGNORECASE), "vulnerability"),
    (re.compile(r"\b(?:langchian|lang\s+chain)\b", re.IGNORECASE), "langchain"),
    (re.compile(r"\b(?:techonologies|technologes|technolgies)\b", re.IGNORECASE), "technologies"),
    (re.compile(r"\b(?:capabilites|capabillities)\b", re.IGNORECASE), "capabilities"),
    (re.compile(r"\b(?:architechture|architectur)\b", re.IGNORECASE), "architecture"),
    (re.compile(r"\b(?:modfy|modfiy)\b", re.IGNORECASE), "modify"),
    (re.compile(r"\bsmartr\b", re.IGNORECASE), "smarter"),
    (re.compile(r"\bbettr\b", re.IGNORECASE), "better"),
)

_DEPLOYMENT_CHATTER_RE = re.compile(
    r"\b(?:i|we)?\s*(?:have|already|finally|just)?\s*(?:deployed|launched|shipped|hosted|published)\s+"
    r"(?:you|nexarion|it|the app|my app|this)\b"
    r"|\banyone\s+can\s+(?:test|try|use|access)\s+(?:you|nexarion|it)\b"
    r"|\b(?:you|nexarion|it)(?:'s|\s+is|\s+are)\s+(?:live|deployed|online|up|running)\s*(?:now|already)?\b"
    r"|\bdeploy\s+kar\s+diya\b|\blive\s+ho\s+gaya\b|\btest\s+kar\s+sakte\b",
    re.IGNORECASE,
)

_TROUBLESHOOTING_QUESTION_RE = re.compile(
    r"\b(?:is\s+failing|keeps?\s+failing|not\s+working|returning\s+\d{3}|"
    r"what\s+should\s+i\s+check|why\s+is\s+(?:my|the)\b|how\s+(?:do\s+i|to)\s+(?:fix|debug|troubleshoot|solve))\b",
    re.IGNORECASE,
)

_ASSISTANT_PROJECT_DISCUSSION_RE = re.compile(
    r"\b(?:improve|upgrade|optimize|make)\s+(?:your|nexarion(?:'s)?)\s+"
    r"(?:ui|ux|design|performance|speed|responses?|prompts?|architecture|capabilities)\b"
    r"|\bhow\s+(?:do\s+i|can\s+i|to)\s+make\s+(?:you|nexarion)\s+better\b"
    r"|\bwhat\s+do\s+you\s+think\s+about\s+(?:my|our)\s+(?:project|app|idea|code|design)\b"
    r"|\b(?:explain|describe|how\s+does)\s+(?:your|nexarion(?:'s)?)\s+"
    r"(?:multi[- ]agent|architecture|system|pipeline|routing|agents?)\b"
    r"|\b(?:can\s+you\s+)?(?:modify|edit|rewrite|update|improve|change)\s+(?:your|nexarion(?:'s)?)\s+own\s+code\b"
    r"|\bi\s+(?:want|would\s+like)\s+to\s+test\s+(?:you|nexarion)\b"
    r"|\bhow\s+can\s+(?:i|someone|users?)\s+test\s+(?:you|nexarion)\b",
    re.IGNORECASE,
)

_FRAMEWORK_OR_BUILD_QUESTION_RE = re.compile(
    r"\b(?:how|can|could|does|do|what|why|would|will)\b.{0,80}\b"
    r"(?:langchain|llamaindex|framework|frameworks|technologies|tech\s+stack|stack|"
    r"built|develop\s+you|make\s+you\s+smarter|improve\s+your\s+capabilities|"
    r"explain\s+your\s+multi[- ]agent)\b",
    re.IGNORECASE,
)

_GENUINE_IDENTITY_OR_CREATOR_RE = re.compile(
    r"^\s*(?:who\s+(?:are\s+you|created\s+you|developed\s+you|built\s+you|made\s+you)|"
    r"what\s+(?:are\s+you|is\s+your\s+purpose)|introduce\s+yourself|"
    r"(?:which|what)\s+model\s+(?:are\s+you\s+running(?:\s+on)?|powers\s+you))\b",
    re.IGNORECASE,
)

_CODE_GENERATION_LEAD_RE = re.compile(
    r"^\s*(?:write|create|build|generate|implement|code|make|draft|give\s+me)\s+"
    r"(?:a|an|some|the)?\s*(?:[A-Za-z0-9_+#.-]+\s+){0,4}"
    r"(?:function|script|class|endpoint|api|service|component|hook|query|program|algorithm|middleware|system|authentication)\b",
    re.IGNORECASE,
)

_CODE_DEBUGGING_LEAD_RE = re.compile(
    r"^\s*(?:why\s+is|fix|debug|troubleshoot|solve)\b|\b(?:error|exception|traceback|stack\s*trace|returning\s+\d{3}|status\s*\d{3}|crash(?:ing)?)\b",
    re.IGNORECASE,
)

_AMBIGUOUS_CODE_REVIEW_RE = re.compile(
    r"^\s*(?:can\s+you\s+|please\s+|could\s+you\s+)?(?:review|check|audit|analyze|find\s+(?:bugs|issues|security\s+vulnerabilities)\s+in)\s+"
    r"(?:my|our|the)\s+(?:code|snippet|changes|app)\s*[.?!]*$",
    re.IGNORECASE,
)

_HINGLISH_CASUAL_RE = re.compile(
    r"\b(?:kya\s+haal|kaise\s+ho|theek\s+hai|mast\s+hai|sab\s+sahi|shukriya|dhanyavaad|bhai|yaar|chal\s+rha)\b",
    re.IGNORECASE,
)

REPO_LIST_PHRASES = (
    "list my repo",
    "list my github repo",
    "show my repo",
    "show my github repo",
    "what repositories",
    "which repositories",
    "my repositories",
    "list repositories",
)

_EDUCATIONAL_LEAD_RE = re.compile(
    r"^\s*(?:what\s+(?:is|are)|explain|how\s+(?:does|do|to|can\s+i|should\s+i)|"
    r"why\s+(?:does|do|is|use)|tell\s+me\s+about|describe\s+how|"
    r"difference\s+between|compare\s+.+\s+(?:vs|versus|and)\s+|"
    r"guide\s+to|tutorial\s+(?:on|for)|overview\s+of)\b",
    re.IGNORECASE,
)

_EDUCATIONAL_CONCEPT_RE = re.compile(
    r"\b(?:what\s+is\s+(?:a|an)\s+(?:pull\s+request|repo|repository|fork|commit|branch|"
    r"webhook|oauth|github\s+actions?|ci/cd)|"
    r"explain\s+(?:github\s+oauth|github\s+actions?|github\s+apps?|webhooks?|"
    r"pull\s+requests?|git\s+\w+|oauth|ci/cd))\b",
    re.IGNORECASE,
)

_PASTED_CODE_CUE_RE = re.compile(
    r"(?:```[\s\S]*```|"
    r"\b(?:(?:this|the|following|below|above|attached|pasted|provided)\s+){1,3}"
    r"(?:python|js|javascript|ts|typescript|java|c\+\+|cpp|go|rust|sql|bash|code|snippet|"
    r"function|class|method|script|diff|patch|error|traceback|log|file)\b)",
    re.IGNORECASE,
)

_FENCED_CODE_BLOCK_RE = re.compile(r"```[\s\S]*?```", re.MULTILINE)

_TARGETED_PR_ACTION_RE = re.compile(
    r"(?:\b(?:inspect|analyze|review|check|audit|show|fetch|list|summarize|examine)\b.{0,45}"
    r"\b(?:(?:my|our|the|open|latest|recent|active)\s+)?(?:github\s+)?(?:pull\s+requests?|prs?)\b"
    r"|\bpr\s*#\d+\b|\bpull\s+request\s*#\d+\b)",
    re.IGNORECASE,
)

_POSSESSIVE_REPO_RE = re.compile(
    r"\b(?:my|our)\s+(?:[A-Za-z0-9_.-]+\s+)?(?:github\s+)?(?:repos?|repository|repositories|codebase)\b",
    re.IGNORECASE,
)

_REPO_TARGET_VERB_RE = re.compile(
    r"\b(?:inspect|analyze|analyse|audit|review|scan|explore|browse|examine|check|search|fetch|list|summari[sz]e|read|explain|describe)\b"
    r".{0,140}"
    r"(?:\b(?:my|our|this|the)\s+(?:[A-Za-z0-9_.-]+\s+)?(?:github\s+)?(?:repos?|repository|repositories|codebase)\b"
    r"|\b[A-Za-z0-9][A-Za-z0-9_.-]{1,40}\s+(?:github\s+)?(?:repos?|repository|repositories|codebase)\b"
    r"|\bgithub\s+repos?(?:itory|itories)?\b)",
    re.IGNORECASE,
)

_REPO_SCOPE_PHRASE_RE = re.compile(
    r"\b(?:in|of|from|on|inside|across)\s+(?:(?:my|our|this|the)\s+)?"
    r"(?:(?:[A-Za-z0-9_.-]+\s+)?(?:github\s+)?(?:repos?|repository|codebase))\b",
    re.IGNORECASE,
)

_README_IN_REPO_RE = re.compile(
    r"\bread(?:me)?\b.{0,80}\b(?:readme(?:\.md)?|docs?|repository|repo|codebase)\b",
    re.IGNORECASE,
)

_GITHUB_COMMITS_WORKFLOW_RE = re.compile(
    r"\b(?:inspect|analyze|review|check|show|fetch|list|summarize)\b.{0,45}"
    r"\b(?:my|our)\b.{0,30}\b(?:commits?|branches|issues?|workflow\s+runs?|github\s+actions?\s+runs?)\b",
    re.IGNORECASE,
)

_GITHUB_MODE_PROJECT_RE = re.compile(
    r"\b(?:inspect|analyze|audit|review|explore|examine)\s+(?:my|our)\s+(?:[A-Za-z0-9_.-]+\s+)?project\b",
    re.IGNORECASE,
)

_LOCKED_REPO_FOLLOWUP_CUES = (
    "file",
    "files",
    "directory",
    "folder",
    "branch",
    "commit",
    "commits",
    "pr",
    "pull request",
    "repo",
    "repository",
    "inspect",
    "audit",
    "vulnerabilit",
    "readme",
    "workflow",
    "entrypoint",
    "entry point",
)

# Tool scopes by intent so an explicit GitHub ask in Normal Mode never unlocks unrelated tools
REPO_LIST_SCOPED_TOOLS: frozenset[str] = frozenset(
    {"get_user_repositories", "search_repositories"}
)
PR_SCOPED_TOOLS: frozenset[str] = frozenset(
    {
        "get_user_repositories",
        "get_repository_details",
        "get_pull_requests",
        "get_pull_request_details",
        "get_pull_request_diff",
        "get_pull_request_files",
        "get_pull_request_reviews",
        "get_pull_request_comments",
    }
)
REPO_INSPECTION_SCOPED_TOOLS: frozenset[str] = frozenset(
    {
        "get_user_repositories",
        "explore_repository_overview",
        "get_repository_details",
        "get_repository_branches",
        "get_repository_tree",
        "get_repository_contents",
        "fetch_file",
        "fetch_files",
        "search_repository_code",
        "get_commit_history",
        "get_commit_details",
        "compare_commits",
        "run_security_and_quality_agents",
    }
)
ALL_GITHUB_TOOLS: frozenset[str] = VALID_TOOL_NAMES


def extract_explicit_repo_slug(prompt: str) -> str | None:
    """Extract explicit `owner/repo` slug from a GitHub URL or owner/repo token in text."""
    url_match = GITHUB_URL_RE.search(prompt or "")
    if url_match:
        owner, repo = url_match.group(1), url_match.group(2)
        return f"{owner}/{repo.removesuffix('.git')}"
    for match in EXPLICIT_REPO_RE.finditer(prompt or ""):
        candidate = match.group(1)
        owner, repo = candidate.split("/", 1)
        if owner.lower() in (
            "src",
            "app",
            "api",
            "frontend",
            "backend",
            "tests",
            "docs",
            "http",
            "https",
            "application",
            "text",
            "usr",
            "var",
            "etc",
            "ci",
        ):
            continue
        if "." in repo and not repo.endswith((".js", ".py", ".ts", ".tsx", ".jsx", ".md", ".json")):
            return candidate
        if "-" in owner or "_" in owner or (repo and repo[0].isupper()):
            return candidate
    return None


def _normalize_conversational_text(text: str) -> str:
    """Normalize informal shorthand and common typos without altering code or URLs."""
    normalized = (text or "").strip()
    if not normalized:
        return ""
    for pattern, replacement in _SHORTHAND_REPLACEMENTS:
        normalized = pattern.sub(replacement, normalized)
    return normalized


def looks_like_casual_chitchat(prompt: str) -> bool:
    clean = _normalize_conversational_text(prompt)
    if not clean:
        return True
    if CASUAL_GREETING_RE.match(clean):
        return True
    if _DEPLOYMENT_CHATTER_RE.search(clean):
        return False
    if _HINGLISH_CASUAL_RE.search(clean) and len(clean.split()) <= 10:
        return True
    return False


class ChatModeResolver:
    """Validates and resolves authoritative chat mode ('normal' | 'github')."""

    @staticmethod
    def normalize_mode(raw_mode: Any) -> ChatMode:
        if not isinstance(raw_mode, str):
            raise ValueError("Invalid chat mode: expected 'normal' or 'github'.")
        clean = raw_mode.strip().lower()
        if clean not in VALID_CHAT_MODES:
            raise ValueError("Invalid chat mode: must be either 'normal' or 'github'.")
        return clean  # type: ignore[return-value]

    @classmethod
    def resolve(
        cls,
        *,
        mode: Any = None,
        github_mode: bool | None = None,
    ) -> ChatMode:
        """
        Resolve mode deterministically for the incoming request:
        - Explicit `mode` is always authoritative and strictly validated.
        - Legacy `github_mode=True` is honored only when `mode` is omitted (`None`).
        - Missing mode always defaults strictly to `'normal'`, never `'github'`.
        """
        if mode is not None:
            return cls.normalize_mode(mode)
        if github_mode is True:
            return "github"
        return "normal"


class IntentClassifier:
    """
    Semantic, conversation-history-aware intent classifier with strict separation
    between conversational/technical discussion and explicit GitHub/tool actions.
    """

    @staticmethod
    def _has_explicit_github_action_cue(prose_lower: str) -> bool:
        return any(
            kw in prose_lower
            for kw in (
                "github",
                "repository",
                "repositories",
                "repo",
                "repos",
                "pull request",
                "codebase",
                "workflow run",
            )
        ) or bool(re.search(r"\bpr\s*#?\d*\b", prose_lower))

    @classmethod
    def analyze(
        cls,
        prompt: str,
        *,
        mode: ChatMode,
        diff_context: str | None = None,
        document_context: str | None = None,
        explicit_repo: str | None = None,
        has_locked_repo: bool = False,
        known_repo_names: set[str] | list[str] | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> IntentClassificationResult:
        raw_clean = (prompt or "").strip()
        clean = _normalize_conversational_text(raw_clean)
        lower = clean.lower()

        if not raw_clean:
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.GREETING,
                route_intent=UserIntent.CASUAL_CHAT,
                reason="Empty prompt treated as casual greeting.",
            )

        prose_only = _FENCED_CODE_BLOCK_RE.sub(" ", clean).strip() or clean
        prose_lower = prose_only.lower()
        has_gh_target_cue = cls._has_explicit_github_action_cue(prose_lower)
        slug_in_prompt = extract_explicit_repo_slug(raw_clean)
        has_pr_url = bool(GITHUB_PR_URL_RE.search(raw_clean))
        has_gh_url = bool(GITHUB_URL_RE.search(raw_clean))

        # 1. Greetings & casual / Hinglish / self-referential chatter NEVER invoke tools
        if looks_like_casual_chitchat(clean) and not slug_in_prompt and not has_gh_url:
            is_greeting = bool(
                re.match(
                    r"^\s*(?:hi|hello|hey|yo|sup|good\s+(?:morning|afternoon|evening)|namaste)\b",
                    lower,
                )
            )
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.GREETING
                if is_greeting
                else SemanticIntent.GENERAL_CONVERSATION,
                route_intent=UserIntent.CASUAL_CHAT,
                requires_external_tools=False,
                reason="Conversational greeting or casual reply.",
            )

        # 2. Deployment chatter & live-testing excitement about Nexarion or user's app
        # ("I deployed u already anyone can test u", "I deployed you", "Anyone can test you now")
        # Only triggers repository inspection if user explicitly asks to inspect/check a repository.
        recent_history = [m for m in (history or []) if (m.get("content") or "").strip()]
        prior_turns = (
            recent_history[:-1]
            if recent_history
            and recent_history[-1].get("role") == "user"
            and (recent_history[-1].get("content") or "").strip() == raw_clean
            else recent_history
        )
        if (
            _DEPLOYMENT_CHATTER_RE.search(prose_only)
            and not _REPO_TARGET_VERB_RE.search(prose_only)
            and not _POSSESSIVE_REPO_RE.search(prose_only)
            and not has_gh_url
            and not _TROUBLESHOOTING_QUESTION_RE.search(prose_only)
        ):
            prior_deploy_ctx = any(
                "deploy" in _normalize_conversational_text(m.get("content") or "").lower()
                for m in prior_turns
            )
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.DEPLOYMENT_DISCUSSION,
                route_intent=UserIntent.CASUAL_CHAT,
                requires_external_tools=False,
                resolved_from_context=prior_deploy_ctx and len(prose_only.split()) <= 7,
                reason="Deployment or live availability update directed conversationally.",
            )

        # 3. Project / UI / Performance / Framework / Self-capability discussion without tool request
        # Never mistake "How LangChain helps develop you?" or "Can you modify your own code?"
        # for repo actions or creator-identity overrides.
        if (
            _FRAMEWORK_OR_BUILD_QUESTION_RE.search(prose_only)
            and not _GENUINE_IDENTITY_OR_CREATOR_RE.search(prose_only)
            and not _POSSESSIVE_REPO_RE.search(prose_only)
            and not _REPO_TARGET_VERB_RE.search(prose_only)
            and not has_gh_url
        ):
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.KNOWLEDGE_QUESTION,
                route_intent=UserIntent.GENERAL_CODING,
                requires_external_tools=False,
                reason="Technical question about frameworks, AI assistant development, or system stack.",
            )

        if (
            _ASSISTANT_PROJECT_DISCUSSION_RE.search(prose_only)
            and not _POSSESSIVE_REPO_RE.search(prose_only)
            and not _REPO_TARGET_VERB_RE.search(prose_only)
            and not has_gh_url
        ):
            sem = (
                SemanticIntent.KNOWLEDGE_QUESTION
                if any(kw in prose_lower for kw in ("architecture", "multi-agent", "langchain", "capabilities"))
                and (prose_lower.startswith(("explain", "can you explain", "how does", "how can", "what")) or "multi-agent" in prose_lower)
                and "improve your architecture" not in prose_lower
                and "make you better" not in prose_lower
                else SemanticIntent.CASUAL_DISCUSSION
                if "test you" in prose_lower or "test nexarion" in prose_lower
                else SemanticIntent.PROJECT_DISCUSSION
            )
            route = (
                UserIntent.CASUAL_CHAT
                if sem == SemanticIntent.CASUAL_DISCUSSION
                else UserIntent.GENERAL_CODING
            )
            return IntentClassificationResult(
                semantic_intent=sem,
                route_intent=route,
                requires_external_tools=False,
                reason="Discussion about Nexarion architecture, capabilities, or project advice without tool request.",
            )

        if _GENUINE_IDENTITY_OR_CREATOR_RE.search(prose_only) and not _POSSESSIVE_REPO_RE.search(prose_only):
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.KNOWLEDGE_QUESTION
                if "model" in prose_lower
                else SemanticIntent.GENERAL_CONVERSATION,
                route_intent=UserIntent.GENERAL_CODING
                if "model" in prose_lower
                else UserIntent.CASUAL_CHAT,
                requires_external_tools=False,
                reason="Genuine Nexarion identity, creator, or runtime model question.",
            )

        # 4. Short conversational follow-ups resolved from recent history (coreference/pronouns)
        word_count = len(prose_only.split())
        if word_count <= 7 and prior_turns and not has_gh_target_cue and not has_gh_url and not slug_in_prompt:
            prev_user = next(
                (m["content"] for m in reversed(prior_turns) if m.get("role") == "user"),
                "",
            )
            prev_asst = next(
                (m["content"] for m in reversed(prior_turns) if m.get("role") == "assistant"),
                "",
            )
            prev_user_norm = _normalize_conversational_text(prev_user)

            # Follow-up like "It's live now." or "Anyone can try it." after deployment discussion
            if _DEPLOYMENT_CHATTER_RE.search(prev_user_norm) or "deployed" in prev_user_norm.lower():
                if re.search(
                    r"\b(?:live|deployed|ready|test|try|check\s+it\s+out|online|running|done)\b",
                    prose_lower,
                ):
                    return IntentClassificationResult(
                        semantic_intent=SemanticIntent.DEPLOYMENT_DISCUSSION,
                        route_intent=UserIntent.CASUAL_CHAT,
                        requires_external_tools=False,
                        resolved_from_context=True,
                        reason="Follow-up resolved from prior deployment conversation.",
                    )

            # Numeric HTTP error / short clarification follow-up ("500.", "401 unauthorized")
            if re.match(r"^\s*\d{3}(?:\s+\w+){0,4}[.!?]*$", prose_only) or (
                _CODE_DEBUGGING_LEAD_RE.search(prev_user_norm)
                or _TROUBLESHOOTING_QUESTION_RE.search(prev_user_norm)
                or "error" in prev_asst.lower()
            ):
                if not _POSSESSIVE_REPO_RE.search(prose_only):
                    return IntentClassificationResult(
                        semantic_intent=SemanticIntent.CODE_DEBUGGING,
                        route_intent=UserIntent.GENERAL_CODING,
                        requires_external_tools=False,
                        resolved_from_context=True,
                        reason="Short troubleshooting follow-up resolved from conversation history.",
                    )

        # 5. Attached diff or uploaded document directly takes precedence unless repo explicitly targeted
        if diff_context and not _POSSESSIVE_REPO_RE.search(prose_only) and not _REPO_TARGET_VERB_RE.search(prose_only):
            sem = (
                SemanticIntent.SECURITY_AUDIT
                if any(w in prose_lower for w in ("security", "vulnerab", "audit"))
                else SemanticIntent.CODE_DEBUGGING
            )
            return IntentClassificationResult(
                semantic_intent=sem,
                route_intent=UserIntent.ANALYZE_PROVIDED_CODE,
                requires_external_tools=False,
                reason="Analyzing user-attached diff directly.",
            )

        # 6. Known repo detection with strong anti-false-positive protection:
        # Never treat words like "test", "app", or "nexarion" as repo references unless paired
        # with explicit repository/codebase context (owner/repo slug or repo/codebase/inspect words).
        mentions_known_repo = False
        if known_repo_names and not _EDUCATIONAL_CONCEPT_RE.search(prose_only):
            strong_repo_cues = (
                "inspect",
                "analyze",
                "analyse",
                "audit",
                "review",
                "scan",
                "explore",
                "examine",
                "check",
                "read",
                "readme",
                "architecture",
                "backend",
                "frontend",
                "database",
                "codebase",
                "repo",
                "repository",
                "structure",
                "files",
                "vulnerab",
            )
            weak_generic_repo_names = {
                "test",
                "tests",
                "app",
                "web",
                "code",
                "api",
                "demo",
                "ui",
                "main",
                "project",
                "nexarion",
            }
            if any(cue in prose_lower for cue in strong_repo_cues):
                for rname in known_repo_names:
                    short = rname.split("/")[-1].strip().lower()
                    if len(short) < 3:
                        continue
                    if re.search(rf"(?<![a-z0-9_]){re.escape(short)}(?![a-z0-9_])", prose_lower):
                        if short in weak_generic_repo_names:
                            # Require explicit codebase/repo phrasing alongside common words like "test" or "nexarion"
                            if not any(
                                rword in prose_lower
                                for rword in ("repo", "repository", "codebase", "backend", "files", "readme", "pull request")
                            ):
                                continue
                        mentions_known_repo = True
                        break

        has_repo_list_ask = any(
            re.search(r"\b" + p + r"(?:s|itories)?\b", prose_lower) for p in REPO_LIST_PHRASES
        )
        has_targeted_pr = (has_pr_url or bool(_TARGETED_PR_ACTION_RE.search(prose_only))) and not bool(
            re.search(r"\bwhat\s+is\s+a\s+pull\s+request\b", prose_lower)
        )
        selected_repo_request = (explicit_repo or (mode == "github" and has_locked_repo)) and re.fullmatch(
            r"(?:please\s+)?(?:(?:explore|browse|summari[sz]e|inspect|audit|review)(?:\s+(?:it|this|repo|repository|codebase))?"
            r"|(?:(?:give me|show me|run|start|do)\s+)?(?:(?:a|an|the|quick|full|deep|security)\s+)*"
            r"(?:tour|overview|summary|audit|inspection|review))[.!?]*",
            prose_lower.strip(),
        )
        has_explicit_repo_target = bool(
            has_gh_url
            or selected_repo_request
            or re.fullmatch(r"(?:please\s+)?(?:explore|browse)\s+(?:a\s+)?(?:repository|repo)[.!?]*", prose_lower)
            or slug_in_prompt
            or mentions_known_repo
            or _POSSESSIVE_REPO_RE.search(prose_only)
            or _REPO_TARGET_VERB_RE.search(prose_only)
            or _REPO_SCOPE_PHRASE_RE.search(prose_only)
            or _GITHUB_COMMITS_WORKFLOW_RE.search(prose_only)
            or (
                _README_IN_REPO_RE.search(prose_only)
                and any(tok in prose_lower for tok in ("repo", "repository", "codebase", "github"))
            )
        )
        # Guard educational prompts like "what is a git repository"
        if has_explicit_repo_target and re.search(
            r"\b(?:what\s+is\s+(?:a|an)|how\s+does\s+(?:a|an)|explain\s+(?:what\s+)?(?:a|an)?)\s+"
            r"(?:git\s+|github\s+)?(?:repo|repository|codebase)\b",
            prose_lower,
        ):
            has_explicit_repo_target = False

        # 7. Inline / pasted code analysis stays local (no GitHub calls)
        if _PASTED_CODE_CUE_RE.search(raw_clean) and not has_explicit_repo_target and not has_targeted_pr:
            sem = (
                SemanticIntent.CODE_DEBUGGING
                if _CODE_DEBUGGING_LEAD_RE.search(prose_only)
                else SemanticIntent.SECURITY_AUDIT
                if any(w in prose_lower for w in ("security", "vulnerab", "audit"))
                else SemanticIntent.CODE_EXPLANATION
                if prose_lower.startswith(("explain", "what does"))
                else SemanticIntent.CODE_DEBUGGING
            )
            return IntentClassificationResult(
                semantic_intent=sem,
                route_intent=UserIntent.ANALYZE_PROVIDED_CODE,
                requires_external_tools=False,
                reason="Analyzing user-provided code/traceback inline.",
            )

        # 8. Educational GitHub concepts ("Explain GitHub OAuth", "What is a pull request?")
        if _EDUCATIONAL_CONCEPT_RE.search(prose_only) and not has_explicit_repo_target and not has_targeted_pr:
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.KNOWLEDGE_QUESTION,
                route_intent=UserIntent.EDUCATIONAL_GITHUB,
                requires_external_tools=False,
                reason="Conceptual question about GitHub/Git workflows.",
            )

        # 9. Code generation, technical questions & debugging (NEVER unlock GitHub tools!)
        if (
            _CODE_GENERATION_LEAD_RE.search(prose_only)
            and not has_explicit_repo_target
            and not has_targeted_pr
            and not has_repo_list_ask
        ):
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.CODE_GENERATION,
                route_intent=UserIntent.GENERAL_CODING,
                requires_external_tools=False,
                reason="User requested code generation.",
            )

        if (
            _TROUBLESHOOTING_QUESTION_RE.search(prose_only) or _CODE_DEBUGGING_LEAD_RE.search(prose_only)
        ) and not has_explicit_repo_target and not has_targeted_pr and not has_repo_list_ask:
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.CODE_DEBUGGING,
                route_intent=UserIntent.GENERAL_CODING,
                requires_external_tools=False,
                reason="Troubleshooting or debugging question without repository target.",
            )

        if (
            _EDUCATIONAL_LEAD_RE.search(prose_only)
            and not has_explicit_repo_target
            and not has_targeted_pr
            and not has_repo_list_ask
        ):
            if any(term in prose_lower for term in ("github", "pull request", "oauth", "webhook", "actions")):
                return IntentClassificationResult(
                    semantic_intent=SemanticIntent.KNOWLEDGE_QUESTION,
                    route_intent=UserIntent.EDUCATIONAL_GITHUB,
                    requires_external_tools=False,
                    reason="Educational GitHub question.",
                )
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.KNOWLEDGE_QUESTION
                if prose_lower.startswith(("explain", "what is", "what are"))
                else SemanticIntent.CODING_QUESTION,
                route_intent=UserIntent.GENERAL_CODING,
                requires_external_tools=False,
                reason="Technical explanation or coding how-to question.",
            )

        # 10. Explicit GitHub PR review / repo list / repository inspection
        if has_repo_list_ask:
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.GITHUB_ACTION,
                route_intent=UserIntent.GITHUB_REPO_LIST,
                requires_external_tools=True,
                reason="User explicitly asked to list their GitHub repositories.",
            )

        if has_targeted_pr:
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.PULL_REQUEST_REVIEW,
                route_intent=UserIntent.GITHUB_PR_OPERATION,
                requires_external_tools=True,
                reason="User explicitly requested pull request analysis.",
            )

        if has_explicit_repo_target:
            sem = (
                SemanticIntent.SECURITY_AUDIT
                if any(w in prose_lower for w in ("security", "vulnerab", "audit"))
                else SemanticIntent.REPOSITORY_INSPECTION
            )
            return IntentClassificationResult(
                semantic_intent=sem,
                route_intent=UserIntent.GITHUB_REPO_INSPECTION,
                requires_external_tools=True,
                reason="User explicitly requested GitHub repository inspection.",
            )

        # 11. Explicit UI-selected repo (`explicit_repo`) or locked repo in GitHub Mode:
        # IMPORTANT: Only apply when the prompt actually requests code/file/security/repo inspection
        # rather than unrelated conversational or general knowledge turns!
        if explicit_repo or (mode == "github" and has_locked_repo):
            if mode == "github" and _GITHUB_MODE_PROJECT_RE.search(prose_only):
                return IntentClassificationResult(
                    semantic_intent=SemanticIntent.REPOSITORY_INSPECTION,
                    route_intent=UserIntent.GITHUB_REPO_INSPECTION,
                    requires_external_tools=True,
                    reason="Explicit project inspection inside GitHub mode.",
                )
            has_repo_followup = any(cue in prose_lower for cue in _LOCKED_REPO_FOLLOWUP_CUES)
            pronoun_repo_followup = bool(
                re.search(r"\b(?:that\s+repo|this\s+repo|that\s+pr|in\s+there|in\s+it)\b", prose_lower)
            )
            if (has_repo_followup or pronoun_repo_followup or explicit_repo) and (
                has_gh_target_cue
                or pronoun_repo_followup
                or any(
                    v in prose_lower
                    for v in ("inspect", "audit", "vulnerabilit", "readme", "entrypoint", "entry point", "commit", "branch", "files", "file")
                )
            ):
                if "pull request" in prose_lower or re.search(r"\bprs?\b", prose_lower):
                    return IntentClassificationResult(
                        semantic_intent=SemanticIntent.PULL_REQUEST_REVIEW,
                        route_intent=UserIntent.GITHUB_PR_OPERATION,
                        requires_external_tools=True,
                        resolved_from_context=True,
                        reason="Contextual PR follow-up against locked GitHub repo.",
                    )
                return IntentClassificationResult(
                    semantic_intent=SemanticIntent.REPOSITORY_INSPECTION,
                    route_intent=UserIntent.GITHUB_REPO_INSPECTION,
                    requires_external_tools=True,
                    resolved_from_context=True,
                    reason="Contextual repo follow-up against selected/locked repository.",
                )

        # 12. Uploaded document analysis (local RAG, zero GitHub calls)
        if document_context:
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.CODE_EXPLANATION,
                route_intent=UserIntent.ANALYZE_PROVIDED_CODE,
                requires_external_tools=False,
                reason="Answering based on attached conversation document.",
            )

        # 13. Ambiguous generic code-review asks with NO pasted code, diff, doc, or repo target
        if _AMBIGUOUS_CODE_REVIEW_RE.search(prose_only) and not has_gh_target_cue:
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.CLARIFICATION_REQUIRED,
                route_intent=UserIntent.GENERAL_CODING,
                requires_external_tools=False,
                needs_clarification=True,
                clarification_message=(
                    "I'd be happy to review your code! Please paste the code snippet, "
                    "attach a file or diff, or name the GitHub repository you'd like me to inspect."
                ),
                reason="Code review requested without code, attachment, or target repository.",
            )

        if "github" in lower or "pull request" in lower:
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.KNOWLEDGE_QUESTION,
                route_intent=UserIntent.EDUCATIONAL_GITHUB,
                requires_external_tools=False,
                reason="General GitHub discussion without repository operation.",
            )

        # 14. Short conversational statements vs default coding chat
        if not any(
            tech in prose_lower
            for tech in (
                "python",
                "javascript",
                "typescript",
                "java",
                "sql",
                "fastapi",
                "react",
                "code",
                "bug",
                "function",
                "class",
                "api",
                "error",
                "server",
                "database",
                "docker",
                "css",
                "html",
                "langchain",
                "llm",
                "agent",
                "multi-agent",
                "framework",
                "architecture",
                "stack",
                "technologies",
                "capabilities",
                "smarter",
                "modify",
                "rag",
                "model",
            )
        ) and len(prose_only.split()) <= 12:
            return IntentClassificationResult(
                semantic_intent=SemanticIntent.GENERAL_CONVERSATION,
                route_intent=UserIntent.CASUAL_CHAT,
                requires_external_tools=False,
                reason="Short general conversational turn.",
            )

        return IntentClassificationResult(
            semantic_intent=SemanticIntent.CODING_QUESTION,
            route_intent=UserIntent.GENERAL_CODING,
            requires_external_tools=False,
            reason="Default technical/coding assistant turn without external tool activation.",
        )

    @classmethod
    def classify(
        cls,
        prompt: str,
        *,
        mode: ChatMode,
        diff_context: str | None = None,
        document_context: str | None = None,
        explicit_repo: str | None = None,
        has_locked_repo: bool = False,
        known_repo_names: set[str] | list[str] | None = None,
        history: list[dict[str, str]] | None = None,
    ) -> UserIntent:
        return cls.analyze(
            prompt,
            mode=mode,
            diff_context=diff_context,
            document_context=document_context,
            explicit_repo=explicit_repo,
            has_locked_repo=has_locked_repo,
            known_repo_names=known_repo_names,
            history=history,
        ).route_intent


@dataclass(frozen=True)
class GitHubGuardDecision:
    mode: ChatMode
    intent: UserIntent
    is_github_intent: bool
    use_github_orchestrator: bool
    allow_github_tools: bool
    allowed_tools: frozenset[str]
    persist_repo_context: bool
    auth_verified: bool
    auth_status: str
    denial_reason: str | None = None


class GitHubToolGuard:
    """
    Authoritative server-side policy guard controlling whether a chat turn may access
    GitHub orchestration and precisely which subset of read-only GitHub tools are permitted.
    """

    @staticmethod
    def scoped_tools_for_intent(intent: UserIntent, mode: ChatMode) -> frozenset[str]:
        if intent == UserIntent.GITHUB_REPO_LIST:
            return REPO_LIST_SCOPED_TOOLS
        if intent == UserIntent.GITHUB_PR_OPERATION:
            return PR_SCOPED_TOOLS if mode == "normal" else ALL_GITHUB_TOOLS
        if intent == UserIntent.GITHUB_REPO_INSPECTION:
            return REPO_INSPECTION_SCOPED_TOOLS if mode == "normal" else ALL_GITHUB_TOOLS
        return frozenset()

    @classmethod
    def authorize(
        cls,
        *,
        db: Session | None,
        user: UserRecord | None,
        mode: ChatMode,
        intent: UserIntent,
        prompt: str = "",
        explicit_repo: str | None = None,
    ) -> GitHubGuardDecision:
        github_intents = {
            UserIntent.GITHUB_REPO_LIST,
            UserIntent.GITHUB_PR_OPERATION,
            UserIntent.GITHUB_REPO_INSPECTION,
        }
        is_gh_intent = intent in github_intents

        # Non-GitHub intents NEVER unlock GitHub orchestration or tools in Normal Mode.
        # In GitHub Mode, ordinary coding/educational questions do not force GitHub inspection either.
        if not is_gh_intent:
            return GitHubGuardDecision(
                mode=mode,
                intent=intent,
                is_github_intent=False,
                use_github_orchestrator=False,
                allow_github_tools=False,
                allowed_tools=frozenset(),
                persist_repo_context=False,
                auth_verified=False,
                auth_status="not_required",
                denial_reason="GitHub tools are disabled for non-GitHub requests.",
            )

        # Verify GitHub authorization independently on the server for every GitHub operation
        resolved_auth: ResolvedGitHubAuth | None = (
            resolve_user_github_context(db, user) if db is not None else None
        )
        auth_connected = bool(user is not None and resolved_auth and resolved_auth.connected)
        auth_status = resolved_auth.connection_status if resolved_auth else "not_connected"

        # Determine whether request explicitly names a public repository URL/slug
        has_explicit_slug = bool(explicit_repo or extract_explicit_repo_slug(prompt))

        if mode == "normal":
            # In Normal Mode, explicit GitHub operations execute only through narrowly
            # scoped tools after independent authorization, without changing conversation mode.
            if not auth_connected:
                return GitHubGuardDecision(
                    mode=mode,
                    intent=intent,
                    is_github_intent=True,
                    use_github_orchestrator=True,
                    allow_github_tools=False,
                    allowed_tools=frozenset(),
                    persist_repo_context=False,
                    auth_verified=False,
                    auth_status=auth_status,
                    denial_reason="GitHub authentication is required before executing GitHub tools in Normal Mode.",
                )

            scoped = cls.scoped_tools_for_intent(intent, mode="normal")
            return GitHubGuardDecision(
                mode=mode,
                intent=intent,
                is_github_intent=True,
                use_github_orchestrator=True,
                allow_github_tools=True,
                allowed_tools=scoped,
                persist_repo_context=False,
                auth_verified=True,
                auth_status=auth_status,
            )

        # Explicit GitHub Mode
        if auth_connected or has_explicit_slug:
            return GitHubGuardDecision(
                mode="github",
                intent=intent,
                is_github_intent=True,
                use_github_orchestrator=True,
                allow_github_tools=True,
                allowed_tools=cls.scoped_tools_for_intent(intent, mode="github"),
                persist_repo_context=True,
                auth_verified=auth_connected,
                auth_status=auth_status,
            )

        # GitHub Mode enabled + GitHub intent, but user hasn't connected GitHub yet:
        # route into orchestrator solely to emit connect-GitHub guidance with ALL tools blocked.
        return GitHubGuardDecision(
            mode="github",
            intent=intent,
            is_github_intent=True,
            use_github_orchestrator=True,
            allow_github_tools=False,
            allowed_tools=frozenset(),
            persist_repo_context=True,
            auth_verified=False,
            auth_status=auth_status,
            denial_reason="GitHub account is not connected.",
        )


class ProgressMessageManager:
    """Produces mode-accurate status/progress messages matching the active execution path."""

    GITHUB_STATUS_KEYWORDS: tuple[str, ...] = (
        "github",
        "repository",
        "repositories",
        "pull request",
        "pr #",
    )

    @staticmethod
    def status_event(stage: str, detail: str) -> dict[str, str]:
        return {"stage": stage, "detail": detail}

    @classmethod
    def initial_normal_status(
        cls,
        intent: UserIntent,
        *,
        has_diff: bool = False,
        has_docs: bool = False,
    ) -> dict[str, str]:
        if has_diff or intent == UserIntent.ANALYZE_PROVIDED_CODE:
            return cls.status_event("analyzing", "Reviewing the provided code...")
        if has_docs:
            return cls.status_event("analyzing", "Analyzing attached documents...")
        if intent == UserIntent.GENERAL_CODING:
            return cls.status_event("analyzing", "Analyzing your question...")
        return cls.status_event("thinking", "Thinking...")

    @classmethod
    def initial_github_planning_status(cls, intent: UserIntent) -> dict[str, str]:
        if intent == UserIntent.GITHUB_PR_OPERATION:
            return cls.status_event("analyzing", "Planning pull request inspection...")
        if intent == UserIntent.GITHUB_REPO_LIST:
            return cls.status_event("discovering", "Discovering repositories...")
        return cls.status_event("analyzing", "Opening repository…")

    @classmethod
    def for_github_tool(cls, tool_name: str, detail: str) -> dict[str, str]:
        stage_map = {
            "get_user_repositories": "discovering",
            "search_repositories": "discovering",
            "explore_repository_overview": "exploring",
            "get_repository_tree": "exploring",
            "run_security_and_quality_agents": "agents",
        }
        stage = stage_map.get(tool_name, "fetching")
        return cls.status_event(stage, detail)


@dataclass(frozen=True)
class ToolRoutePlan:
    mode: ChatMode
    intent: UserIntent
    guard: GitHubGuardDecision
    initial_status: dict[str, str]
    semantic_intent: SemanticIntent = SemanticIntent.GENERAL_CONVERSATION
    classification: IntentClassificationResult | None = None
    tool_check: ToolRequirementCheck | None = None
    clarification_message: str | None = None

    @property
    def use_github_orchestrator(self) -> bool:
        return self.guard.use_github_orchestrator

    @property
    def allow_github_tools(self) -> bool:
        return self.guard.allow_github_tools

    @property
    def allowed_tools(self) -> frozenset[str]:
        return self.guard.allowed_tools

    @property
    def persist_repo_context(self) -> bool:
        return self.guard.persist_repo_context


class ToolRequirementValidator:
    """
    Phase 3 / Rule 3 pre-execution justification check verifying that external
    tools are genuinely required before unlocking GitHub APIs or agent pipelines.
    """

    @staticmethod
    def validate(classification: IntentClassificationResult) -> ToolRequirementCheck:
        github_route_intents = {
            UserIntent.GITHUB_REPO_LIST,
            UserIntent.GITHUB_PR_OPERATION,
            UserIntent.GITHUB_REPO_INSPECTION,
        }
        requires_external = (
            classification.requires_external_tools
            and classification.route_intent in github_route_intents
            and not classification.needs_clarification
        )
        return ToolRequirementCheck(
            actual_goal=classification.reason or classification.semantic_intent.value,
            requires_external_info=requires_external,
            tool_necessary=requires_external,
            serves_request_directly=requires_external,
            approved=requires_external,
            reason=(
                "External GitHub tools justified by explicit repository/PR intent."
                if requires_external
                else f"Tools withheld for {classification.semantic_intent.value}: conversational/local response suffices."
            ),
        )


class ToolExecutionRouter:
    """Unified router resolving mode, prompt intent, GitHub authorization, and initial progress."""

    @staticmethod
    def _collect_known_repo_names(db: Session | None, user: UserRecord | None) -> list[str]:
        if db is None or user is None:
            return []
        names: list[str] = []
        try:
            from code_review.db.models import ConversationRepositoryContextRecord
            from code_review.github.cache import get_github_cache

            rows = (
                db.query(ConversationRepositoryContextRecord.repository_full_name)
                .filter(ConversationRepositoryContextRecord.user_id == user.id)
                .limit(20)
                .all()
            )
            for (full_name,) in rows:
                if full_name and full_name not in names:
                    names.append(str(full_name))

            cache = get_github_cache()
            user_scope = f"user:{user.id}"
            for cached_key in (
                cache.build_key(user_scope, "list_repos", extra={"limit": 100}),
                cache.build_key(user_scope, "list_repos", extra={"limit": 50}),
                cache.build_key(user_scope, "list_repos", extra={"limit": 20}),
            ):
                cached = cache.get(cached_key)
                if isinstance(cached, list):
                    for item in cached:
                        if isinstance(item, dict) and item.get("full_name"):
                            fn = str(item["full_name"])
                            if fn not in names:
                                names.append(fn)
        except Exception:
            pass
        return names

    @staticmethod
    def plan_chat_request(
        *,
        prompt: str,
        requested_mode: Any = None,
        legacy_github_mode: bool | None = None,
        db: Session | None = None,
        user: UserRecord | None = None,
        diff_context: str | None = None,
        document_context: str | None = None,
        explicit_repo: str | None = None,
        has_locked_repo: bool = False,
        history: list[dict[str, str]] | None = None,
    ) -> ToolRoutePlan:
        mode = ChatModeResolver.resolve(mode=requested_mode, github_mode=legacy_github_mode)
        # In Normal Mode, never treat a prior locked repo context as implicit GitHub intent
        effective_locked_repo = bool(has_locked_repo) if mode == "github" else False
        effective_explicit_repo = explicit_repo if (mode == "github" or explicit_repo) else None
        known_repos = ToolExecutionRouter._collect_known_repo_names(db, user)

        classification = IntentClassifier.analyze(
            prompt,
            mode=mode,
            diff_context=diff_context,
            document_context=document_context,
            explicit_repo=effective_explicit_repo,
            has_locked_repo=effective_locked_repo,
            known_repo_names=known_repos,
            history=history,
        )
        tool_check = ToolRequirementValidator.validate(classification)
        intent = (
            classification.route_intent
            if tool_check.approved
            or classification.route_intent
            not in {
                UserIntent.GITHUB_REPO_LIST,
                UserIntent.GITHUB_PR_OPERATION,
                UserIntent.GITHUB_REPO_INSPECTION,
            }
            else UserIntent.GENERAL_CODING
        )

        guard = GitHubToolGuard.authorize(
            db=db,
            user=user,
            mode=mode,
            intent=intent,
            prompt=prompt,
            explicit_repo=effective_explicit_repo,
        )

        if guard.use_github_orchestrator and guard.allow_github_tools:
            initial_status = ProgressMessageManager.initial_github_planning_status(intent)
        else:
            initial_status = ProgressMessageManager.initial_normal_status(
                intent,
                has_diff=bool(diff_context),
                has_docs=bool(document_context),
            )

        return ToolRoutePlan(
            mode=mode,
            intent=intent,
            guard=guard,
            initial_status=initial_status,
            semantic_intent=classification.semantic_intent,
            classification=classification,
            tool_check=tool_check,
            clarification_message=classification.clarification_message,
        )
