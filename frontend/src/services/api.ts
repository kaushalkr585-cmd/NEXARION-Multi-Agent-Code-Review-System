import type {
  AgentConfig,
  Attachment,
  AuditJob,
  AuditLogEntry,
  ChatMode,
  Conversation,
  ConversationRepoContext,
  ConversationSearchResult,
  FeedbackItem,
  FeedbackListResponse,
  FeedbackStats,
  GitHubPullRequest,
  GitHubRepo,
  GitHubStatus,
  InspectionJob,
  Message,
  OverviewMetrics,
  PullRequest,
  ProviderStatusResponse,
  ProviderTestResponse,
  Review,
  ReviewJobStatus,
  User,
} from "../types";

const TOKEN_KEY = "nexarion_auth_token";

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY);
}

export interface StreamError {
  error_code: string;
  user_message: string;
  retryable: boolean;
}

export function sanitizeErrorMessage(raw: string): string {
  if (!raw) return "Something went wrong while generating your response. Please try again.";
  const lower = raw.toLowerCase();

  if (lower.includes("timeout") || lower.includes("timed out")) {
    return "NEXARION couldn't get a response in time. Please try again.";
  }
  if (lower.includes("rate limit") || lower.includes("429") || lower.includes("too many requests")) {
    return "Too many requests right now. Please wait a moment and try again.";
  }
  if (
    lower.includes("context length") ||
    lower.includes("too large") ||
    lower.includes("maximum context") ||
    lower.includes("413")
  ) {
    return "This request is too large to process. Try shortening it or splitting it into smaller parts.";
  }
  if (
    lower.includes("authentication required") ||
    lower.includes("please sign in") ||
    lower.includes("sign in required") ||
    lower.includes("login required") ||
    lower.includes("session expired")
  ) {
    return "Authentication required. Please sign in or register to proceed.";
  }
  if (
    lower.includes("unauthorized") ||
    lower.includes("401") ||
    lower.includes("403") ||
    lower.includes("forbidden") ||
    lower.includes("api_key") ||
    lower.includes("invalid api key") ||
    lower.includes("couldn't be accessed")
  ) {
    return "The selected model couldn't be accessed. Check your AI configuration.";
  }
  if (
    lower.includes("connection refused") ||
    lower.includes("cannot connect") ||
    lower.includes("failed to connect") ||
    lower.includes("network") ||
    lower.includes("failed to fetch")
  ) {
    return "Couldn't connect to the AI service. Check your connection and retry.";
  }
  if (
    lower.includes("503") ||
    lower.includes("502") ||
    lower.includes("unavailable") ||
    lower.includes("service unavailable") ||
    lower.includes("bad gateway")
  ) {
    return "The AI service is temporarily unavailable. Please try again shortly.";
  }

  if (
    (lower.includes("attachment") || lower.includes("file")) &&
    (lower.includes("not found") || lower.includes("access is denied") || lower.includes("unauthorized"))
  ) {
    return "The attached file could not be found or accessed. Please re-attach the file and try again.";
  }

  if (
    lower.includes("unsupported file") ||
    lower.includes("unsupported attachment") ||
    lower.includes("supported formats include")
  ) {
    return "The attached file type is not supported. Please upload a .pdf, .txt, .diff, .patch, or code file.";
  }

  if (
    lower.includes("could not decode") ||
    lower.includes("binary data detected") ||
    lower.includes("contains no readable text") ||
    lower.includes("scanned or image-only")
  ) {
    return "Could not read the attached file. Ensure it is a valid text or diff file with supported encoding.";
  }

  if (
    lower.includes("model not found") ||
    lower.includes("model isn't configured") ||
    lower.includes("model is not configured") ||
    lower.includes("unknown model") ||
    lower.includes("unsupported ai model") ||
    lower.includes("model does not exist")
  ) {
    return "This model isn't configured correctly. Please check AI Settings.";
  }

  const clean = raw
    .replace(/ai model error with provider ['"][^'"]+['"]:\s*/gi, "")
    .replace(/request to (?:nvidia nim|llm) timed out after [0-9\.]+s/gi, "NEXARION couldn't get a response in time. Please try again.")
    .replace(/nvidia\s*nim/gi, "LLM Service")
    .replace(/nvidia/gi, "LLM")
    .replace(/nemotron/gi, "LLM")
    .replace(/ollama/gi, "Local AI Service");

  return clean.trim() || "Something went wrong while generating your response. Please try again.";
}

async function request<T>(endpoint: string, options: RequestInit = {}): Promise<T> {
  const token = getToken();
  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string>),
  };

  if (token) {
    headers["Authorization"] = `Bearer ${token}`;
  }

  const response = await fetch(endpoint, {
    credentials: "include",
    ...options,
    headers,
  });

  if (!response.ok) {
    let errorDetail = `Request failed: ${response.status} ${response.statusText}`.trim();
    try {
      const errJson = await response.json();
      if (errJson) {
        if (typeof errJson.detail === "object" && errJson.detail?.user_message) {
          errorDetail = errJson.detail.user_message;
        } else if (errJson.detail) {
          errorDetail =
            typeof errJson.detail === "string" ? errJson.detail : JSON.stringify(errJson.detail);
        } else if (errJson.message) {
          errorDetail =
            typeof errJson.message === "string" ? errJson.message : JSON.stringify(errJson.message);
        }
      }
    } catch {
      if (response.status >= 500) {
        errorDetail = "The server is temporarily unavailable or restarting. Please try again in a moment.";
      }
    }
    throw new Error(sanitizeErrorMessage(errorDetail));
  }

  if (response.status === 204) {
    return {} as T;
  }

  return response.json();
}

export async function readSSEStream(
  response: Response,
  callbacks: {
    onInit?: (metadata: {
      id: string;
      title: string;
      mode?: ChatMode;
      user_message_id?: string;
      generation_id?: string;
      assistant_message_id?: string;
      deduplicated?: boolean;
    }) => void;
    onAck?: (data: {
      conversation_id: string;
      mode?: ChatMode;
      user_message_id?: string;
      generation_id?: string;
      assistant_message_id?: string;
      deduplicated?: boolean;
    }) => void;
    onStatus?: (evt: { stage: string; detail: string }) => void;
    onRepoSelect?: (evt: { candidates: GitHubRepo[]; message: string }) => void;
    onRepoMeta?: (evt: { repository: string; branch: string; commit_sha?: string | null }) => void;
    onInspectionJob?: (evt: { job: InspectionJob; deduplicated?: boolean; seq?: number }) => void;
    onHeartbeat?: (evt: { job_id?: string; status?: string; seq?: number; last_seq?: number }) => void;
    onToken?: (token: string) => void;
    onDone?: (data: {
      conversation_id: string;
      message_id: string;
      user_message_id?: string;
      generation_id?: string;
      mode?: ChatMode;
      content: string;
      created_at: string;
      deduplicated?: boolean;
      metrics?: { ttft_ms?: number; total_ms?: number; chunks?: number; retries?: number; fallback_used?: boolean };
    }) => void;
    onError?: (err: StreamError) => void;
    signal?: AbortSignal;
    idleTimeoutMs?: number;
  }
): Promise<void> {
  if (!response.body) {
    throw new Error("Response body is not readable.");
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  let sawTerminalEvent = false;
  let doneHandled = false;
  let errorHandled = false;
  let idleTimedOut = false;
  let idleTimer: ReturnType<typeof setTimeout> | null = null;
  const seenEventIds = new Set<string>();
  const idleMs = callbacks.idleTimeoutMs ?? 45000;

  const clearIdleTimer = () => {
    if (idleTimer !== null) {
      clearTimeout(idleTimer);
      idleTimer = null;
    }
  };

  const resetIdleTimer = () => {
    clearIdleTimer();
    if (idleMs > 0) {
      idleTimer = setTimeout(() => {
        idleTimedOut = true;
        try {
          void reader.cancel("SSE idle timeout");
        } catch {
          // Ignore cancel errors
        }
      }, idleMs);
    }
  };

  const processBlock = (block: string): "continue" | "stop" => {
    if (!block.trim()) return "continue";
    let eventType = "message";
    let eventId = "";
    const dataLines: string[] = [];

    for (const rawLine of block.split(/\r?\n/)) {
      if (!rawLine || rawLine.startsWith(":")) {
        // SSE heartbeat / comment line
        continue;
      }
      if (rawLine.startsWith("id:")) {
        eventId = rawLine.slice(3).trim();
      } else if (rawLine.startsWith("event:")) {
        eventType = rawLine.slice(6).trim();
      } else if (rawLine.startsWith("data:")) {
        dataLines.push(rawLine.slice(5).trimStart());
      }
    }

    if (eventId) {
      if (seenEventIds.has(eventId)) {
        return "continue";
      }
      seenEventIds.add(eventId);
    }

    const dataStr = dataLines.join("\n").trim();
    if (!dataStr) return "continue";

    try {
      const parsed = JSON.parse(dataStr);
      if (eventType === "init" && callbacks.onInit) {
        callbacks.onInit(parsed);
      } else if (eventType === "ack" && callbacks.onAck) {
        callbacks.onAck(parsed);
      } else if (eventType === "status" && callbacks.onStatus) {
        callbacks.onStatus(parsed);
      } else if (eventType === "repo_select" && callbacks.onRepoSelect) {
        callbacks.onRepoSelect(parsed);
      } else if (eventType === "repo_meta" && callbacks.onRepoMeta) {
        callbacks.onRepoMeta(parsed);
      } else if (eventType === "inspection_job" && callbacks.onInspectionJob) {
        callbacks.onInspectionJob(parsed);
      } else if (
        (eventType === "stage_update" ||
          eventType === "section_update" ||
          eventType === "snapshot" ||
          eventType === "job_created" ||
          eventType === "job_resumed" ||
          eventType === "job_cancelled" ||
          eventType === "job_interrupted" ||
          eventType === "job_completed" ||
          eventType === "job_partial" ||
          eventType === "job_failed") &&
        parsed?.job &&
        callbacks.onInspectionJob
      ) {
        callbacks.onInspectionJob(parsed);
        if (
          eventType === "job_completed" ||
          eventType === "job_partial" ||
          eventType === "job_failed" ||
          eventType === "job_cancelled" ||
          eventType === "snapshot"
        ) {
          sawTerminalEvent = true;
        }
      } else if (eventType === "heartbeat" && callbacks.onHeartbeat) {
        callbacks.onHeartbeat(parsed);
      } else if (eventType === "token" && callbacks.onToken) {
        if (!doneHandled && !errorHandled && typeof parsed.chunk === "string" && parsed.chunk.length > 0) {
          callbacks.onToken(parsed.chunk);
        }
      } else if (eventType === "done") {
        sawTerminalEvent = true;
        if (doneHandled) return "stop";
        doneHandled = true;
        if (callbacks.onDone) callbacks.onDone(parsed);
        return "stop";
      } else if (eventType === "error") {
        sawTerminalEvent = true;
        if (errorHandled || doneHandled) return "stop";
        errorHandled = true;
        const friendly: StreamError = {
          error_code: parsed.error_code || "ERROR",
          user_message: sanitizeErrorMessage(parsed.user_message || parsed.detail || ""),
          retryable: parsed.retryable !== false,
        };
        if (callbacks.onError) callbacks.onError(friendly);
        return "stop";
      }
    } catch (e) {
      console.warn("Error parsing SSE data block:", e, dataStr);
    }
    return "continue";
  };

  resetIdleTimer();
  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) {
        const trailing = decoder.decode();
        if (trailing) buffer += trailing;
        if (buffer.trim()) {
          if (processBlock(buffer) === "stop") return;
          buffer = "";
        }
        break;
      }

      resetIdleTimer();
      buffer += decoder.decode(value, { stream: true });

      const blocks = buffer.split(/\r?\n\r?\n/);
      buffer = blocks.pop() || "";

      for (const block of blocks) {
        if (processBlock(block) === "stop") return;
      }
    }

    if (idleTimedOut && !sawTerminalEvent) {
      callbacks.onError?.({
        error_code: "TIMEOUT",
        user_message: "NEXARION couldn't get a response in time. Please try again.",
        retryable: true,
      });
      return;
    }

    if (!sawTerminalEvent && !callbacks.signal?.aborted) {
      callbacks.onError?.({
        error_code: "STREAM_INTERRUPTED",
        user_message: "The connection was interrupted before the response finished. Please try again.",
        retryable: true,
      });
    }
  } catch (err: unknown) {
    if (idleTimedOut && !sawTerminalEvent) {
      callbacks.onError?.({
        error_code: "TIMEOUT",
        user_message: "NEXARION couldn't get a response in time. Please try again.",
        retryable: true,
      });
      return;
    }
    const errorObj = err as { name?: string };
    if (errorObj?.name === "AbortError" || callbacks.signal?.aborted) {
      return;
    }
    throw err;
  } finally {
    clearIdleTimer();
    try {
      reader.releaseLock();
    } catch {
      // ignore if already released
    }
  }
}

export const authApi = {
  async login(email: string, password: string): Promise<{ token: string; user: User }> {
    const res = await request<{ token: string; user: User }>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    });
    if (res.token) setToken(res.token);
    return res;
  },

  async signup(
    name: string,
    email: string,
    password: string
  ): Promise<{ token: string; user: User }> {
    const res = await request<{ token: string; user: User }>("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify({ name, email, password }),
    });
    if (res.token) setToken(res.token);
    return res;
  },

  async changePassword(payload: {
    current_password?: string;
    new_password: string;
  }): Promise<{ token: string; user: User }> {
    const res = await request<{ token: string; user: User }>("/api/auth/change-password", {
      method: "POST",
      body: JSON.stringify(payload),
    });
    if (res.token) setToken(res.token);
    return res;
  },

  async requestPasswordReset(email: string): Promise<{ message: string; delivery_configured?: boolean }> {
    return request<{ message: string; delivery_configured?: boolean }>(
      "/api/auth/password-reset/request",
      {
        method: "POST",
        body: JSON.stringify({ email }),
      }
    );
  },

  async confirmPasswordReset(token: string, new_password: string): Promise<{ message: string }> {
    return request<{ message: string }>("/api/auth/password-reset/confirm", {
      method: "POST",
      body: JSON.stringify({ token, new_password }),
    });
  },

  async revokeOtherSessions(): Promise<{ token: string; user: User }> {
    const res = await request<{ token: string; user: User }>("/api/auth/sessions/revoke-all", {
      method: "POST",
    });
    if (res.token) setToken(res.token);
    return res;
  },

  async reauthWithPassword(password: string): Promise<{ reauth_token: string; expires_in: number }> {
    return request<{ reauth_token: string; expires_in: number }>("/api/auth/reauth/password", {
      method: "POST",
      body: JSON.stringify({ password }),
    });
  },

  async getGoogleAuthUrl(
    origin?: string,
    intent?: "login" | "reauth_delete"
  ): Promise<{ url: string; configured?: boolean }> {
    const params = new URLSearchParams({
      origin: origin || window.location.origin,
    });
    if (intent) params.set("intent", intent);
    return request<{ url: string; configured?: boolean }>(
      `/api/auth/google/url?${params.toString()}`
    );
  },

  async getMe(): Promise<User> {
    return request<User>("/api/users/me");
  },

  async logout(): Promise<void> {
    try {
      await request<void>("/api/auth/logout", { method: "POST" });
    } catch {

    } finally {
      clearToken();
    }
  },
};

export const overviewApi = {
  async getMetrics(): Promise<OverviewMetrics> {
    return request<OverviewMetrics>("/api/overview/metrics");
  },
};

export const conversationApi = {
  async search(
    query: string,
    limit: number = 25,
    options?: { includeArchived?: boolean; signal?: AbortSignal; recent?: boolean }
  ): Promise<ConversationSearchResult[]> {
    const trimmed = query.trim().replace(/\s+/g, " ");
    if (!trimmed && !options?.recent) return [];
    const params = new URLSearchParams({
      q: trimmed,
      limit: String(limit),
      include_archived: String(options?.includeArchived ?? true),
    });
    if (options?.recent) {
      params.set("recent", "true");
    }
    return request<ConversationSearchResult[]>(
      `/api/conversations/search?${params.toString()}`,
      { signal: options?.signal }
    );
  },

  async list(includeArchived: boolean = true): Promise<Conversation[]> {
    const query = includeArchived ? "?include_archived=true" : "";
    return request<Conversation[]>(`/api/conversations${query}`);
  },

  async create(
    title?: string,
    initial_message?: string,
    diff_context?: string,
    provider?: string,
    model?: string,
    attachment_ids?: string[],
    mode?: ChatMode
  ): Promise<Conversation> {
    const effectiveMode: ChatMode = mode ?? "normal";
    return request<Conversation>("/api/conversations", {
      method: "POST",
      body: JSON.stringify({
        title,
        initial_message,
        diff_context,
        provider,
        model,
        attachment_ids: attachment_ids || [],
        mode: effectiveMode,
        github_mode: effectiveMode === "github",
      }),
    });
  },

  async get(id: string): Promise<Conversation> {
    return request<Conversation>(`/api/conversations/${id}`);
  },

  async sendMessage(
    conversationId: string,
    content: string,
    diffContext?: string,
    provider?: string,
    model?: string,
    attachmentIds?: string[],
    mode?: ChatMode
  ): Promise<Conversation> {
    const effectiveMode: ChatMode = mode ?? "normal";
    return request<Conversation>(`/api/conversations/${conversationId}/messages`, {
      method: "POST",
      body: JSON.stringify({
        content,
        diff_context: diffContext,
        provider,
        model,
        attachment_ids: attachmentIds || [],
        mode: effectiveMode,
        github_mode: effectiveMode === "github",
      }),
    });
  },

  async regenerate(
    conversationId: string,
    messageId?: string,
    provider?: string,
    model?: string,
    diffContext?: string,
    mode?: ChatMode
  ): Promise<Conversation> {
    const effectiveMode: ChatMode = mode ?? "normal";
    return request<Conversation>(`/api/conversations/${conversationId}/regenerate`, {
      method: "POST",
      body: JSON.stringify({
        message_id: messageId,
        provider,
        model,
        diff_context: diffContext,
        mode: effectiveMode,
        github_mode: effectiveMode === "github",
      }),
    });
  },

  async streamMessage(
    conversationId: string | null,
    payload: {
      content: string;
      diffContext?: string;
      provider?: string;
      model?: string;
      attachmentIds?: string[];
      mode?: ChatMode;
      githubMode?: boolean;
      githubRepo?: string;
      selectedText?: string;
      selectedMessageId?: string;
      clientRequestId?: string;
    },
    callbacks: {
      onInit?: (metadata: {
        id: string;
        title: string;
        mode?: ChatMode;
        user_message_id?: string;
        generation_id?: string;
        assistant_message_id?: string;
        deduplicated?: boolean;
      }) => void;
      onAck?: (data: {
        conversation_id: string;
        mode?: ChatMode;
        user_message_id?: string;
        generation_id?: string;
        assistant_message_id?: string;
        deduplicated?: boolean;
      }) => void;
      onStatus?: (evt: { stage: string; detail: string }) => void;
      onRepoSelect?: (evt: { candidates: GitHubRepo[]; message: string }) => void;
      onRepoMeta?: (evt: { repository: string; branch: string; commit_sha?: string | null }) => void;
      onInspectionJob?: (evt: { job: InspectionJob; deduplicated?: boolean; seq?: number }) => void;
      onHeartbeat?: (evt: { job_id?: string; status?: string; seq?: number; last_seq?: number }) => void;
      onToken?: (token: string) => void;
      onDone?: (data: {
        conversation_id: string;
        message_id: string;
        user_message_id?: string;
        generation_id?: string;
        mode?: ChatMode;
        content: string;
        created_at: string;
        deduplicated?: boolean;
        metrics?: { ttft_ms?: number; total_ms?: number; chunks?: number };
      }) => void;
      onError?: (err: StreamError) => void;
      signal?: AbortSignal;
    }
  ): Promise<void> {
    const token = getToken();
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const endpoint = conversationId
      ? `/api/conversations/${conversationId}/messages/stream`
      : `/api/conversations/stream`;

    const effectiveMode: ChatMode = payload.mode ?? (payload.githubMode ? "github" : "normal");

    const body = conversationId
      ? JSON.stringify({
          content: payload.content,
          diff_context: payload.diffContext,
          provider: payload.provider,
          model: payload.model,
          attachment_ids: payload.attachmentIds || [],
          mode: effectiveMode,
          github_mode: effectiveMode === "github",
          github_repo: payload.githubRepo || undefined,
          selected_text: payload.selectedText || undefined,
          selected_message_id: payload.selectedMessageId || undefined,
          client_request_id: payload.clientRequestId || undefined,
        })
      : JSON.stringify({
          initial_message: payload.content,
          diff_context: payload.diffContext,
          provider: payload.provider,
          model: payload.model,
          attachment_ids: payload.attachmentIds || [],
          mode: effectiveMode,
          github_mode: effectiveMode === "github",
          github_repo: payload.githubRepo || undefined,
          client_request_id: payload.clientRequestId || undefined,
        });

    const response = await fetch(endpoint, {
      method: "POST",
      headers,
      body,
      signal: callbacks.signal,
    });

    if (!response.ok) {
      let rawError = `Request failed: ${response.status}`;
      try {
        const errJson = await response.json();
        if (errJson) {
          rawError = errJson.detail?.user_message || errJson.detail || errJson.message || rawError;
        }
      } catch {

      }
      const safeError = sanitizeErrorMessage(typeof rawError === "string" ? rawError : JSON.stringify(rawError));
      if (callbacks.onError) {
        callbacks.onError({
          error_code: "HTTP_ERROR",
          user_message: safeError,
          retryable: response.status >= 500,
        });
      }
      return;
    }

    await readSSEStream(response, callbacks);
  },

  async streamRegenerate(
    conversationId: string,
    payload: {
      messageId?: string;
      provider?: string;
      model?: string;
      diffContext?: string;
      mode?: ChatMode;
      githubMode?: boolean;
      githubRepo?: string;
      clientRequestId?: string;
    },
    callbacks: {
      onStatus?: (evt: { stage: string; detail: string }) => void;
      onRepoSelect?: (evt: { candidates: GitHubRepo[]; message: string }) => void;
      onRepoMeta?: (evt: { repository: string; branch: string; commit_sha?: string | null }) => void;
      onInspectionJob?: (evt: { job: InspectionJob; deduplicated?: boolean; seq?: number }) => void;
      onHeartbeat?: (evt: { job_id?: string; status?: string; seq?: number; last_seq?: number }) => void;
      onToken?: (token: string) => void;
      onDone?: (data: {
        conversation_id: string;
        message_id: string;
        generation_id?: string;
        mode?: ChatMode;
        content: string;
        created_at: string;
        deduplicated?: boolean;
        metrics?: { ttft_ms?: number; total_ms?: number; chunks?: number };
      }) => void;
      onError?: (err: StreamError) => void;
      signal?: AbortSignal;
    }
  ): Promise<void> {
    const token = getToken();
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const effectiveMode: ChatMode = payload.mode ?? (payload.githubMode ? "github" : "normal");

    const response = await fetch(`/api/conversations/${conversationId}/regenerate/stream`, {
      method: "POST",
      headers,
      body: JSON.stringify({
        message_id: payload.messageId,
        provider: payload.provider,
        model: payload.model,
        diff_context: payload.diffContext,
        mode: effectiveMode,
        github_mode: effectiveMode === "github",
        github_repo: payload.githubRepo || undefined,
        client_request_id: payload.clientRequestId || undefined,
      }),
      signal: callbacks.signal,
    });

    if (!response.ok) {
      let rawError = `Regenerate failed: ${response.status}`;
      try {
        const errJson = await response.json();
        if (errJson) {
          rawError = errJson.detail?.user_message || errJson.detail || errJson.message || rawError;
        }
      } catch {

      }
      const safeError = sanitizeErrorMessage(typeof rawError === "string" ? rawError : JSON.stringify(rawError));
      if (callbacks.onError) {
        callbacks.onError({
          error_code: "HTTP_ERROR",
          user_message: safeError,
          retryable: response.status >= 500,
        });
      }
      return;
    }

    await readSSEStream(response, callbacks);
  },

  async editMessage(
    conversationId: string,
    messageId: string,
    payload: {
      content: string;
      diffContext?: string;
      provider?: string;
      model?: string;
      attachmentIds?: string[];
      mode?: ChatMode;
      githubMode?: boolean;
    }
  ): Promise<Conversation> {
    const effectiveMode: ChatMode = payload.mode ?? (payload.githubMode ? "github" : "normal");
    return request<Conversation>(
      `/api/conversations/${conversationId}/messages/${messageId}/edit`,
      {
        method: "POST",
        body: JSON.stringify({
          content: payload.content,
          diff_context: payload.diffContext,
          provider: payload.provider,
          model: payload.model,
          attachment_ids: payload.attachmentIds || [],
          mode: effectiveMode,
          github_mode: effectiveMode === "github",
        }),
      }
    );
  },

  async streamEditMessage(
    conversationId: string,
    messageId: string,
    payload: {
      content: string;
      diffContext?: string;
      provider?: string;
      model?: string;
      attachmentIds?: string[];
      mode?: ChatMode;
      githubMode?: boolean;
      githubRepo?: string;
      clientRequestId?: string;
    },
    callbacks: {
      onInit?: (metadata: {
        id: string;
        title: string;
        mode?: ChatMode;
        user_message_id?: string;
        generation_id?: string;
        assistant_message_id?: string;
        deduplicated?: boolean;
      }) => void;
      onAck?: (data: {
        conversation_id: string;
        mode?: ChatMode;
        user_message_id?: string;
        generation_id?: string;
        assistant_message_id?: string;
        deduplicated?: boolean;
      }) => void;
      onStatus?: (evt: { stage: string; detail: string }) => void;
      onRepoSelect?: (evt: { candidates: GitHubRepo[]; message: string }) => void;
      onRepoMeta?: (evt: { repository: string; branch: string; commit_sha?: string | null }) => void;
      onInspectionJob?: (evt: { job: InspectionJob; deduplicated?: boolean; seq?: number }) => void;
      onHeartbeat?: (evt: { job_id?: string; status?: string; seq?: number; last_seq?: number }) => void;
      onToken?: (token: string) => void;
      onDone?: (data: {
        conversation_id: string;
        message_id: string;
        user_message_id?: string;
        generation_id?: string;
        mode?: ChatMode;
        content: string;
        created_at: string;
        deduplicated?: boolean;
        metrics?: { ttft_ms?: number; total_ms?: number; chunks?: number };
      }) => void;
      onError?: (err: StreamError) => void;
      onSaved?: () => void;
      signal?: AbortSignal;
    }
  ): Promise<void> {
    const token = getToken();
    const headers: Record<string, string> = {
      "Content-Type": "application/json",
    };
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const effectiveMode: ChatMode = payload.mode ?? (payload.githubMode ? "github" : "normal");

    const response = await fetch(
      `/api/conversations/${conversationId}/messages/${messageId}/edit/stream`,
      {
        method: "POST",
        headers,
        body: JSON.stringify({
          content: payload.content,
          diff_context: payload.diffContext,
          provider: payload.provider,
          model: payload.model,
          attachment_ids: payload.attachmentIds || [],
          mode: effectiveMode,
          github_mode: effectiveMode === "github",
          github_repo: payload.githubRepo || undefined,
          client_request_id: payload.clientRequestId || undefined,
        }),
        signal: callbacks.signal,
      }
    );

    if (!response.ok) {
      let rawError = `Edit request failed: ${response.status}`;
      try {
        const errJson = await response.json();
        if (errJson) {
          rawError =
            errJson.detail?.user_message ||
            errJson.detail ||
            errJson.message ||
            rawError;
        }
      } catch {

      }
      const safeError = sanitizeErrorMessage(
        typeof rawError === "string" ? rawError : JSON.stringify(rawError)
      );
      if (callbacks.onError) {
        callbacks.onError({
          error_code: "HTTP_ERROR",
          user_message: safeError,
          retryable: response.status >= 500,
        });
      }
      throw new Error(safeError);
    }

    if (callbacks.onSaved) {
      callbacks.onSaved();
    }

    await readSSEStream(response, callbacks);
  },

  async setFeedback(
    conversationId: string,
    messageId: string,
    feedback: "helpful" | "unhelpful" | null
  ): Promise<Message> {
    return request<Message>(`/api/conversations/${conversationId}/messages/${messageId}/feedback`, {
      method: "POST",
      body: JSON.stringify({ feedback }),
    });
  },

  async update(
    id: string,
    payload: {
      title?: string;
      mode?: ChatMode;
      is_pinned?: boolean;
      is_archived?: boolean;
      is_shared?: boolean;
      section_name?: string | null;
    }
  ): Promise<Conversation> {
    return request<Conversation>(`/api/conversations/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    });
  },

  async share(id: string): Promise<Conversation> {
    return this.update(id, { is_shared: true });
  },

  async delete(id: string): Promise<void> {
    await request<void>(`/api/conversations/${id}`, { method: "DELETE" });
  },

  async clearAll(): Promise<void> {
    await request<void>("/api/conversations", { method: "DELETE" });
  },
};

export function triggerBlobDownload(blobOrFile: Blob | File, filename: string): void {
  const url = window.URL.createObjectURL(blobOrFile);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  document.body.removeChild(a);
  setTimeout(() => {
    window.URL.revokeObjectURL(url);
  }, 1000);
}

export const attachmentApi = {
  async upload(file: File, conversationId?: string): Promise<Attachment> {
    const token = getToken();
    const formData = new FormData();
    formData.append("file", file);
    if (conversationId) {
      formData.append("conversation_id", conversationId);
    }

    const headers: Record<string, string> = {};
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const endpoint = conversationId
      ? `/api/conversations/${conversationId}/attachments/upload`
      : `/api/conversations/attachments/upload`;

    const response = await fetch(endpoint, {
      method: "POST",
      headers,
      body: formData,
      credentials: "include",
    });

    if (!response.ok) {
      let rawError = `Upload failed: ${response.statusText}`;
      try {
        const errJson = await response.json();
        if (errJson?.detail) {
          rawError = typeof errJson.detail === "string" ? errJson.detail : JSON.stringify(errJson.detail);
        }
      } catch {

      }
      throw new Error(rawError);
    }

    return response.json();
  },

  async delete(attachmentId: string): Promise<void> {
    await request<void>(`/api/conversations/attachments/${attachmentId}`, {
      method: "DELETE",
    });
  },

  async download(attachmentId: string, filename?: string): Promise<void> {
    const token = getToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }

    const response = await fetch(
      `/api/conversations/attachments/${attachmentId}/download`,
      {
        headers,
        credentials: "include",
      }
    );

    if (!response.ok) {
      throw new Error(`Download failed: ${response.status}`);
    }

    const blob = await response.blob();
    const cd = response.headers.get("content-disposition");
    let resolvedFilename = filename;
    if (!resolvedFilename && cd) {
      const match = /filename\*?=['"]?(?:UTF-8'')?([^"';]+)['"]?/i.exec(cd);
      if (match && match[1]) {
        resolvedFilename = decodeURIComponent(match[1]);
      }
    }

    triggerBlobDownload(blob, resolvedFilename || "attachment");
  },

  async downloadAttachment(att: Attachment): Promise<void> {
    const filename = att.filename || "attachment";

    // 1. If it's a client-side synthetic ID (inline-diff-* or temp-att-*)
    const isSynthetic = !att.id || att.id.startsWith("inline-") || att.id.startsWith("temp-");

    if (isSynthetic) {
      if (att.file) {
        triggerBlobDownload(att.file, filename);
        return;
      }
      if (att.content !== undefined && att.content !== null) {
        const mime =
          att.mime_type ||
          (att.file_type === "diff"
            ? "text/x-diff;charset=utf-8"
            : "text/plain;charset=utf-8");
        const blob = new Blob([att.content], { type: mime });
        triggerBlobDownload(blob, filename);
        return;
      }
    }

    if (att.id && !att.id.startsWith("inline-") && !att.id.startsWith("temp-")) {
      try {
        await this.download(att.id, filename);
        return;
      } catch (err) {
        console.warn("Backend attachment download failed, attempting fallback:", err);
      }
    }

    if (att.file) {
      triggerBlobDownload(att.file, filename);
      return;
    }

    if (att.content !== undefined && att.content !== null) {
      const mime =
        att.mime_type ||
        (att.file_type === "diff"
          ? "text/x-diff;charset=utf-8"
          : "text/plain;charset=utf-8");
      const blob = new Blob([att.content], { type: mime });
      triggerBlobDownload(blob, filename);
      return;
    }

    if (att.id && !att.id.startsWith("inline-") && !att.id.startsWith("temp-")) {
      const res = await this.getContent(att.id);
      if (res && res.content !== undefined && res.content !== null) {
        const mime =
          res.mime_type ||
          (att.file_type === "diff"
            ? "text/x-diff;charset=utf-8"
            : "text/plain;charset=utf-8");
        const blob = new Blob([res.content], { type: mime });
        triggerBlobDownload(blob, filename);
        return;
      }
    }

    throw new Error("Unable to download attachment: file data is unavailable.");
  },

  async getContent(attachmentId: string): Promise<{
    id: string;
    filename: string;
    file_type: string;
    mime_type: string;
    file_size: number;
    content: string;
    page_count: number;
  }> {
    return request(`/api/conversations/attachments/${attachmentId}/content`);
  },
};

export const reviewApi = {
  async list(): Promise<Review[]> {
    return request<Review[]>("/api/reviews");
  },

  async get(id: string): Promise<Review> {
    return request<Review>(`/api/reviews/${id}`);
  },

  async updateFindingVerification(
    reviewId: string,
    findingId: string,
    verification_status: "unreviewed" | "true_positive" | "false_positive" | "duplicate"
  ): Promise<Review> {
    return request<Review>(`/api/reviews/${reviewId}/findings/${findingId}`, {
      method: "PATCH",
      body: JSON.stringify({ verification_status }),
    });
  },

  async verifyFindings(reviewId: string): Promise<Review> {
    return request<Review>(`/api/reviews/${reviewId}/verify`, {
      method: "POST",
    });
  },

  async createReview(payload: {
    diff_text: string;
    title?: string;
    repository_name?: string;
    pr_identifier?: string;
    provider?: string;
    include_llm?: boolean;
    agents?: string[];
  }): Promise<Review> {
    return request<Review>("/api/reviews", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async delete(id: string): Promise<void> {
    await request<void>(`/api/reviews/${id}`, { method: "DELETE" });
  },

  async clearAll(): Promise<void> {
    await request<void>("/api/reviews", { method: "DELETE" });
  },
};

export const prApi = {
  async list(status?: string): Promise<PullRequest[]> {
    const url = status ? `/api/pull-requests?status=${status}` : "/api/pull-requests";
    return request<PullRequest[]>(url);
  },

  async get(id: string): Promise<PullRequest> {
    return request<PullRequest>(`/api/pull-requests/${id}`);
  },
};

export const agentApi = {
  async list(): Promise<AgentConfig[]> {
    return request<AgentConfig[]>("/api/agents");
  },

  async toggleAgent(agentId: string, isEnabled: boolean): Promise<AgentConfig> {
    return request<AgentConfig>(`/api/agents/${agentId}`, {
      method: "PUT",
      body: JSON.stringify({ is_enabled: isEnabled }),
    });
  },
};

export const providerApi = {
  async getStatus(): Promise<ProviderStatusResponse> {
    return request<ProviderStatusResponse>("/api/providers/status");
  },

  async testProvider(
    provider: string,
    model?: string,
    apiKey?: string
  ): Promise<ProviderTestResponse> {
    return request<ProviderTestResponse>("/api/providers/test", {
      method: "POST",
      body: JSON.stringify({ provider, model, api_key: apiKey }),
    });
  },
};

export const userApi = {
  async updateProfile(updates: Partial<User>): Promise<User> {
    return request<User>("/api/users/me", {
      method: "PUT",
      body: JSON.stringify(updates),
    });
  },

  async uploadAvatar(file: File): Promise<User> {
    const validTypes = ["image/png", "image/jpeg", "image/webp"];
    if (!validTypes.includes(file.type)) {
      throw new Error("Please select a valid PNG, JPEG, or WebP image.");
    }
    if (file.size > 5 * 1024 * 1024) {
      throw new Error("File size must not exceed 5MB.");
    }

    const token = getToken();
    const formData = new FormData();
    formData.append("file", file);

    const headers: Record<string, string> = {};
    if (token) headers["Authorization"] = `Bearer ${token}`;

    const res = await fetch("/api/users/me/avatar", {
      method: "POST",
      headers,
      body: formData,
    });

    if (!res.ok) {
      let msg = `Avatar upload failed (${res.status})`;
      try {
        const data = await res.json();
        if (data && data.detail) {
          msg = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
        }
      } catch {

      }
      throw new Error(msg);
    }
    return res.json();
  },

  async deleteAccount(payload: {
    confirmation_text: string;
    password?: string;
    reauth_token?: string;
    github_pat?: string;
  }): Promise<{ status: string; message: string }> {
    const res = await request<{ status: string; message: string }>("/api/users/me", {
      method: "DELETE",
      body: JSON.stringify(payload),
    });
    clearToken();
    return res;
  },
};

export const githubApi = {
  async getStatus(): Promise<GitHubStatus> {
    return request<GitHubStatus>("/api/github/status");
  },

  async getAuthUrl(origin?: string): Promise<{ url: string; configured?: boolean; message?: string }> {
    const query = origin ? `?origin=${encodeURIComponent(origin)}` : "";
    return request<{ url: string; configured?: boolean; message?: string }>(`/api/github/auth-url${query}`);
  },

  async getReauthUrl(origin?: string): Promise<{ url: string; configured?: boolean; message?: string }> {
    const query = origin ? `?origin=${encodeURIComponent(origin)}` : "";
    return request<{ url: string; configured?: boolean; message?: string }>(
      `/api/github/reauth-url${query}`
    );
  },

  async getAppInstallUrl(origin?: string): Promise<{ url: string; configured: boolean; message?: string }> {
    const query = origin ? `?origin=${encodeURIComponent(origin)}` : "";
    return request<{ url: string; configured: boolean; message?: string }>(
      `/api/github/app/install-url${query}`
    );
  },

  async getConversationRepo(conversationId: string): Promise<ConversationRepoContext | null> {
    return request<ConversationRepoContext | null>(`/api/github/context/${conversationId}`);
  },

  async setConversationRepo(
    conversationId: string,
    payload: {
      repository_full_name: string;
      repository_id?: string | null;
      default_branch?: string;
      selected_branch?: string;
    }
  ): Promise<ConversationRepoContext> {
    return request<ConversationRepoContext>(`/api/github/context/${conversationId}`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async connect(token: string): Promise<GitHubStatus> {
    return request<GitHubStatus>("/api/github/connect", {
      method: "POST",
      body: JSON.stringify({ token }),
    });
  },

  async disconnect(): Promise<GitHubStatus> {
    return request<GitHubStatus>("/api/github/disconnect", {
      method: "POST",
    });
  },

  async listRepos(): Promise<GitHubRepo[]> {
    return request<GitHubRepo[]>("/api/github/repos");
  },

  async listPulls(owner: string, repo: string): Promise<GitHubPullRequest[]> {
    return request<GitHubPullRequest[]>(`/api/github/repos/${owner}/${repo}/pulls`);
  },

  async getDiff(
    owner: string,
    repo: string,
    number: number
  ): Promise<{ diff: string; title: string; number: number; additions: number; deletions: number }> {
    return request<{
      diff: string;
      title: string;
      number: number;
      additions: number;
      deletions: number;
    }>(`/api/github/repos/${owner}/${repo}/pulls/${number}/diff`);
  },

  async reviewPullRequest(
    owner: string,
    repo: string,
    number: number,
    postToGithub: boolean = false
  ): Promise<{ job_id: string; diff: string; title: string }> {
    const query = postToGithub ? "?post_to_github=true" : "";
    return request<{ job_id: string; diff: string; title: string }>(
      `/api/github/repos/${owner}/${repo}/pulls/${number}/review${query}`,
      { method: "POST" }
    );
  },

  async getReviewJob(jobId: string): Promise<ReviewJobStatus> {
    return request<ReviewJobStatus>(`/api/github/review-jobs/${jobId}`);
  },

  async postReview(
    owner: string,
    repo: string,
    number: number,
    payload: { review_id?: string; commit_sha?: string; event?: string } = {}
  ): Promise<{
    status: string;
    github_review_id?: number;
    review_url?: string;
    total_findings: number;
    inline_comments_posted: number;
    verdict: string;
  }> {
    return request(`/api/github/repos/${owner}/${repo}/pulls/${number}/post-review`, {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },
};

export const feedbackApi = {
  async submitFeedback(payload: {
    category: string;
    details?: string;
    conversation_id?: string;
    message_id?: string;
    reported_response?: string;
  }): Promise<FeedbackItem> {
    return request<FeedbackItem>("/api/feedback", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async listFeedback(params: {
    page?: number;
    limit?: number;
    status?: string;
    category?: string;
    email_status?: string;
    search?: string;
  } = {}): Promise<FeedbackListResponse> {
    const searchParams = new URLSearchParams();
    if (params.page) searchParams.append("page", String(params.page));
    if (params.limit) searchParams.append("limit", String(params.limit));
    if (params.status && params.status !== "all") searchParams.append("status", params.status);
    if (params.category && params.category !== "all") searchParams.append("category", params.category);
    if (params.email_status && params.email_status !== "all") searchParams.append("email_status", params.email_status);
    if (params.search?.trim()) searchParams.append("search", params.search.trim());

    const qs = searchParams.toString();
    return request<FeedbackListResponse>(`/api/admin/feedback${qs ? `?${qs}` : ""}`);
  },

  async getStats(): Promise<FeedbackStats> {
    return request<FeedbackStats>("/api/admin/feedback/stats");
  },

  async getFeedback(id: string): Promise<FeedbackItem> {
    return request<FeedbackItem>(`/api/admin/feedback/${id}`);
  },

  async updateStatus(
    id: string,
    status: "new" | "reviewing" | "resolved"
  ): Promise<FeedbackItem> {
    return request<FeedbackItem>(`/api/admin/feedback/${id}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    });
  },
};

export const inspectionApi = {
  async createJob(payload: {
    conversation_id: string;
    repository?: string;
    owner?: string;
    repo?: string;
    branch?: string;
    prompt?: string;
    mode?: ChatMode;
    provider?: string;
    model?: string;
    message_id?: string;
  }): Promise<{ job: InspectionJob; deduplicated: boolean }> {
    return request<{ job: InspectionJob; deduplicated: boolean }>("/api/inspections/jobs", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async getJob(jobId: string): Promise<{ job: InspectionJob }> {
    return request<{ job: InspectionJob }>(`/api/inspections/jobs/${jobId}`);
  },

  async listConversationJobs(conversationId: string): Promise<{ jobs: InspectionJob[] }> {
    return request<{ jobs: InspectionJob[] }>(`/api/inspections/conversations/${conversationId}/jobs`);
  },

  async resumeJob(jobId: string): Promise<{ job: InspectionJob }> {
    return request<{ job: InspectionJob }>(`/api/inspections/jobs/${jobId}/resume`, {
      method: "POST",
    });
  },

  async retryFailed(jobId: string): Promise<{ job: InspectionJob }> {
    return request<{ job: InspectionJob }>(`/api/inspections/jobs/${jobId}/retry-failed`, {
      method: "POST",
    });
  },

  async cancelJob(jobId: string): Promise<{ job: InspectionJob }> {
    return request<{ job: InspectionJob }>(`/api/inspections/jobs/${jobId}/cancel`, {
      method: "POST",
    });
  },

  async streamJobEvents(
    jobId: string,
    afterSeq: number,
    callbacks: {
      onInspectionJob?: (evt: { job: InspectionJob; seq?: number }) => void;
      onHeartbeat?: (evt: { job_id?: string; status?: string; last_seq?: number }) => void;
      onError?: (err: StreamError) => void;
      signal?: AbortSignal;
      idleTimeoutMs?: number;
    }
  ): Promise<void> {
    const token = getToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    }
    const response = await fetch(
      `/api/inspections/jobs/${jobId}/events?after_seq=${Math.max(0, afterSeq)}`,
      {
        method: "GET",
        headers,
        signal: callbacks.signal,
      }
    );
    if (!response.ok) {
      callbacks.onError?.({
        error_code: "HTTP_ERROR",
        user_message: `Failed to reconnect to inspection stream (${response.status}).`,
        retryable: response.status >= 500,
      });
      return;
    }
    await readSSEStream(response, {
      onInspectionJob: callbacks.onInspectionJob,
      onHeartbeat: callbacks.onHeartbeat,
      onError: callbacks.onError,
      signal: callbacks.signal,
      idleTimeoutMs: callbacks.idleTimeoutMs ?? 45000,
    });
  },
};

export const auditApi = {
  async triggerAudit(
    owner: string,
    repo: string,
    options: {
      branch?: string;
      target_url?: string | null;
      run_build?: boolean;
      run_lighthouse?: boolean;
      check_online_osv?: boolean;
      form_factor?: "desktop" | "mobile";
      use_archive_snapshot?: boolean;
    } = {}
  ): Promise<{ audit_id: string; job: AuditJob }> {
    return request<{ audit_id: string; job: AuditJob }>(
      `/api/v1/repositories/${encodeURIComponent(owner)}/${encodeURIComponent(repo)}/audit`,
      {
        method: "POST",
        body: JSON.stringify(options),
      }
    );
  },

  async listAudits(repository?: string, limit = 20): Promise<{ items: AuditJob[] }> {
    const params = new URLSearchParams({ limit: String(limit) });
    if (repository) params.set("repository", repository);
    return request<{ items: AuditJob[] }>(`/api/v1/audits?${params.toString()}`);
  },

  async getAuditStatus(auditId: string): Promise<{ audit_id: string; job: AuditJob }> {
    return request<{ audit_id: string; job: AuditJob }>(`/api/v1/audits/${encodeURIComponent(auditId)}/status`);
  },

  async getAuditReport(auditId: string): Promise<{ audit_id: string; status: string; job: AuditJob }> {
    return request<{ audit_id: string; status: string; job: AuditJob }>(
      `/api/v1/audits/${encodeURIComponent(auditId)}/report`
    );
  },

  async getAuditMarkdownReport(auditId: string): Promise<string> {
    const token = getToken();
    const headers: Record<string, string> = {};
    if (token) headers["Authorization"] = `Bearer ${token}`;
    const res = await fetch(`/api/v1/audits/${encodeURIComponent(auditId)}/report?format=markdown`, {
      credentials: "include",
      headers,
    });
    if (!res.ok) throw new Error(`Failed exporting Markdown report (${res.status})`);
    return res.text();
  },

  async getAuditLogs(auditId: string, afterSeq = 0): Promise<{ audit_id: string; status: string; logs: AuditLogEntry[] }> {
    return request<{ audit_id: string; status: string; logs: AuditLogEntry[] }>(
      `/api/v1/audits/${encodeURIComponent(auditId)}/logs?after_seq=${Math.max(0, afterSeq)}`
    );
  },

  async cancelAudit(auditId: string): Promise<{ audit_id: string; job: AuditJob }> {
    return request<{ audit_id: string; job: AuditJob }>(
      `/api/v1/audits/${encodeURIComponent(auditId)}/cancel`,
      { method: "POST" }
    );
  },
};

