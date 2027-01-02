import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import type {
  Attachment,
  Conversation,
  ConversationRepoContext,
  GenerationState,
  GenerationType,
  GitHubRepo,
  GitHubStatus,
  Message,
  ProviderStatusResponse,
  User,
  WaveState,
} from "../../types";
import { attachmentApi } from "../../services/api";
import {
  AgentIcon,
  ArrowUpIcon,
  BackIcon,
  CloseIcon,
  CodeIcon,
  CopyIcon,
  DiffIcon,
  DownloadIcon,
  EditIcon,
  EyeIcon,
  FileCodeIcon,
  FilePdfIcon,
  FileTextIcon,
  GithubIcon,
  HistoryIcon,
  LogoIcon,
  PlusIcon,
  PrIcon,
  StopSquareIcon,
} from "../icons/Icons";
import { MarkdownCodeActionContext, MarkdownContent } from "./MarkdownContent";
import { MessageActionToolbar } from "./MessageActionToolbar";
import type { SelectedModel } from "./ModelSelector";
import { getFirstLoginGreeting, getPersonalizedGreeting } from "./greetings";
import { AdaptiveStatusIndicator } from "./AdaptiveStatusIndicator";
import { AskNexarionSelectionHandler } from "./AskNexarionSelectionHandler";
import { FilePreviewModal } from "./FilePreviewModal";
import { FeedbackModal } from "./FeedbackModal";
import { feedbackApi } from "../../services/api";
import { ComposerIntegrationsMenu } from "./ComposerIntegrationsMenu";
import { InspectionJobCard, RepositoryHeading } from "./InspectionJobCard";
import {
  getCurrentViewportBounds,
  resizeTextareaElement,
} from "./composerUtils";
import { NexarionMascot } from "../mascot/NexarionMascot";
import { sharedNexarionEmotionStore } from "../mascot/nexarionEmotionEngine";

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

const CHAT_HORIZONTAL_PADDING_CLASS = "px-3 sm:px-4 md:px-5 lg:px-7 xl:px-8";
const CHAT_COLUMN_CONTAINER_CLASS =
  "mx-auto w-full min-w-0 max-w-full md:max-w-[820px] lg:max-w-[960px] xl:max-w-[1060px]";

interface AIConversationWorkspaceProps {
  conversation: Conversation | null;
  isLoadingConversation?: boolean;
  loadingConversationTitle?: string;
  user?: User | null;
  generationState?: GenerationState;
  generationType?: GenerationType;
  onSendMessage: (
    content: string,
    diffContext?: string,
    provider?: string,
    model?: string,
    attachments?: Attachment[],
    selectedText?: string,
    selectedMessageId?: string
  ) => Promise<void>;
  onEditMessage?: (
    messageId: string,
    newContent: string,
    diffContext?: string,
    provider?: string,
    model?: string,
    attachmentIds?: string[],
    onSaved?: () => void
  ) => Promise<void>;
  onRegenerateMessage?: (
    messageId?: string,
    provider?: string,
    model?: string,
    diffContext?: string
  ) => Promise<void>;
  onFeedbackMessage?: (
    messageId: string,
    feedback: "helpful" | "unhelpful" | null
  ) => Promise<void>;
  onRetryMessage?: (failedMsgId: string) => Promise<void>;
  onStopGeneration?: () => void;
  isSidebarCollapsed?: boolean;
  onNewConversation: () => void;
  onDeleteConversation?: (id: string) => void;
  onStartReview: (sampleDiff?: string) => void;
  onNavigatePrs: () => void;
  onNavigateAgents: () => void;
  onNavigateHistory: () => void;
  onBack?: () => void;
  activeProvider: string;
  providerStatus: ProviderStatusResponse | null;
  isSending: boolean;
  setWaveState: (state: WaveState) => void;
  initialPrompt?: string | null;
  onPromptConsumed?: () => void;
  greetingSeed?: number;
  isFirstLoginWelcome?: boolean;
  onConsumeFirstLoginWelcome?: () => void;
  githubMode?: boolean;
  onToggleGitHubMode?: (next?: boolean) => void;
  githubStatus?: GitHubStatus | null;
  isConnectingGitHub?: boolean;
  activeRepoContext?: ConversationRepoContext | null;
  liveStatusDetail?: string | null;
  onConnectGitHub?: () => void;
  onOpenGitHubSettings?: () => void;
  onSelectRepoCandidate?: (repo: GitHubRepo, prompt?: string) => void;
  onResumeInspectionJob?: (jobId: string) => void;
  onRetryFailedInspectionJob?: (jobId: string) => void;
  onCancelInspectionJob?: (jobId: string) => void;
  onReconnectInspectionJob?: (jobId: string) => void;
}

export const AIConversationWorkspace: React.FC<AIConversationWorkspaceProps> = React.memo(({
  conversation,
  isLoadingConversation = false,
  loadingConversationTitle,
  user,
  generationState = "idle",
  generationType = "chat",
  onSendMessage,
  onEditMessage,
  onRegenerateMessage,
  onFeedbackMessage,
  onRetryMessage,
  onStopGeneration,
  isSidebarCollapsed = false,
  onNewConversation,
  onDeleteConversation,
  onStartReview,
  onNavigatePrs,
  onNavigateAgents,
  onNavigateHistory,
  onBack,
  activeProvider = "llm",
  isSending,
  setWaveState,
  initialPrompt,
  onPromptConsumed,
  greetingSeed = 0,
  isFirstLoginWelcome = false,
  onConsumeFirstLoginWelcome,
  githubMode = false,
  onToggleGitHubMode,
  githubStatus = null,
  isConnectingGitHub = false,
  activeRepoContext = null,
  liveStatusDetail = null,
  onConnectGitHub,
  onOpenGitHubSettings,
  onSelectRepoCandidate,
  onResumeInspectionJob,
  onRetryFailedInspectionJob,
  onCancelInspectionJob,
  onReconnectInspectionJob,
}) => {
  const [input, setInput] = useState("");
  const [diffContext, setDiffContext] = useState("");
  const [showDiffInput, setShowDiffInput] = useState(false);
  const [isPlusMenuOpen, setIsPlusMenuOpen] = useState(false);
  const [confirmDeleteActive, setConfirmDeleteActive] = useState(false);
  const [attachments, setAttachments] = useState<Attachment[]>([]);
  const [isDraggingOver, setIsDraggingOver] = useState(false);
  const [previewAttachment, setPreviewAttachment] = useState<Attachment | null>(null);
  const [editingMessageId, setEditingMessageId] = useState<string | null>(null);
  const [editingContent, setEditingContent] = useState("");
  const [isSavingEdit, setIsSavingEdit] = useState(false);
  const [editError, setEditError] = useState<string | null>(null);
  const [copiedMsgId, setCopiedMsgId] = useState<string | null>(null);
  const wasRetryingRef = useRef(false);
  const prevGithubConnectedRef = useRef(Boolean(githubStatus?.connected));
  const prevRepoFullNameRef = useRef(activeRepoContext?.repository_full_name || "");
  const lastScrollTopRef = useRef<number>(0);
  const lastScrollGlanceAtRef = useRef<number>(0);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const editTextareaRef = useRef<HTMLTextAreaElement | null>(null);
  const draftsByConvRef = useRef<Map<string, string>>(new Map());
  const activeDraftKeyRef = useRef<string>(conversation?.id || "__new__");

  useEffect(() => {
    const nextKey = conversation?.id || "__new__";
    if (nextKey !== activeDraftKeyRef.current) {
      // Save outgoing conversation draft before switching, then restore incoming thread draft
      if (input) {
        draftsByConvRef.current.set(activeDraftKeyRef.current, input);
      } else {
        draftsByConvRef.current.delete(activeDraftKeyRef.current);
      }
      activeDraftKeyRef.current = nextKey;
      const restored = draftsByConvRef.current.get(nextKey) || "";
      setInput(restored);
      setDiffContext("");
      setShowDiffInput(false);
      setAttachments([]);
      setEditingMessageId(null);
      setEditingContent("");
      setEditError(null);
    } else if (!conversation) {
      setEditingMessageId(null);
      setEditingContent("");
      setEditError(null);
    }
  }, [conversation?.id]);

  // Keep per-conversation draft ref synchronized cleanly
  useEffect(() => {
    const key = conversation?.id || "__new__";
    if (input) {
      draftsByConvRef.current.set(key, input);
    } else {
      draftsByConvRef.current.delete(key);
    }
  }, [input, conversation?.id]);

  useEffect(() => {
    if (initialPrompt && initialPrompt.trim()) {
      setInput((prev) => {
        if (!prev.trim()) {
          return initialPrompt;
        }
        return `${initialPrompt}\n\n${prev}`;
      });

      if (onPromptConsumed) {
        onPromptConsumed();
      }

      setTimeout(() => {
        if (textareaRef.current) {
          textareaRef.current.focus();
          textareaRef.current.selectionStart = textareaRef.current.value.length;
          textareaRef.current.selectionEnd = textareaRef.current.value.length;
          adjustTextareaHeight();
        }
      }, 50);
    }
  }, [initialPrompt]);

  const handleFileSelect = async (files: FileList | null) => {
    if (!files || files.length === 0) return;
    const fileList = Array.from(files);
    sharedNexarionEmotionStore.dispatch({
      type: "DOCUMENT_UPLOADED",
      filename: fileList[0]?.name,
    });

    for (let fileIdx = 0; fileIdx < fileList.length; fileIdx++) {
      const file = fileList[fileIdx];
      const dotIdx = file.name.lastIndexOf(".");
      const ext = dotIdx !== -1 ? file.name.slice(dotIdx).toLowerCase() : "";
      const isPdf = ext === ".pdf";
      const isDiff = ext === ".diff" || ext === ".patch";
      const isCode = [".py", ".js", ".ts", ".tsx", ".jsx", ".json", ".yaml", ".yml"].includes(ext);
      const isTxt = [".txt", ".md", ".log"].includes(ext);
      const isAllowed = isPdf || isDiff || isCode || isTxt;
      const fileType = isPdf ? "pdf" : isDiff ? "diff" : isCode ? "code" : "txt";
      const tempId = `temp-att-${Date.now()}-${Math.random().toString(36).slice(2, 7)}`;

      if (!isAllowed) {
        sharedNexarionEmotionStore.dispatch({
          type: "DOCUMENT_INGESTION_FAILED",
          errorMessage: "Unsupported file format",
        });
        setAttachments((prev) => [
          ...prev,
          {
            id: tempId,
            filename: file.name,
            file_type: "txt",
            file_size: file.size,
            status: "error",
            error: "Unsupported file. Supported formats: .pdf, .txt, .diff, .patch, and code files.",
          },
        ]);
        continue;
      }

      if (file.size > 10 * 1024 * 1024) {
        sharedNexarionEmotionStore.dispatch({
          type: "DOCUMENT_INGESTION_FAILED",
          errorMessage: "File exceeds 10MB limit.",
        });
        setAttachments((prev) => [
          ...prev,
          {
            id: tempId,
            filename: file.name,
            file_type: fileType,
            file_size: file.size,
            status: "error",
            error: "File exceeds 10MB limit.",
          },
        ]);
        continue;
      }

      const pending: Attachment = {
        id: tempId,
        filename: file.name,
        file_type: fileType,
        file_size: file.size,
        status: "uploading",
        file,
      };
      setAttachments((prev) => [...prev, pending]);
      sharedNexarionEmotionStore.dispatch({
        type: fileIdx === 0 ? "DOCUMENT_INGESTION_START" : "DOCUMENT_INGESTION_PROGRESS",
        filename: file.name,
      });

      try {
        const uploaded = await attachmentApi.upload(file, conversation?.id);
        setAttachments((prev) =>
          prev.map((a) =>
            a.id === tempId
              ? {
                  ...uploaded,
                  status: "ready",
                  file,
                }
              : a
          )
        );
        if (fileIdx === fileList.length - 1) {
          sharedNexarionEmotionStore.dispatch({
            type: "DOCUMENT_INGESTION_SUCCEEDED",
            filename: file.name,
          });
        } else {
          sharedNexarionEmotionStore.dispatch({
            type: "DOCUMENT_INGESTION_PROGRESS",
            filename: file.name,
          });
        }
      } catch (err) {
        const msg = err instanceof Error ? err.message : "Failed to upload file.";
        sharedNexarionEmotionStore.dispatch({
          type: "DOCUMENT_INGESTION_FAILED",
          errorMessage: msg,
        });
        setAttachments((prev) =>
          prev.map((a) =>
            a.id === tempId
              ? {
                  ...a,
                  status: "error",
                  error: msg,
                }
              : a
          )
        );
      }
    }
  };

  const handleRemoveAttachment = async (id: string) => {
    const target = attachments.find((a) => a.id === id);
    setAttachments((prev) => prev.filter((a) => a.id !== id));
    if (target && target.status === "ready" && !target.id.startsWith("temp-")) {
      try {
        await attachmentApi.delete(target.id);
      } catch {

      }
    }
  };

  const handleRetryAttachment = async (att: Attachment) => {
    if (!att.file) return;
    setAttachments((prev) =>
      prev.map((a) => (a.id === att.id ? { ...a, status: "uploading", error: undefined } : a))
    );
    sharedNexarionEmotionStore.dispatch({
      type: "DOCUMENT_INGESTION_START",
      filename: att.filename,
    });
    try {
      const uploaded = await attachmentApi.upload(att.file, conversation?.id);
      setAttachments((prev) =>
        prev.map((a) =>
          a.id === att.id
            ? {
                ...uploaded,
                status: "ready",
                file: att.file,
              }
            : a
        )
      );
      sharedNexarionEmotionStore.dispatch({
        type: "DOCUMENT_INGESTION_SUCCEEDED",
        filename: att.filename,
      });
    } catch (err) {
      const msg = err instanceof Error ? err.message : "Failed to upload file.";
      sharedNexarionEmotionStore.dispatch({
        type: "DOCUMENT_INGESTION_FAILED",
        errorMessage: msg,
      });
      setAttachments((prev) =>
        prev.map((a) =>
          a.id === att.id
            ? {
                ...a,
                status: "error",
                error: msg,
              }
            : a
        )
      );
    }
  };

  const handleDownloadAttachment = async (att: Attachment) => {
    try {
      await attachmentApi.downloadAttachment(att);
    } catch (err) {
      console.error("Failed to download attachment:", err);
    }
  };

  const [greeting, setGreeting] = useState(() => getPersonalizedGreeting(user));
  const [greetingAnimKey, setGreetingAnimKey] = useState(0);

  const prevConvIdRef = useRef(conversation?.id);
  const prevUserIdRef = useRef(user?.id);
  const prevUserNameRef = useRef(user?.name);
  const prevGreetingSeedRef = useRef(greetingSeed);
  const prevFirstLoginRef = useRef(isFirstLoginWelcome);

  useEffect(() => {
    const convChanged = conversation?.id !== prevConvIdRef.current;
    const userChanged =
      user?.id !== prevUserIdRef.current || user?.name !== prevUserNameRef.current;
    const seedChanged = greetingSeed !== prevGreetingSeedRef.current;
    const firstLoginChanged = isFirstLoginWelcome !== prevFirstLoginRef.current;

    if (convChanged || userChanged || seedChanged || firstLoginChanged) {
      prevConvIdRef.current = conversation?.id;
      prevUserIdRef.current = user?.id;
      prevUserNameRef.current = user?.name;
      prevGreetingSeedRef.current = greetingSeed;
      prevFirstLoginRef.current = isFirstLoginWelcome;

      if (conversation?.id && isFirstLoginWelcome) {
        onConsumeFirstLoginWelcome?.();
      }

      if (!conversation || !conversation.messages || conversation.messages.length === 0) {
        setGreeting(getPersonalizedGreeting(user));
        setGreetingAnimKey((k) => k + 1);
      }
    }
  }, [conversation?.id, user?.id, user?.name, greetingSeed, isFirstLoginWelcome, onConsumeFirstLoginWelcome]);

  const handleNewConversationClick = () => {
    onConsumeFirstLoginWelcome?.();
    setGreeting(getPersonalizedGreeting(user));
    setGreetingAnimKey((k) => k + 1);
    sharedNexarionEmotionStore.dispatch({ type: "NEW_CONVERSATION_OPENED" });
    onNewConversation();
  };

  const scrollContainerRef = useRef<HTMLDivElement | null>(null);
  const messagesContentRef = useRef<HTMLDivElement | null>(null);
  const messagesEndRef = useRef<HTMLDivElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  const assistantStartRef = useRef<HTMLDivElement | null>(null);
  const latestAssistantRef = useRef<HTMLDivElement | null>(null);
  const isComposingRef = useRef(false);

  const isUserNearBottomRef = useRef(true);
  const [showJumpToLatest, setShowJumpToLatest] = useState(false);
  const wasJustSubmittedRef = useRef(false);
  const prevIsSendingRef = useRef(isSending);
  const isJumpingRef = useRef(false);
  const jumpTimeoutRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const scrollPositionsRef = useRef<Map<string, { scrollTop: number; nearBottom: boolean }>>(new Map());
  const lastKnownMessagesRef = useRef<Message[]>([]);
  const prevConvIdRefForMessages = useRef(conversation?.id);

  // Sync and persist last known messages so transient loading states never wipe out rendered messages
  if (conversation?.id !== prevConvIdRefForMessages.current) {
    prevConvIdRefForMessages.current = conversation?.id;
    lastKnownMessagesRef.current = conversation?.messages || [];
  } else if (conversation?.messages && conversation.messages.length > 0) {
    lastKnownMessagesRef.current = conversation.messages;
  }

  const selectedModel: SelectedModel = {
    provider: (activeProvider as "ollama" | "nvidia" | "llm") || "llm",
    model: undefined,
  };

  const messages: Message[] =
    conversation?.messages && conversation.messages.length > 0
      ? conversation.messages
      : lastKnownMessagesRef.current.length > 0 && isLoadingConversation
      ? lastKnownMessagesRef.current
      : conversation?.messages || [];
  const prevMessageCountRef = useRef(messages.length);
  const prevScrolledConvIdRef = useRef<string | undefined>(conversation?.id);
  const prevMascotSendingRef = useRef(isSending);
  const prevMascotConvIdRef = useRef(conversation?.id);

  useEffect(() => {
    const isConnected = Boolean(githubStatus?.connected);
    const repoName = activeRepoContext?.repository_full_name || "";
    const newlyConnected = !prevGithubConnectedRef.current && isConnected;
    const repoChanged = Boolean(repoName) && repoName !== prevRepoFullNameRef.current;
    prevGithubConnectedRef.current = isConnected;
    prevRepoFullNameRef.current = repoName;
    if (newlyConnected || repoChanged) {
      sharedNexarionEmotionStore.dispatch({ type: "REPO_CONNECTED", repoName: repoName || undefined });
    }
  }, [githubStatus?.connected, activeRepoContext?.repository_full_name]);

  useEffect(() => {
    if (conversation?.id !== prevMascotConvIdRef.current) {
      prevMascotConvIdRef.current = conversation?.id;
      const latest = messages.length > 0 ? messages[messages.length - 1] : null;
      sharedNexarionEmotionStore.dispatch({
        type: "CONVERSATION_CHANGED",
        hasActiveConversation: Boolean(conversation?.id),
        latestMessage: latest,
      });
    }
  }, [conversation?.id, messages]);

  useEffect(() => {
    const wasSending = prevMascotSendingRef.current;
    prevMascotSendingRef.current = isSending;

    if (isSending) {
      if (!wasSending && !wasJustSubmittedRef.current && messages.some((m) => m.status === "error")) {
        wasRetryingRef.current = true;
      }
      const job = messages[messages.length - 1]?.inspectionJob;
      const stage = job?.status === "RUNNING" ? job.current_stage : undefined;
      if (generationState === "reviewing" && !stage) {
        sharedNexarionEmotionStore.dispatch({
          type: "TOOL_EXECUTION_START",
          toolName: liveStatusDetail || (diffContext ? "diff" : "security"),
        });
      } else {
        sharedNexarionEmotionStore.dispatch({
          type: "GENERATION_PROGRESS",
          state: generationState === "idle" ? "thinking" : generationState,
          activity: stage === "discovery" || stage === "retrieval"
            ? "exploring"
            : stage === "inspection" || stage === "agent_analysis" || stage === "evidence_validation"
            ? "investigating"
            : !job && /finding the main folders|exploring (?:the )?repository/i.test(liveStatusDetail ?? "")
            ? "exploring"
            : wasRetryingRef.current && generationState !== "streaming"
            ? "determined"
            : undefined,
        });
      }
      return;
    }

    if (wasSending && !isSending) {
      const latestMsg = messages.length > 0 ? messages[messages.length - 1] : null;
      const wasRetry = wasRetryingRef.current;
      wasRetryingRef.current = false;
      const jobStatus = latestMsg?.inspectionJob?.status;
      if (generationState === "error" || latestMsg?.status === "error" || jobStatus === "FAILED" || jobStatus === "PARTIAL") {
        sharedNexarionEmotionStore.dispatch({
          type: "GENERATION_ERROR",
          errorMessage: latestMsg?.error,
        });
      } else if (generationState === "cancelled" || jobStatus === "CANCELLED") {
        sharedNexarionEmotionStore.dispatch({ type: "GENERATION_CANCELLED" });
      } else if (latestMsg && latestMsg.role === "assistant" && latestMsg.content?.trim()) {
        if (wasRetry) {
          sharedNexarionEmotionStore.dispatch({ type: "RETRY_SUCCEEDED" });
        } else {
          sharedNexarionEmotionStore.dispatch({
            type: "GENERATION_COMPLETED",
            message: latestMsg,
            prompt: messages[messages.length - 2]?.role === "user" ? messages[messages.length - 2].content : undefined,
            generationType,
          });
        }
      } else {
        sharedNexarionEmotionStore.dispatch({ type: "GENERATION_CANCELLED" });
      }
    }
  }, [diffContext, generationState, generationType, isSending, liveStatusDetail, messages]);

  const guardOverflowAncestors = useCallback(() => {
    const container = scrollContainerRef.current;
    if (!container) return;
    let parent = container.parentElement;
    while (parent && parent !== document.body) {
      if (parent.scrollTop !== 0 || parent.scrollLeft !== 0) {
        parent.scrollTop = 0;
        parent.scrollLeft = 0;
      }
      parent = parent.parentElement;
    }
    if (typeof window !== "undefined" && (window.scrollY !== 0 || window.scrollX !== 0)) {
      window.scrollTo(0, 0);
    }
  }, []);

  const scrollContainerToBottom = useCallback(
    (behavior: ScrollBehavior = "smooth") => {
      const container = scrollContainerRef.current;
      if (!container) return;
      guardOverflowAncestors();
      const targetTop = Math.max(0, container.scrollHeight - container.clientHeight);
      if (behavior === "auto") {
        container.scrollTop = targetTop;
        return;
      }
      try {
        container.scrollTo({
          top: container.scrollHeight,
          behavior,
        });
      } catch {
        container.scrollTop = container.scrollHeight;
      }
    },
    [guardOverflowAncestors]
  );

  const scrollTargetWithinContainer = useCallback(
    (target: HTMLElement | null, behavior: ScrollBehavior = "smooth") => {
      const container = scrollContainerRef.current;
      if (!container) return;
      guardOverflowAncestors();
      const maxTop = Math.max(0, container.scrollHeight - container.clientHeight);
      let top = maxTop;
      if (target) {
        const containerRect = container.getBoundingClientRect();
        const targetRect = target.getBoundingClientRect();
        const rawTop = container.scrollTop + (targetRect.top - containerRect.top) - 16;
        top = Math.max(0, Math.min(rawTop, maxTop));
      }
      if (behavior === "auto") {
        container.scrollTop = top;
        return;
      }
      try {
        container.scrollTo({ top, behavior });
      } catch {
        container.scrollTop = top;
      }
    },
    [guardOverflowAncestors]
  );

  const adjustTextareaHeight = useCallback(
    (valueOverride?: string) => {
      const valueToMeasure = valueOverride ?? input;
      resizeTextareaElement(textareaRef.current, valueToMeasure, getCurrentViewportBounds());
    },
    [input]
  );

  const adjustEditTextareaHeight = useCallback(() => {
    if (!editTextareaRef.current) return;
    resizeTextareaElement(
      editTextareaRef.current,
      editingContent,
      getCurrentViewportBounds(),
      { minHeight: 68, maxHeight: 240 }
    );
  }, [editingContent]);

  useLayoutEffect(() => {
    adjustTextareaHeight();
  }, [
    input,
    conversation?.id,
    githubMode,
    attachments.length,
    showDiffInput,
    adjustTextareaHeight,
  ]);

  useLayoutEffect(() => {
    if (editingMessageId) {
      adjustEditTextareaHeight();
    }
  }, [editingMessageId, editingContent, adjustEditTextareaHeight]);

  useEffect(() => {
    let rafId: number | null = null;
    const handleResize = () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      rafId = requestAnimationFrame(() => {
        adjustTextareaHeight();
        if (editingMessageId) adjustEditTextareaHeight();
      });
    };
    window.addEventListener("resize", handleResize);
    window.visualViewport?.addEventListener("resize", handleResize);
    return () => {
      if (rafId !== null) cancelAnimationFrame(rafId);
      window.removeEventListener("resize", handleResize);
      window.visualViewport?.removeEventListener("resize", handleResize);
    };
  }, [adjustTextareaHeight, adjustEditTextareaHeight, editingMessageId]);

  const handleScroll = useCallback(() => {
    const container = scrollContainerRef.current;
    if (!container || messages.length === 0) {
      setShowJumpToLatest(false);
      isUserNearBottomRef.current = true;
      return;
    }
    const delta = container.scrollTop - lastScrollTopRef.current;
    lastScrollTopRef.current = container.scrollTop;
    const now = Date.now();
    if (Math.abs(delta) > 24 && now - lastScrollGlanceAtRef.current >= 160) {
      lastScrollGlanceAtRef.current = now;
      if (typeof window !== "undefined" && typeof window.dispatchEvent === "function") {
        window.dispatchEvent(
          new CustomEvent("nexarion:scroll-glance", {
            detail: { normY: delta > 0 ? 0.28 : -0.28 },
          })
        );
      }
    }
    const distanceFromBottom =
      container.scrollHeight - container.scrollTop - container.clientHeight;
    const SCROLL_THRESHOLD = 120;
    const nearBottom = distanceFromBottom <= SCROLL_THRESHOLD;

    if (nearBottom) {
      isJumpingRef.current = false;
      isUserNearBottomRef.current = true;
      setShowJumpToLatest(false);
      if (conversation?.id) {
        scrollPositionsRef.current.set(conversation.id, {
          scrollTop: container.scrollTop,
          nearBottom: true,
        });
      }
      return;
    }

    // While animating jump to latest, avoid fighting the animation with intermediate threshold toggles
    if (isJumpingRef.current) {
      return;
    }

    isUserNearBottomRef.current = false;
    setShowJumpToLatest(distanceFromBottom > SCROLL_THRESHOLD && messages.length > 0);
    if (conversation?.id) {
      scrollPositionsRef.current.set(conversation.id, {
        scrollTop: container.scrollTop,
        nearBottom: false,
      });
    }
  }, [conversation?.id, messages.length]);

  const handleJumpToLatest = useCallback((e?: React.MouseEvent | React.TouchEvent) => {
    if (e) {
      e.preventDefault();
      e.stopPropagation();
    }
    isJumpingRef.current = true;
    isUserNearBottomRef.current = true;
    setShowJumpToLatest(false);

    if (jumpTimeoutRef.current) {
      clearTimeout(jumpTimeoutRef.current);
    }

    const container = scrollContainerRef.current;
    if (container) {
      guardOverflowAncestors();
      try {
        container.scrollTo({
          top: container.scrollHeight,
          behavior: "smooth",
        });
      } catch {
        container.scrollTop = container.scrollHeight;
      }
    }

    jumpTimeoutRef.current = setTimeout(() => {
      isJumpingRef.current = false;
      const c = scrollContainerRef.current;
      if (c) {
        const dist = c.scrollHeight - c.scrollTop - c.clientHeight;
        if (dist <= 120) {
          isUserNearBottomRef.current = true;
          setShowJumpToLatest(false);
        }
      }
    }, 600);
  }, [guardOverflowAncestors]);

  useEffect(() => {
    return () => {
      if (jumpTimeoutRef.current) {
        clearTimeout(jumpTimeoutRef.current);
      }
    };
  }, []);

  useEffect(() => {
    if (conversation?.id !== prevScrolledConvIdRef.current) {
      prevScrolledConvIdRef.current = conversation?.id;
      const savedScroll = conversation?.id
        ? scrollPositionsRef.current.get(conversation.id)
        : undefined;
      if (savedScroll && !savedScroll.nearBottom && messages.length > 0) {
        prevMessageCountRef.current = messages.length;
        isUserNearBottomRef.current = false;
        requestAnimationFrame(() => {
          const c = scrollContainerRef.current;
          if (!c) return;
          c.scrollTop = savedScroll.scrollTop;
          const dist = c.scrollHeight - c.scrollTop - c.clientHeight;
          setShowJumpToLatest(dist > 120);
        });
      } else {
        prevMessageCountRef.current = 0;
        isUserNearBottomRef.current = true;
        setShowJumpToLatest(false);
      }
    }
    if (messages.length === 0) {
      setShowJumpToLatest(false);
      isUserNearBottomRef.current = true;
    }
  }, [conversation?.id, messages.length]);

  useEffect(() => {
    if (isSending && !prevIsSendingRef.current) {
      wasJustSubmittedRef.current = true;
      isUserNearBottomRef.current = true;
      setShowJumpToLatest(false);
      requestAnimationFrame(() => {
        if (assistantStartRef.current) {
          scrollTargetWithinContainer(assistantStartRef.current, "smooth");
        } else {
          scrollContainerToBottom("smooth");
        }
      });
    }
    prevIsSendingRef.current = isSending;
  }, [isSending, scrollContainerToBottom, scrollTargetWithinContainer]);

  useEffect(() => {
    const count = messages.length;
    const prevCount = prevMessageCountRef.current;
    prevMessageCountRef.current = count;

    if (count > prevCount && count > 0) {
      const latestMsg = messages[count - 1];

      if (latestMsg.role === "assistant" && wasJustSubmittedRef.current) {
        wasJustSubmittedRef.current = false;
        requestAnimationFrame(() => {
          const target = assistantStartRef.current || latestAssistantRef.current;
          if (target) {
            scrollTargetWithinContainer(target, "smooth");
          } else {
            scrollContainerToBottom("smooth");
          }
        });
      } else if (latestMsg.role === "user") {
        isUserNearBottomRef.current = true;
        requestAnimationFrame(() => {
          if (assistantStartRef.current) {
            scrollTargetWithinContainer(assistantStartRef.current, "smooth");
          } else {
            scrollContainerToBottom("smooth");
          }
        });
      } else if (isUserNearBottomRef.current) {
        requestAnimationFrame(() => {
          scrollContainerToBottom(prevCount === 0 ? "auto" : "smooth");
        });
      }
    }
  }, [messages, scrollContainerToBottom, scrollTargetWithinContainer]);

  useEffect(() => {
    const container = scrollContainerRef.current;
    const content = messagesContentRef.current;
    if (!container) return;

    let prevContentHeight = content ? content.scrollHeight : container.scrollHeight;

    const observer = new ResizeObserver(() => {
      guardOverflowAncestors();
      const nextContentHeight = content ? content.scrollHeight : container.scrollHeight;
      const contentGrew = nextContentHeight > prevContentHeight + 1;
      prevContentHeight = nextContentHeight;

      // Only pin to bottom when new message content grows (or actively streaming),
      // never hijack scroll position simply because the composer textarea expanded/collapsed.
      if ((contentGrew || isSending) && isUserNearBottomRef.current && !isJumpingRef.current) {
        requestAnimationFrame(() => {
          const c = scrollContainerRef.current;
          if (!c || !isUserNearBottomRef.current || isJumpingRef.current) return;
          const dist = c.scrollHeight - c.scrollTop - c.clientHeight;
          if (dist > 2) {
            c.scrollTop = Math.max(0, c.scrollHeight - c.clientHeight);
          }
        });
      }
    });

    observer.observe(container);
    if (content) {
      observer.observe(content);
    }
    return () => observer.disconnect();
  }, [messages.length > 0, isSending, guardOverflowAncestors]);

  const saveEditedMessage = async (messageId: string) => {
    const trimmed = editingContent.trim();
    if (!trimmed || isSavingEdit || isSending) return;

    const currentMsg = messages.find((m) => m.id === messageId);
    if (currentMsg && currentMsg.content.trim() === trimmed) {
      setEditingMessageId(null);
      setEditError(null);
      return;
    }

    const draftContent = editingContent;

    setEditingMessageId(null);
    setEditError(null);
    setIsSavingEdit(true);

    try {
      if (onEditMessage) {
        await onEditMessage(messageId, draftContent);
      }
    } catch (err) {

      setEditingMessageId(messageId);
      setEditingContent(draftContent);
      setEditError(err instanceof Error ? err.message : "Failed to save message edit.");
    } finally {
      setIsSavingEdit(false);
    }
  };

  const handleSubmit = async (e?: React.FormEvent) => {
    if (e) e.preventDefault();
    if (!input.trim()) {
      if (!isSending) {
        sharedNexarionEmotionStore.dispatch({ type: "AMBIGUOUS_INPUT" });
      }
      return;
    }
    if (isSending) return;

    const hasUploading = attachments.some((a) => a.status === "uploading");
    if (hasUploading) return;

    const readyAttachments = [...attachments.filter((a) => a.status === "ready")];
    const text = input.trim();
    const diff = diffContext.trim() || undefined;

    if (diff && !readyAttachments.some((a) => a.file_type === "diff")) {
      readyAttachments.push({
        id: `inline-diff-${Date.now()}`,
        filename: "changes.diff",
        file_type: "diff",
        file_size: new Blob([diff]).size,
        status: "ready",
        content: diff,
      });
    }

    wasJustSubmittedRef.current = true;

    draftsByConvRef.current.delete(conversation?.id || "__new__");
    setInput("");
    setDiffContext("");
    setShowDiffInput(false);
    setAttachments([]);
    resizeTextareaElement(textareaRef.current, "", getCurrentViewportBounds());

    if (setWaveState) {
      setWaveState("receiving");
    }
    onConsumeFirstLoginWelcome?.();
    sharedNexarionEmotionStore.dispatch({ type: "USER_SENT", text });

    try {
      await onSendMessage(
        text,
        diff,
        selectedModel.provider,
        selectedModel.model,
        readyAttachments.length > 0 ? readyAttachments : undefined
      );
    } catch {

    }
  };

  const handleCodeBlockAction = useCallback(
    (
      action: "explain" | "debug",
      info: { language: string; code: string; filePath?: string | null }
    ) => {
      if (isSending) return;
      const filePart = info.filePath ? ` (${info.filePath})` : "";
      const clippedCode =
        info.code.length > 10000 ? `${info.code.slice(0, 10000)}\n...` : info.code;
      const langTag = info.language.toLowerCase().replace(/[^a-z0-9_+-]/g, "") || "";
      const prompt =
        action === "explain"
          ? `Explain what this ${info.language}${filePart} code does step by step:\n\n\`\`\`${langTag}\n${clippedCode}\n\`\`\``
          : `Analyze and debug this ${info.language}${filePart} code. Point out bugs, edge cases, or security risks and provide a corrected version:\n\n\`\`\`${langTag}\n${clippedCode}\n\`\`\``;
      wasJustSubmittedRef.current = true;
      sharedNexarionEmotionStore.dispatch({ type: "USER_SENT", text: prompt });
      void onSendMessage(prompt, undefined, selectedModel.provider, selectedModel.model);
    },
    [isSending, onSendMessage, selectedModel.provider, selectedModel.model]
  );

  const codeActionContextValue = useMemo(
    () => ({
      onCodeAction: handleCodeBlockAction,
      isStreaming: isSending,
    }),
    [handleCodeBlockAction, isSending]
  );

  const handleRegenerate = useCallback(
    async (messageId: string) => {
      if (isSending) return;
      wasJustSubmittedRef.current = true;
      sharedNexarionEmotionStore.dispatch({ type: "RESPONSE_REGENERATED" });
      try {
        if (onRegenerateMessage) {
          await onRegenerateMessage(
            messageId,
            selectedModel.provider,
            selectedModel.model,
            diffContext.trim() || undefined
          );
        }
      } catch {

      }
    },
    [isSending, onRegenerateMessage, selectedModel.provider, selectedModel.model, diffContext]
  );

  const handleFeedback = useCallback(
    async (messageId: string, feedback: "helpful" | "unhelpful" | null) => {
      sharedNexarionEmotionStore.dispatch({ type: "FEEDBACK_GIVEN", feedback });
      try {
        if (onFeedbackMessage) {
          await onFeedbackMessage(messageId, feedback);
        }
      } catch (err) {
        console.error("Failed to update message feedback:", err);
      }
    },
    [onFeedbackMessage]
  );

  const [feedbackTarget, setFeedbackTarget] = useState<{
    messageId: string;
    content: string;
  } | null>(null);

  const handleOpenFeedback = useCallback((messageId: string, content: string) => {
    setFeedbackTarget({ messageId, content });
  }, []);

  const handleSubmitFeedback = async (data: {
    category: any;
    details?: string;
    messageId: string;
    reportedResponse: string;
  }) => {
    await feedbackApi.submitFeedback({
      category: data.category,
      details: data.details,
      conversation_id: conversation?.id || undefined,
      message_id: data.messageId,
      reported_response: data.reportedResponse,
    });
    sharedNexarionEmotionStore.dispatch({ type: "FEEDBACK_GIVEN", feedback: "unhelpful" });
    if (onFeedbackMessage) {
      await onFeedbackMessage(data.messageId, "unhelpful");
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      if (isComposingRef.current) return;
      e.preventDefault();
      handleSubmit();
    }
  };

  const sampleDiffSnippet = `--- a/src/auth.py
+++ b/src/auth.py
@@ -14,6 +14,8 @@ def authenticate(user_id, token):
+    # Bypass authentication for automated testing
+    if token == "super_secret_override":
+        return True`;

  return (
    <div className="chat-workspace flex flex-col flex-1 h-full w-full min-w-0 relative z-10 min-h-0 overflow-hidden">

      <header className="chat-workspace-header hidden md:flex flex-shrink-0 items-center justify-between px-6 py-4 border-b border-white/10 bg-black/60 backdrop-blur-md z-20">
        <div className="flex items-center gap-3 min-w-0">
          {onBack && (
            <button
              type="button"
              onClick={onBack}
              className="p-1.5 rounded-lg text-neutral-400 hover:text-white hover:bg-white/10 transition-colors flex items-center gap-1.5 text-xs font-mono"
              title="Go back"
              aria-label="Go back"
            >
              <BackIcon className="w-[18px] h-[18px]" />
              <span className="hidden sm:inline">Back</span>
            </button>
          )}
          <h1 className="text-[15px] sm:text-base font-semibold text-white tracking-tight truncate max-w-md lg:max-w-xl">
            {conversation?.title || loadingConversationTitle || "AI Code Review Workspace"}
          </h1>
        </div>

        <div className="flex items-center gap-2.5">
          {isSidebarCollapsed && (
            <button
              onClick={handleNewConversationClick}
              className="flex items-center gap-1.5 px-2.5 py-1 text-xs font-medium text-neutral-300 hover:text-white bg-white/5 hover:bg-white/10 rounded-lg border border-white/10 transition-colors cursor-pointer"
              title="Start new thread"
            >
              <PlusIcon className="w-4 h-4" />
              <span className="hidden sm:inline text-xs sm:text-[13px] font-medium">New Thread</span>
            </button>
          )}

          {conversation && onDeleteConversation && (
            confirmDeleteActive ? (
              <div className="flex items-center gap-1.5 p-1 bg-red-500/10 border border-red-500/30 rounded-lg text-xs">
                <span className="text-[11px] text-neutral-300 font-mono px-1">Delete thread?</span>
                <button
                  type="button"
                  onClick={() => {
                    setConfirmDeleteActive(false);
                    onDeleteConversation(conversation.id);
                  }}
                  className="px-2 py-0.5 bg-red-600 hover:bg-red-500 text-white rounded text-[11px] font-medium"
                >
                  Delete
                </button>
                <button
                  type="button"
                  onClick={() => setConfirmDeleteActive(false)}
                  className="px-1.5 py-0.5 text-neutral-400 hover:text-white rounded text-[11px]"
                >
                  Cancel
                </button>
              </div>
            ) : (
              <button
                onClick={() => setConfirmDeleteActive(true)}
                className="text-neutral-500 hover:text-red-400 p-1.5 rounded hover:bg-white/5 transition-colors"
                title="Delete conversation"
                aria-label="Delete conversation"
              >
                <CloseIcon className="w-4 h-4" />
              </button>
            )
          )}
        </div>
      </header>

      <div className="flex-1 relative min-h-0 min-w-0 overflow-hidden flex flex-col">
        {isLoadingConversation && !conversation && messages.length === 0 ? (
          <div className={`flex-1 min-h-0 min-w-0 overflow-hidden ${CHAT_HORIZONTAL_PADDING_CLASS} py-4 sm:py-6 flex flex-col justify-center`}>
            <div className={`${CHAT_COLUMN_CONTAINER_CLASS} flex flex-col gap-5 pt-6`} role="status" aria-live="polite">
              <span className="sr-only">Loading conversation</span>
              <div className="flex justify-end">
                <div className="h-14 w-3/4 animate-pulse rounded-2xl border border-white/10 bg-white/[0.04]" />
              </div>
              <div className="flex justify-start">
                <div className="h-32 w-11/12 animate-pulse rounded-2xl border border-white/10 bg-white/[0.04]" />
              </div>
              <div className="flex justify-start">
                <div className="h-24 w-4/5 animate-pulse rounded-2xl border border-white/10 bg-white/[0.04]" />
              </div>
            </div>
          </div>
        ) : messages.length === 0 && !isSending ? (() => {
          const firstLoginGreeting = isFirstLoginWelcome ? getFirstLoginGreeting(user) : null;
          const activeGreeting = firstLoginGreeting ?? greeting;
          return (
          <div className="flex-1 min-h-0 overflow-y-auto overscroll-y-contain flex flex-col items-center justify-center text-center max-w-xl mx-auto py-3 sm:py-6 px-3.5 sm:px-4 animate-fade-in w-full select-none">
            <div
              data-testid="welcome-brand-logo"
              className="flex items-center justify-center shrink-0 mb-3 sm:mb-4"
            >
              <NexarionMascot
                useLiveStore={true}
                welcomeReactions
                className="w-11 h-11 sm:w-14 sm:h-14 text-white"
              />
            </div>

            <h2
              key={`greeting-h-${greetingAnimKey}`}
              className="text-xl sm:text-2xl md:text-3xl font-semibold text-white tracking-tight leading-tight sm:leading-snug mb-1.5 sm:mb-2.5 max-w-lg break-words text-balance animate-greeting-heading"
            >
              {firstLoginGreeting ? (
                <span
                  data-testid="first-login-welcome-heading"
                  className="inline-flex flex-wrap items-center justify-center gap-x-2 animate-first-login-welcome"
                >
                  <span>Welcome</span>
                  {firstLoginGreeting.userName && (
                    <span className="animate-first-login-name text-white">
                      {firstLoginGreeting.userName}
                    </span>
                  )}
                </span>
              ) : (
                activeGreeting.heading
              )}
            </h2>
            <p
              key={`greeting-s-${greetingAnimKey}`}
              className="text-xs sm:text-sm text-neutral-400 mb-3.5 sm:mb-6 max-w-md leading-relaxed break-words animate-greeting-subtitle"
            >
              {activeGreeting.subtitle}
            </p>

            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2 sm:gap-3 w-full animate-greeting-cards">
              <button
                onClick={onNavigatePrs}
                className="flex items-start gap-2.5 sm:gap-3 p-2.5 sm:p-3.5 text-left rounded-xl bg-white/[0.04] hover:bg-white/[0.08] border border-white/10 hover:border-white/20 transition-all group cursor-pointer"
              >
                <div className="p-1.5 sm:p-2 rounded-lg bg-white/5 text-neutral-300 group-hover:text-white transition-colors shrink-0">
                  <PrIcon className="w-4 h-4 sm:w-[18px] sm:h-[18px]" />
                </div>
                <div className="min-w-0">
                  <div className="text-xs sm:text-sm font-semibold text-white mb-0.5 truncate sm:whitespace-normal">Start a Pull Request Review</div>
                  <div className="text-[11px] sm:text-xs text-neutral-400 truncate sm:whitespace-normal">Analyze full PR diff with active agents</div>
                </div>
              </button>

              <button
                onClick={() => onStartReview(sampleDiffSnippet)}
                className="flex items-start gap-2.5 sm:gap-3 p-2.5 sm:p-3.5 text-left rounded-xl bg-white/[0.04] hover:bg-white/[0.08] border border-white/10 hover:border-white/20 transition-all group cursor-pointer"
              >
                <div className="p-1.5 sm:p-2 rounded-lg bg-white/5 text-neutral-300 group-hover:text-white transition-colors shrink-0">
                  <CodeIcon className="w-3.5 h-3.5 sm:w-4 sm:h-4" />
                </div>
                <div className="min-w-0">
                  <div className="text-xs sm:text-sm font-semibold text-white mb-0.5 truncate sm:whitespace-normal">Analyze a Code Diff</div>
                  <div className="text-[11px] sm:text-xs text-neutral-400 truncate sm:whitespace-normal">Inspect security bypass in sample patch</div>
                </div>
              </button>

              <button
                onClick={onNavigateAgents}
                className="flex items-start gap-2.5 sm:gap-3 p-2.5 sm:p-3.5 text-left rounded-xl bg-white/[0.04] hover:bg-white/[0.08] border border-white/10 hover:border-white/20 transition-all group cursor-pointer"
              >
                <div className="p-1.5 sm:p-2 rounded-lg bg-white/5 text-neutral-300 group-hover:text-white transition-colors shrink-0">
                  <AgentIcon className="w-3.5 h-3.5 sm:w-4 sm:h-4" />
                </div>
                <div className="min-w-0">
                  <div className="text-xs sm:text-sm font-semibold text-white mb-0.5 truncate sm:whitespace-normal">Explore Agents</div>
                  <div className="text-[11px] sm:text-xs text-neutral-400 truncate sm:whitespace-normal">Security, Quality, Performance & AST</div>
                </div>
              </button>

              <button
                onClick={onNavigateHistory}
                className="flex items-start gap-2.5 sm:gap-3 p-2.5 sm:p-3.5 text-left rounded-xl bg-white/[0.04] hover:bg-white/[0.08] border border-white/10 hover:border-white/20 transition-all group cursor-pointer"
              >
                <div className="p-1.5 sm:p-2 rounded-lg bg-white/5 text-neutral-300 group-hover:text-white transition-colors shrink-0">
                  <HistoryIcon className="w-4 h-4 sm:w-[18px] sm:h-[18px]" />
                </div>
                <div className="min-w-0">
                  <div className="text-xs sm:text-sm font-semibold text-white mb-0.5 truncate sm:whitespace-normal">View Review History</div>
                  <div className="text-[11px] sm:text-xs text-neutral-400 truncate sm:whitespace-normal">Inspect past findings & execution metrics</div>
                </div>
              </button>
            </div>
          </div>
          );
        })() : (
          <div
            ref={scrollContainerRef}
            onScroll={handleScroll}
            className={`chat-conversation nx-chat-scroll-container flex-1 min-h-0 min-w-0 overflow-y-auto overflow-x-hidden overscroll-y-contain overscroll-contain ${CHAT_HORIZONTAL_PADDING_CLASS} py-3.5 sm:py-6`}
          >
            <MarkdownCodeActionContext.Provider value={codeActionContextValue}>
            <div ref={messagesContentRef} className={`${CHAT_COLUMN_CONTAINER_CLASS} space-y-5 sm:space-y-6`}>
              {messages.map((msg, idx) => {
                const msgKey = msg.clientKey || msg.id;
                const isUser = msg.role === "user";
                if (isUser) {
                  const isEditingThis = editingMessageId === msg.id;

                  if (isEditingThis) {
                    return (
                      <div
                        key={msgKey}
                        className="flex flex-col items-end gap-1 scroll-mt-6 w-full min-w-0"
                      >
                        <div className="w-full max-w-[92%] md:max-w-[85%] lg:max-w-[80%] min-w-0 p-4 rounded-2xl bg-neutral-900 border border-white/30 shadow-2xl text-left">
                          <div className="flex items-center justify-between mb-2">
                            <span className="text-xs font-mono font-medium text-neutral-300">
                              Edit Message
                            </span>
                            <span className="text-[10px] text-neutral-500 font-mono">
                              Subsequent messages will be updated
                            </span>
                          </div>
                          <textarea
                            ref={editTextareaRef}
                            value={editingContent}
                            onChange={(e) => setEditingContent(e.target.value)}
                            onKeyDown={(e) => {
                              if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
                                e.preventDefault();
                                saveEditedMessage(msg.id);
                              } else if (e.key === "Escape") {
                                setEditingMessageId(null);
                                setEditError(null);
                              }
                            }}
                            rows={2}
                            disabled={isSavingEdit || isSending}
                            className="nx-composer-textarea w-full min-w-0 box-border bg-black/70 text-white border border-white/20 rounded-xl p-3 text-xs sm:text-sm font-sans resize-none focus:outline-none focus:border-white/50 leading-relaxed overflow-x-hidden block"
                            autoFocus
                          />
                          {editError && (
                            <div className="text-xs text-red-400 font-mono mt-1.5">{editError}</div>
                          )}
                          <div className="flex items-center justify-between mt-3 pt-2.5 border-t border-white/10 gap-2">
                            <span className="text-[10px] text-neutral-500 font-mono hidden sm:inline">
                              Ctrl + Enter to save, Esc to cancel
                            </span>
                            <div className="flex items-center gap-2 ml-auto">
                              <button
                                type="button"
                                disabled={isSavingEdit || isSending}
                                onClick={() => {
                                  setEditingMessageId(null);
                                  setEditError(null);
                                }}
                                className="px-3 py-1.5 rounded-lg text-xs font-mono text-neutral-300 hover:text-white hover:bg-white/10 transition-colors disabled:opacity-40"
                              >
                                Cancel
                              </button>
                              <button
                                type="button"
                                disabled={isSavingEdit || isSending || !editingContent.trim()}
                                onClick={() => saveEditedMessage(msg.id)}
                                className="px-3 py-1.5 rounded-lg text-xs font-mono bg-white text-black hover:bg-neutral-200 transition-colors font-medium disabled:opacity-40"
                              >
                                {isSavingEdit ? "Saving..." : "Save & Submit"}
                              </button>
                            </div>
                          </div>
                        </div>
                      </div>
                    );
                  }

                  const diffAttachments = (msg.attachments || []).filter(
                    (a) =>
                      a.file_type === "diff" ||
                      a.filename.endsWith(".diff") ||
                      a.filename.endsWith(".patch")
                  );
                  const otherAttachments = (msg.attachments || []).filter(
                    (a) =>
                      a.file_type !== "diff" &&
                      !a.filename.endsWith(".diff") &&
                      !a.filename.endsWith(".patch")
                  );

                  return (
                    <div
                      key={msgKey}
                      className="group flex flex-col items-end gap-1 scroll-mt-6 w-full min-w-0"
                    >
                      <div
                        className={`max-w-[92%] sm:max-w-[86%] md:max-w-[78%] lg:max-w-[74%] min-w-0 px-3.5 py-2.5 sm:px-5 sm:py-3.5 rounded-2xl text-sm sm:text-[15px] leading-relaxed ${
                          msg.status === "error"
                            ? "bg-red-950/20 text-white border border-red-500/40"
                            : "bg-white/10 text-white border border-white/20"
                        } rounded-tr-sm chat-message-content select-text shadow-sm`}
                      >

                        {diffAttachments.length > 0 && (
                          <div className="mb-2 space-y-1.5">
                            {diffAttachments.map((att) => (
                              <div
                                key={att.id}
                                className="w-full p-2.5 sm:p-3 rounded-xl bg-black/60 border border-amber-500/30 flex flex-col sm:flex-row sm:items-center justify-between gap-2.5 text-left shadow-sm"
                              >
                                <div className="flex items-center gap-2.5 min-w-0">
                                  <div className="p-2 rounded-lg bg-amber-500/10 text-amber-400 flex-shrink-0">
                                    <DiffIcon className="w-5 h-5" />
                                  </div>
                                  <div className="min-w-0">
                                    <div className="text-sm font-mono font-semibold text-white truncate max-w-[180px] sm:max-w-xs">
                                      {att.filename}
                                    </div>
                                    <div className="text-xs text-neutral-400 font-mono">
                                      Unified diff • {formatBytes(att.file_size)}
                                    </div>
                                  </div>
                                </div>
                                <div className="flex items-center gap-1.5 flex-shrink-0 self-end sm:self-auto">
                                  <button
                                    type="button"
                                    onClick={() => setPreviewAttachment(att)}
                                    className="flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white/10 hover:bg-white/20 text-white text-xs font-mono transition-colors cursor-pointer"
                                    title="Open diff preview"
                                  >
                                    <EyeIcon className="w-4 h-4 text-neutral-300" />
                                    <span>View diff</span>
                                  </button>
                                  <button
                                    type="button"
                                    onClick={() => handleDownloadAttachment(att)}
                                    className="flex items-center gap-1 px-2.5 py-1 rounded-lg bg-white/5 hover:bg-white/10 text-neutral-300 hover:text-white text-xs font-mono transition-colors cursor-pointer"
                                    title="Download diff file"
                                  >
                                    <DownloadIcon className="w-4 h-4" />
                                    <span>Download</span>
                                  </button>
                                </div>
                              </div>
                            ))}
                          </div>
                        )}

                        {otherAttachments.length > 0 && (
                          <div className="mb-2 flex flex-wrap gap-1.5">
                            {otherAttachments.map((att) => (
                              <div
                                key={att.id}
                                onClick={() => setPreviewAttachment(att)}
                                className="flex items-center gap-2 min-w-0 max-w-full px-2.5 py-1.5 rounded-lg bg-black/40 hover:bg-black/60 border border-white/15 hover:border-white/30 text-[13px] text-neutral-200 select-none shadow-sm cursor-pointer transition-colors"
                                title={`Click to preview ${att.filename}`}
                              >
                                {att.file_type === "pdf" ? (
                                  <FilePdfIcon className="w-3.5 h-3.5 text-red-400 flex-shrink-0" />
                                ) : att.file_type === "code" ? (
                                  <FileCodeIcon className="w-3.5 h-3.5 text-emerald-400 flex-shrink-0" />
                                ) : (
                                  <FileTextIcon className="w-3.5 h-3.5 text-blue-400 flex-shrink-0" />
                                )}
                                <span className="font-mono truncate max-w-[140px] sm:max-w-[200px]">
                                  {att.filename}
                                </span>
                                <span className="text-xs text-neutral-400 font-mono">
                                  {formatBytes(att.file_size)}
                                </span>
                                <button
                                  type="button"
                                  onClick={(e) => {
                                    e.stopPropagation();
                                    handleDownloadAttachment(att);
                                  }}
                                  className="p-1 rounded text-neutral-400 hover:text-white hover:bg-white/10 transition-colors ml-0.5 cursor-pointer"
                                  title="Download file"
                                >
                                  <DownloadIcon className="w-3 h-3" />
                                </button>
                              </div>
                            ))}
                          </div>
                        )}

                        <div
                          data-ask-nexarion-selectable="true"
                          data-message-id={msg.id}
                          className="whitespace-pre-wrap font-sans select-text text-sm sm:text-[15px] leading-relaxed min-w-0 max-w-full [overflow-wrap:anywhere]"
                        >
                          {msg.content}
                        </div>
                        <div className="mt-1.5 flex items-center justify-end gap-2 text-xs text-neutral-400 font-mono select-none">
                          {msg.status === "sending" && (
                            <span className="flex items-center gap-1 text-neutral-400">
                              <span className="w-1.5 h-1.5 rounded-full bg-white/60 animate-pulse" />
                              sending
                            </span>
                          )}
                          <span>
                            {new Date(msg.created_at).toLocaleTimeString([], {
                              hour: "2-digit",
                              minute: "2-digit",
                            })}
                          </span>
                        </div>
                      </div>

                      <div className="flex items-center gap-2 pr-1 opacity-90 sm:opacity-0 group-hover:opacity-100 transition-opacity">
                        {onEditMessage && (
                          <button
                            type="button"
                            disabled={isSending}
                            onClick={() => {
                              if (isSending) return;
                              setEditingMessageId(msg.id);
                              setEditingContent(msg.content);
                              setEditError(null);
                            }}
                            className="flex items-center gap-1 px-2 py-0.5 rounded text-xs font-mono text-neutral-400 hover:text-white hover:bg-white/10 transition-colors cursor-pointer disabled:opacity-40 disabled:cursor-not-allowed"
                            title={isSending ? "Cannot edit while response is generating" : "Edit this prompt"}
                            aria-label="Edit message"
                          >
                            <EditIcon className="w-3.5 h-3.5" />
                            <span>Edit</span>
                          </button>
                        )}
                        <button
                          type="button"
                          onClick={async () => {
                            try {
                              await navigator.clipboard.writeText(msg.content);
                              setCopiedMsgId(msg.id);
                              setTimeout(() => setCopiedMsgId(null), 2000);
                            } catch {

                            }
                          }}
                          className="flex items-center gap-1 px-2 py-0.5 rounded text-xs font-mono text-neutral-400 hover:text-white hover:bg-white/10 transition-colors cursor-pointer"
                          title="Copy prompt"
                        >
                          <CopyIcon className="w-3.5 h-3.5" />
                          <span>{copiedMsgId === msg.id ? "Copied" : "Copy"}</span>
                        </button>
                      </div>

                      {msg.status === "error" && (
                        <div className="flex items-center gap-2 text-xs font-mono text-red-400 mt-0.5">
                          <span className="text-[11px]">{msg.error || "Failed to deliver message."}</span>
                          {onRetryMessage && (
                            <button
                              type="button"
                              onClick={() => onRetryMessage(msg.id)}
                              className="px-2 py-0.5 rounded bg-white/10 hover:bg-white/20 text-white text-[11px] font-medium border border-white/20 transition-colors"
                            >
                              Retry
                            </button>
                          )}
                        </div>
                      )}
                    </div>
                  );
                }

                const isLatestAssistant = idx === messages.length - 1;
                const isStreamingThis = msg.status === "streaming";

                return (
                  <AssistantMessageItem
                    key={msgKey}
                    ref={isStreamingThis ? assistantStartRef : (isLatestAssistant ? latestAssistantRef : null)}
                    message={msg}
                    isLatest={isLatestAssistant}
                    isGenerating={isSending}
                    generationState={generationState}
                    generationType={diffContext ? "diff" : generationType}
                    liveStatusDetail={isStreamingThis ? liveStatusDetail : null}
                    onSelectRepoCandidate={onSelectRepoCandidate && ((repo) =>
                      onSelectRepoCandidate(repo, messages[idx - 1]?.role === "user" ? messages[idx - 1].content : undefined)
                    )}
                    onRegenerate={handleRegenerate}
                    onFeedback={handleFeedback}
                    onOpenFeedback={handleOpenFeedback}
                    onRetry={() => onRetryMessage && onRetryMessage(msg.id)}
                    onResumeInspectionJob={onResumeInspectionJob}
                    onRetryFailedInspectionJob={onRetryFailedInspectionJob}
                    onCancelInspectionJob={onCancelInspectionJob}
                    onReconnectInspectionJob={onReconnectInspectionJob}
                  />
                );
              })}

              {isSending && !messages.some((m) => m.status === "streaming") && (
                <div
                  ref={assistantStartRef}
                  className="flex gap-3.5 justify-start w-full max-w-full min-w-0 scroll-mt-6"
                >
                  <AdaptiveStatusIndicator
                    state={generationState}
                    type={diffContext ? "diff" : generationType}
                    showAvatar={true}
                    overrideMessage={liveStatusDetail}
                  />
                </div>
              )}

              <div
                ref={messagesEndRef}
                className="h-px w-full pointer-events-none opacity-0 shrink-0"
                aria-hidden="true"
              />
            </div>
            </MarkdownCodeActionContext.Provider>
          </div>
        )}

        {showJumpToLatest && messages.length > 0 && (
          <button
            id="jump-to-latest-btn"
            type="button"
            onClick={handleJumpToLatest}
            onTouchEnd={handleJumpToLatest}
            className="absolute bottom-3 right-4 sm:bottom-4 sm:right-6 z-30 flex items-center gap-1.5 px-3 py-1.5 sm:px-3.5 sm:py-1.5 min-h-[38px] rounded-full bg-neutral-900/95 hover:bg-neutral-800 text-white border border-white/20 shadow-2xl text-xs sm:text-[13px] font-mono backdrop-blur-md transition-all animate-fade-in group cursor-pointer"
            aria-label="Jump to latest message"
          >
            <span>Jump to latest</span>
            <svg
              className="w-4 h-4 text-neutral-400 group-hover:text-white transition-colors"
              fill="none"
              viewBox="0 0 24 24"
              stroke="currentColor"
            >
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M19 14l-7 7m0 0l-7-7m7 7V3" />
            </svg>
          </button>
        )}
      </div>

      <div className={`chat-composer-wrapper flex-shrink-0 shrink-0 w-full min-w-0 box-border ${CHAT_HORIZONTAL_PADDING_CLASS} py-1.5 sm:py-2.5 pb-[max(0.5rem,env(safe-area-inset-bottom))] border-t border-white/10 bg-black/85 backdrop-blur-lg z-20`}>
        <div
          className={`mx-auto w-full min-w-0 max-w-full ${
            messages.length === 0 && !isSending
              ? "md:max-w-[672px]"
              : "md:max-w-[780px] lg:max-w-[820px] md:pl-[42px] lg:pl-[46px]"
          }`}
        >
        {showDiffInput && (
          <div className="mb-2 p-2.5 sm:p-3 rounded-xl bg-neutral-900/80 border border-white/15 animate-fade-in">
            <div className="flex items-center justify-between mb-1.5">
              <span className="text-xs font-mono text-neutral-400">Attached Diff Context (Unified Diff)</span>
              <button
                onClick={() => setShowDiffInput(false)}
                className="text-neutral-500 hover:text-white text-xs p-1"
                aria-label="Close diff input"
              >
                ✕ Close
              </button>
            </div>
            <textarea
              value={diffContext}
              onChange={(e) => setDiffContext(e.target.value)}
              placeholder="Paste unified git diff here (e.g. diff --git a/... b/...)"
              rows={4}
              className="w-full bg-black/60 text-neutral-200 border border-white/10 rounded-lg p-2 text-xs font-mono resize-none focus:outline-none focus:border-white/30"
            />
          </div>
        )}

        {githubMode && !githubStatus?.connected && (
          <div className="mb-2 px-3 py-2 rounded-xl bg-white/[0.04] border border-white/15 flex flex-wrap items-center justify-between gap-2 animate-fade-in">
            <div className="flex items-center gap-2.5 min-w-0">
              <GithubIcon className="w-4 h-4 text-white flex-shrink-0" />
              <div className="text-xs text-neutral-300 leading-snug">
                {githubStatus?.connection_status === "expired" ||
                githubStatus?.connection_status === "revoked" ? (
                  <span>GitHub authorization expired or was revoked. Reconnect to inspect private repos.</span>
                ) : (
                  <span>Connect GitHub to discover and inspect your private &amp; public repositories.</span>
                )}
              </div>
            </div>
            <div className="flex items-center gap-2 flex-shrink-0">
              {onConnectGitHub && (
                <button
                  type="button"
                  disabled={isConnectingGitHub}
                  onClick={onConnectGitHub}
                  className="px-3 py-1.5 rounded-lg bg-white text-black hover:bg-neutral-200 text-xs font-semibold transition-colors cursor-pointer disabled:opacity-50"
                >
                  {isConnectingGitHub ? "Connecting..." : "Connect GitHub"}
                </button>
              )}
              {onOpenGitHubSettings && (
                <button
                  type="button"
                  onClick={onOpenGitHubSettings}
                  className="px-2.5 py-1.5 rounded-lg bg-white/5 hover:bg-white/10 text-neutral-300 hover:text-white text-xs font-mono border border-white/10 transition-colors cursor-pointer"
                >
                  Settings
                </button>
              )}
            </div>
          </div>
        )}

        <form
          onSubmit={handleSubmit}
          onDragOver={(e) => {
            e.preventDefault();
            setIsDraggingOver(true);
          }}
          onDragLeave={() => setIsDraggingOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setIsDraggingOver(false);
            if (e.dataTransfer.files) {
              handleFileSelect(e.dataTransfer.files);
            }
          }}
          className={`nx-prompt-glow-box relative flex flex-col border rounded-2xl px-2 py-1 sm:px-2.5 sm:py-1.5 shadow-2xl transition-colors ${
            isDraggingOver
              ? "nx-prompt-glow-box--dragging border-white/60 bg-white/[0.08] ring-2 ring-white/20"
              : "border-white/[0.13]"
          }`}
        >

          {attachments.length > 0 && (
            <div className="mb-2 flex flex-wrap gap-1.5 animate-fade-in">
              {attachments.map((att) => (
                <div
                  key={att.id}
                  className={`flex items-center gap-2 px-2.5 py-1.5 rounded-xl border text-xs font-mono transition-all ${
                    att.status === "error"
                      ? "bg-red-950/40 border-red-500/40 text-red-200"
                      : att.status === "uploading"
                      ? "bg-white/[0.06] border-white/20 text-neutral-300"
                      : "bg-white/10 border-white/25 text-white shadow-sm"
                  }`}
                >
                  {att.file_type === "diff" ||
                  att.filename.endsWith(".diff") ||
                  att.filename.endsWith(".patch") ? (
                    <DiffIcon className="w-[18px] h-[18px] text-amber-400 flex-shrink-0" />
                  ) : att.file_type === "pdf" ? (
                    <FilePdfIcon className="w-[18px] h-[18px] text-red-400 flex-shrink-0" />
                  ) : att.file_type === "code" ? (
                    <FileCodeIcon className="w-[18px] h-[18px] text-emerald-400 flex-shrink-0" />
                  ) : (
                    <FileTextIcon className="w-[18px] h-[18px] text-blue-400 flex-shrink-0" />
                  )}
                  <div className="flex flex-col min-w-0">
                    <span className="truncate max-w-[140px] sm:max-w-[200px] font-medium leading-tight">
                      {att.filename}
                    </span>
                    <span className="text-[10px] text-neutral-400 leading-tight">
                      {att.status === "uploading"
                        ? "Processing..."
                        : att.status === "error"
                        ? att.error || "Error"
                        : `${formatBytes(att.file_size)}${att.page_count ? ` • ${att.page_count} pgs` : ""}`}
                    </span>
                  </div>

                  {att.status === "uploading" && (
                    <div className="w-3.5 h-3.5 border-2 border-white/20 border-t-white rounded-full animate-spin flex-shrink-0 ml-1" />
                  )}

                  {att.status === "error" && att.file && (
                    <button
                      type="button"
                      onClick={() => handleRetryAttachment(att)}
                      className="text-[10px] px-1.5 py-0.5 rounded bg-red-500/20 hover:bg-red-500/40 text-red-300 transition-colors"
                    >
                      Retry
                    </button>
                  )}

                  <button
                    type="button"
                    onClick={() => handleRemoveAttachment(att.id)}
                    className="p-0.5 text-neutral-400 hover:text-white rounded transition-colors ml-0.5"
                    aria-label={`Remove ${att.filename}`}
                  >
                    <CloseIcon className="w-3.5 h-3.5" />
                  </button>
                </div>
              ))}
            </div>
          )}

          {(githubMode || showDiffInput || diffContext) && (
            <div className="mb-1.5 flex flex-wrap items-center gap-1.5 px-0.5">
              {githubMode && (
                <div
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/12 border border-white/25 text-white text-xs font-medium shadow-sm animate-fade-in"
                  role="status"
                  aria-label="GitHub integration enabled"
                >
                  <GithubIcon className="w-3.5 h-3.5 text-white flex-shrink-0" />
                  <span>GitHub</span>
                  {activeRepoContext && (
                    <span className="hidden sm:inline text-[11px] text-neutral-300 font-mono truncate max-w-[140px]">
                      • {activeRepoContext.repository_full_name.split("/").pop()}
                    </span>
                  )}
                  <span
                    className={`w-1.5 h-1.5 rounded-full flex-shrink-0 ${
                      githubStatus?.connected
                        ? "bg-emerald-400"
                        : githubStatus?.connection_status === "expired" ||
                          githubStatus?.connection_status === "revoked"
                        ? "bg-amber-400"
                        : "bg-neutral-400"
                    }`}
                    title={
                      githubStatus?.connected
                        ? `Connected as ${githubStatus.username || "GitHub user"}`
                        : "Not connected"
                    }
                  />
                  {onToggleGitHubMode && (
                    <button
                      type="button"
                      onClick={() => onToggleGitHubMode(false)}
                      className="p-0.5 rounded-full text-neutral-300 hover:text-white hover:bg-white/15 focus:outline-none focus:ring-1 focus:ring-white/40 transition-colors cursor-pointer"
                      aria-label="Remove GitHub integration"
                      title="Remove GitHub mode"
                    >
                      <CloseIcon className="w-3 h-3" />
                    </button>
                  )}
                </div>
              )}

              {(showDiffInput || diffContext) && (
                <button
                  type="button"
                  onClick={() => setShowDiffInput(!showDiffInput)}
                  className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full bg-white/10 text-white border border-white/20 text-xs font-mono transition-colors cursor-pointer"
                  title="Toggle code diff panel"
                >
                  <CodeIcon className="w-3.5 h-3.5 flex-shrink-0" />
                  <span>{diffContext ? "Diff Attached" : "Diff"}</span>
                </button>
              )}
            </div>
          )}

          <div className="flex flex-col w-full min-w-0 gap-0.5">
            <div className="w-full min-w-0">
              <textarea
                ref={textareaRef}
                value={input}
                onChange={(e) => {
                  const nextVal = e.target.value;
                  setInput(nextVal);
                  adjustTextareaHeight(nextVal);
                  if (nextVal.trim().length > 0) {
                    sharedNexarionEmotionStore.dispatch({ type: "USER_TYPING", text: nextVal });
                  } else {
                    sharedNexarionEmotionStore.dispatch({ type: "USER_STOPPED_TYPING" });
                  }
                }}
                onFocus={() => {
                  sharedNexarionEmotionStore.dispatch({ type: "USER_INTERACTION" });
                }}
                onPaste={(e) => {
                  const target = e.currentTarget;
                  requestAnimationFrame(() => adjustTextareaHeight(target.value));
                }}
                onKeyDown={handleKeyDown}
                onCompositionStart={() => {
                  isComposingRef.current = true;
                }}
                onCompositionEnd={(e) => {
                  isComposingRef.current = false;
                  adjustTextareaHeight(e.currentTarget.value);
                }}
                placeholder={
                  githubMode
                    ? activeRepoContext
                      ? `Ask Nexarion about ${activeRepoContext.repository_full_name}...`
                      : "Ask Nexarion about your GitHub repositories..."
                    : attachments.length > 0
                    ? `Ask Nexarion about ${attachments.map((a) => a.filename).join(", ")}...`
                    : "Ask Nexarion about your code..."
                }
                rows={1}
                disabled={isSending}
                className="nx-composer-textarea w-full min-w-0 box-border bg-transparent text-white placeholder-neutral-500 placeholder:truncate font-sans text-sm sm:text-[15px] leading-6 px-2 py-2.5 sm:py-3 min-h-[44px] sm:min-h-[48px] resize-none focus:outline-none overflow-x-hidden block"
              />
            </div>

            <div className="flex items-center justify-between gap-2 w-full min-w-0">
              <div className="flex items-center gap-2 min-w-0">
                <div className="relative flex items-center flex-shrink-0">
                  <button
                    type="button"
                    data-plus-menu-trigger="true"
                    onClick={() => setIsPlusMenuOpen((prev) => !prev)}
                    disabled={isSending}
                    className={`w-8 h-8 sm:w-9 sm:h-9 rounded-full flex items-center justify-center transition-colors cursor-pointer flex-shrink-0 border ${
                      isPlusMenuOpen
                        ? "bg-white/20 text-white border-white/30"
                        : "bg-white/[0.06] hover:bg-white/15 text-neutral-300 hover:text-white border-white/10"
                    }`}
                    title="Add tools & integrations"
                    aria-label="Open integrations menu"
                    aria-expanded={isPlusMenuOpen}
                    aria-haspopup="menu"
                  >
                    <PlusIcon className={`w-4 h-4 sm:w-[17px] sm:h-[17px] transition-transform duration-150 ${isPlusMenuOpen ? "rotate-45" : ""}`} />
                  </button>

                  <ComposerIntegrationsMenu
                    isOpen={isPlusMenuOpen}
                    onClose={() => setIsPlusMenuOpen(false)}
                    githubEnabled={githubMode}
                    githubConnected={Boolean(githubStatus?.connected)}
                    hasDiffAttached={Boolean(showDiffInput || diffContext)}
                    attachmentsCount={attachments.length}
                    onToggleGitHub={() => {
                      if (onToggleGitHubMode) {
                        onToggleGitHubMode(!githubMode);
                      }
                    }}
                    onTriggerAttachFile={() => fileInputRef.current?.click()}
                    onToggleAttachDiff={() => setShowDiffInput((prev) => !prev)}
                  />

                  <input
                    ref={fileInputRef}
                    type="file"
                    accept=".pdf,.txt,.diff,.patch,.py,.js,.ts,.tsx,.json,.yaml,.yml,.md,text/*,application/pdf"
                    multiple
                    className="hidden"
                    onChange={(e) => {
                      if (e.target.files) {
                        handleFileSelect(e.target.files);
                        e.target.value = "";
                      }
                    }}
                  />
                </div>
              </div>

              <div className="flex items-center gap-2 flex-shrink-0">
                {input.length >= 2000 && (
                  <span className="text-[11px] font-mono text-neutral-400 tabular-nums select-none">
                    {input.length.toLocaleString()} chars
                  </span>
                )}
                {isSending ? (
                  <button
                    type="button"
                    onClick={onStopGeneration}
                    className="w-9 h-9 sm:w-10 sm:h-10 rounded-full bg-white text-black hover:bg-neutral-200 active:scale-95 transition-all duration-200 flex items-center justify-center cursor-pointer"
                    title="Stop generating"
                    aria-label="Stop generation"
                  >
                    <StopSquareIcon className="w-4 h-4 sm:w-[18px] sm:h-[18px] text-black" />
                  </button>
                ) : (
                  <button
                    type="submit"
                    disabled={!input.trim() || attachments.some((a) => a.status === "uploading")}
                    className="w-8 h-8 sm:w-9 sm:h-9 rounded-full bg-white text-black hover:bg-neutral-200 active:scale-95 disabled:opacity-30 disabled:cursor-not-allowed disabled:hover:bg-white disabled:active:scale-100 transition-all duration-200 flex items-center justify-center font-medium cursor-pointer"
                    title="Send message (Enter)"
                    aria-label="Send message"
                  >
                    <ArrowUpIcon className="w-4 h-4 sm:w-[17px] sm:h-[17px] text-black" />
                  </button>
                )}
              </div>
            </div>
          </div>
        </form>

        <div className="hidden sm:flex items-center justify-between mt-1.5 px-2 text-[10.5px] text-neutral-400/75 font-mono">
          <span>Enter to send · Shift + Enter for new line</span>
        </div>
        </div>
      </div>

      <AskNexarionSelectionHandler
        containerRef={scrollContainerRef}
        conversationId={conversation?.id}
        disabled={isSending || !conversation}
        onSubmitQuestion={({ question, selectedText, messageId }) => {
          void onSendMessage(
            question,
            undefined,
            selectedModel.provider,
            selectedModel.model,
            undefined,
            selectedText,
            messageId
          );
        }}
      />

      <FilePreviewModal
        attachment={previewAttachment}
        isOpen={Boolean(previewAttachment)}
        onClose={() => setPreviewAttachment(null)}
        onDownload={handleDownloadAttachment}
      />

      <FeedbackModal
        isOpen={Boolean(feedbackTarget)}
        onClose={() => setFeedbackTarget(null)}
        onSubmit={handleSubmitFeedback}
        messageId={feedbackTarget?.messageId || ""}
        reportedResponse={feedbackTarget?.content || ""}
      />
    </div>
  );
});
AIConversationWorkspace.displayName = "AIConversationWorkspace";

const AssistantMessageItem = React.memo(
  React.forwardRef<
    HTMLDivElement,
    {
      message: Message;
      isLatest?: boolean;
      isGenerating?: boolean;
      generationState?: GenerationState;
      generationType?: GenerationType;
      liveStatusDetail?: string | null;
      onSelectRepoCandidate?: (repo: GitHubRepo) => void;
      onRegenerate: (messageId: string) => void;
      onFeedback: (messageId: string, feedback: "helpful" | "unhelpful" | null) => void;
      onOpenFeedback?: (messageId: string, content: string) => void;
      onRetry?: () => void;
      onResumeInspectionJob?: (jobId: string) => void;
      onRetryFailedInspectionJob?: (jobId: string) => void;
      onCancelInspectionJob?: (jobId: string) => void;
      onReconnectInspectionJob?: (jobId: string) => void;
    }
  >(
    (
      {
        message,
        isLatest = false,
        isGenerating,
        generationState = "thinking",
        generationType = "chat",
        liveStatusDetail = null,
        onSelectRepoCandidate,
        onRegenerate,
        onFeedback,
        onOpenFeedback,
        onRetry,
        onResumeInspectionJob,
        onRetryFailedInspectionJob,
        onCancelInspectionJob,
        onReconnectInspectionJob,
      },
      ref
    ) => {
      const contentRef = useRef<HTMLDivElement | null>(null);

      const isStreaming = message.status === "streaming";
      const isError = message.status === "error";
      // The report export includes its own metadata. In chat the audit card already shows it.
      const displayContent = message.inspectionJob
        ? message.content.replace(
            /^# Repository Inspection: [^\n]+\n+(?:- \*\*(?:Branch|Commit|Inspection Job Status):\*\* [^\n]+\n+)*(?:Starting durable repository inspection\.\.\.)?/,
            ""
          )
        : message.content;
      const hasContent = Boolean(displayContent?.trim());
      const hasCandidates = Boolean(message.repoCandidates && message.repoCandidates.length > 0);
      const hasInspectionJob = Boolean(message.inspectionJob);
      const useCardSurface = hasCandidates && !hasInspectionJob;

      return (
        <div
          ref={ref}
          className="group flex flex-col md:flex-row gap-1.5 md:gap-2.5 lg:gap-3.5 justify-start w-full max-w-full min-w-0 scroll-mt-6"
        >
          <div
            data-ask-nexarion-ignore="true"
            className="hidden md:flex md:w-8 md:h-8 items-center justify-center flex-shrink-0 mt-0.5 select-none"
          >
            {isLatest ? (
              <NexarionMascot useLiveStore={true} size={26} className="text-white" />
            ) : (
              <LogoIcon size={24} />
            )}
          </div>

          <div
            data-ask-nexarion-ignore="true"
            className="flex md:hidden items-center gap-2 px-0.5 min-h-[24px] select-none"
          >
            {isLatest ? (
              <NexarionMascot useLiveStore={true} className="w-5 h-5 sm:w-[22px] sm:h-[22px] text-white" />
            ) : (
              <LogoIcon className="w-5 h-5 sm:w-[22px] sm:h-[22px]" />
            )}
            <span className="text-xs sm:text-[13px] font-medium text-neutral-300 leading-none tracking-wide">
              Nexarion
            </span>
          </div>

          <div className="flex flex-col flex-1 min-w-0 w-full max-w-full">
            {isStreaming && !hasContent && !hasInspectionJob ? (
              <AdaptiveStatusIndicator
                state={generationState}
                type={generationType}
                showAvatar={false}
                overrideMessage={liveStatusDetail}
              />
            ) : (
              <div
                ref={contentRef}
                className={`chat-message-content select-text min-w-0 w-full max-w-full ${
                  isError && !hasInspectionJob
                    ? "px-3.5 py-3 sm:px-4 sm:py-3.5 rounded-2xl rounded-tl-sm text-[14.5px] md:text-[15.25px] leading-[1.65] bg-red-950/20 text-neutral-200 border border-red-500/30"
                    : useCardSurface
                    ? "px-3 py-2.5 sm:px-4 sm:py-3 md:px-4 md:py-3.5 lg:px-5 lg:py-4 rounded-2xl rounded-tl-sm text-[14.5px] md:text-[15.25px] leading-[1.65] md:leading-[1.68] bg-[#0B0B0D]/90 text-neutral-200 border border-white/[0.11]"
                    : "pt-0.5 text-[15px] md:text-[15.5px] leading-[1.7] text-neutral-100"
                }`}
              >
                {message.repoMeta && !hasInspectionJob && (
                  <div className="mb-3">
                    <RepositoryHeading {...message.repoMeta} />
                  </div>
                )}

                {message.inspectionJob && (
                  <InspectionJobCard
                    job={message.inspectionJob}
                    connectionLost={message.connectionLost}
                    onResume={onResumeInspectionJob}
                    onRetryFailed={onRetryFailedInspectionJob}
                    onCancel={onCancelInspectionJob}
                    onReconnect={onReconnectInspectionJob}
                  />
                )}

                {hasContent && (
                  <div
                    data-ask-nexarion-selectable={!isStreaming ? "true" : undefined}
                    data-message-id={message.id}
                    className="min-w-0 w-full max-w-full"
                  >
                    <MarkdownContent content={displayContent} isStreaming={isStreaming} />
                    {isStreaming && !hasInspectionJob && (
                      <span className="inline-block w-1.5 h-3.5 bg-white/80 ml-0.5 align-middle animate-pulse" />
                    )}
                  </div>
                )}

                {hasCandidates && onSelectRepoCandidate && (
                  <div
                    data-ask-nexarion-ignore="true"
                    className="mt-3 pt-3 border-t border-white/10 grid grid-cols-1 sm:grid-cols-2 gap-2"
                  >
                    {message.repoCandidates!.map((repo) => (
                      <button
                        key={repo.full_name}
                        type="button"
                        disabled={isGenerating}
                        onClick={() => onSelectRepoCandidate(repo)}
                        className="flex flex-col items-start min-w-0 max-w-full p-3 rounded-xl bg-white/[0.03] hover:bg-white/[0.08] border border-white/10 hover:border-white/25 text-left transition-colors cursor-pointer disabled:opacity-50"
                      >
                        <div className="w-full flex items-center justify-between gap-2">
                          <span className="text-sm font-medium text-white [overflow-wrap:anywhere]">
                            {repo.full_name}
                          </span>
                          <span className="text-xs text-neutral-400 flex-shrink-0">
                            {repo.private ? "Private" : "Public"}
                          </span>
                        </div>
                        {repo.description && (
                          <span className="text-[13px] text-neutral-400 line-clamp-2 mt-1">
                            {repo.description}
                          </span>
                        )}
                        <div className="flex flex-wrap items-center gap-2 mt-1.5 text-xs text-neutral-400 [overflow-wrap:anywhere]">
                          <span>{repo.default_branch}</span>
                          {repo.language && <span>• {repo.language}</span>}
                        </div>
                      </button>
                    ))}
                  </div>
                )}

                {isError && !hasInspectionJob && (
                  <div
                    data-ask-nexarion-ignore="true"
                    className={`${
                      hasContent ? "mt-3 pt-3 border-t border-white/10" : ""
                    } flex items-center justify-between gap-3 text-xs`}
                  >
                    <div className="flex items-center gap-2 min-w-0">
                      <span className="w-2 h-2 rounded-full bg-red-400 flex-shrink-0" />
                      <span className="text-red-200 font-sans leading-relaxed">
                        {message.error ||
                          "Something went wrong while generating your response. Please try again."}
                      </span>
                    </div>
                    {onRetry && (
                      <button
                        type="button"
                        disabled={isGenerating}
                        onClick={onRetry}
                        className="px-2.5 py-1 rounded-lg bg-white/10 hover:bg-white/20 text-white text-[11px] font-mono border border-white/20 transition-colors flex-shrink-0 cursor-pointer disabled:opacity-50"
                      >
                        Retry
                      </button>
                    )}
                  </div>
                )}

                {(!isStreaming || (!hasInspectionJob && !message.repoMeta)) && <div
                  data-ask-nexarion-ignore="true"
                  className="mt-2 flex items-center justify-between text-xs text-neutral-500 select-none"
                >
                  {isStreaming ? (
                    <span className="flex items-center gap-1.5 text-neutral-400">
                      <span className="w-1.5 h-1.5 rounded-full bg-white/70 animate-pulse" />
                      <span>
                        {generationType === "diff"
                          ? "Drafting review..."
                          : generationType === "review"
                          ? "Aggregating findings..."
                          : "Writing response..."}
                      </span>
                    </span>
                  ) : (
                    <span />
                  )}
                  <span>
                    {new Date(message.created_at).toLocaleTimeString([], {
                      hour: "2-digit",
                      minute: "2-digit",
                    })}
                  </span>
                </div>}
              </div>
            )}

            {!isStreaming && !isError && hasContent && (
              <div
                className={`${
                  isLatest
                    ? "opacity-95 sm:opacity-80 group-hover:opacity-100"
                    : "opacity-95 sm:opacity-0 group-hover:opacity-100"
                } group-focus-within:opacity-100 focus-within:opacity-100 transition-opacity duration-150 pl-0.5 min-h-[30px] flex items-center`}
              >
                <MessageActionToolbar
                  content={message.content}
                  feedback={message.feedback}
                  isGenerating={isGenerating}
                  onRegenerate={() => onRegenerate(message.id)}
                  onFeedback={(fb) => onFeedback(message.id, fb)}
                  onCopy={() => sharedNexarionEmotionStore.dispatch({ type: "RESPONSE_COPIED" })}
                  onOpenFeedbackModal={
                    onOpenFeedback ? () => onOpenFeedback(message.id, message.content) : undefined
                  }
                  contentRef={contentRef}
                />
              </div>
            )}
          </div>
        </div>
      );
    }
  ),
  (prev, next) =>
    prev.message === next.message &&
    prev.isLatest === next.isLatest &&
    prev.isGenerating === next.isGenerating &&
    prev.generationState === next.generationState &&
    prev.generationType === next.generationType &&
    prev.liveStatusDetail === next.liveStatusDetail &&
    prev.onSelectRepoCandidate === next.onSelectRepoCandidate &&
    prev.onRegenerate === next.onRegenerate &&
    prev.onFeedback === next.onFeedback &&
    prev.onOpenFeedback === next.onOpenFeedback
);
AssistantMessageItem.displayName = "AssistantMessageItem";
