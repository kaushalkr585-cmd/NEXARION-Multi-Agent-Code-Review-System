import React, { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type {
  AgentConfig,
  Attachment,
  ChatMode,
  Conversation,
  ConversationRepoContext,
  GenerationState,
  GenerationType,
  GitHubRepo,
  GitHubStatus,
  InspectionJob,
  Message,
  NavView,
  OverviewMetrics,
  PullRequest,
  ProviderStatusResponse,
  Review,
  User,
  WaveState,
} from "./types";
import {
  agentApi,
  authApi,
  clearToken,
  conversationApi,
  feedbackApi,
  githubApi,
  inspectionApi,
  overviewApi,
  prApi,
  providerApi,
  reviewApi,
  sanitizeErrorMessage,
  setToken,
} from "./services/api";

import { Sidebar } from "./components/layout/Sidebar";
import { AIConversationWorkspace } from "./components/chat/AIConversationWorkspace";
import { OverviewPage } from "./pages/OverviewPage";
import { AuditDashboardPage } from "./pages/AuditDashboardPage";
import { PullRequestsPage } from "./pages/PullRequestsPage";
import { AgentsPage } from "./pages/AgentsPage";
import { HistoryPage } from "./pages/HistoryPage";
import { SettingsPage, type AccountSectionKey } from "./pages/SettingsPage";
import { AdminFeedbackPage } from "./pages/AdminFeedbackPage";
import { ReviewComposerModal } from "./components/reviews/ReviewComposerModal";
import { ReviewDetailModal } from "./components/reviews/ReviewDetailModal";
import { AuthModal } from "./components/modals/AuthModal";
import { ResourceModal, type ResourceType } from "./components/modals/ResourceModal";
import { GitHubPrPickerModal } from "./components/github/GitHubPrPickerModal";
import { ChatSearchModal } from "./components/chat/ChatSearchModal";
import { BackIcon, CloseIcon, CodeIcon, MenuIcon, PlusIcon, SearchIcon, SettingsIcon } from "./components/icons/Icons";
import { hasUserBeenWelcomed, markUserWelcomed } from "./components/chat/greetings";
import { useDocumentTitle } from "./hooks/useDocumentTitle";
import { getViewFromPath, getPathFromView } from "./utils/router";
import { sharedNexarionEmotionStore } from "./components/mascot/nexarionEmotionEngine";

const createClientRequestId = (): string => {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  return `req-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
};

const matchesStreamAssistant = (
  msg: Message,
  asstTempId: string,
  canonicalAsstId?: string,
  generationId?: string
): boolean =>
  msg.clientKey === asstTempId ||
  msg.id === asstTempId ||
  Boolean(canonicalAsstId && msg.id === canonicalAsstId) ||
  Boolean(generationId && msg.generation_id === generationId);

export const App: React.FC = () => {

  const initialRoute = useMemo(() => {
    if (typeof window === "undefined") return { view: "chat" as NavView };
    return getViewFromPath(window.location.pathname);
  }, []);

  const [currentView, setCurrentView] = useState<NavView>(initialRoute.view);
  const [navHistory, setNavHistory] = useState<Array<{ view: NavView; conversationId?: string }>>([]);
  const setWaveState = useCallback(
    (_nextState: WaveState | ((current: WaveState) => WaveState)) => {
      void _nextState;
    },
    []
  );
  const [generationState, setGenerationState] = useState<GenerationState>("idle");
  const [generationType, setGenerationType] = useState<GenerationType>("chat");
  const [isMobileNavOpen, setIsMobileNavOpen] = useState(false);
  const [isMobileMenuOpen, setIsMobileMenuOpen] = useState(false);
  const [adminNewFeedbackCount, setAdminNewFeedbackCount] = useState(0);
  const [isSidebarCollapsed, setIsSidebarCollapsed] = useState<boolean>(() => {
    try {
      return localStorage.getItem("nexarion_sidebar_collapsed") === "true";
    } catch {
      return false;
    }
  });

  const handleToggleSidebarCollapse = () => {
    setIsSidebarCollapsed((prev) => {
      const next = !prev;
      try {
        localStorage.setItem("nexarion_sidebar_collapsed", String(next));
      } catch {

      }
      return next;
    });
  };

  const [sidebarWidth, setSidebarWidth] = useState<number>(() => {
    try {
      const saved = localStorage.getItem("nexarion_sidebar_width");
      if (saved) {
        const parsed = parseInt(saved, 10);
        if (parsed >= 220 && parsed <= 420) return parsed;
      }
    } catch {}
    return 240;
  });

  const handleResizeSidebarWidth = useCallback((width: number) => {
    setSidebarWidth(width);
    document.documentElement.style.setProperty("--sidebar-width", `${width}px`);
    try {
      localStorage.setItem("nexarion_sidebar_width", String(width));
    } catch {}
  }, []);

  // Sync CSS variable on mount and when sidebar collapses/expands
  useEffect(() => {
    const effectiveWidth = isSidebarCollapsed ? 64 : sidebarWidth;
    document.documentElement.style.setProperty("--sidebar-width", `${effectiveWidth}px`);
  }, [isSidebarCollapsed, sidebarWidth]);
  const [isAuthChecking, setIsAuthChecking] = useState<boolean>(true);

  const [user, setUser] = useState<User | null>(() => {
    try {
      const cached = sessionStorage.getItem("nexarion_user_cache");
      return cached ? JSON.parse(cached) : null;
    } catch {
      return null;
    }
  });
  const [conversations, setConversations] = useState<Conversation[]>(() => {
    try {
      const cached = sessionStorage.getItem("nexarion_conversations_cache");
      return cached ? JSON.parse(cached) : [];
    } catch {
      return [];
    }
  });
  const [isLoadingConversations, setIsLoadingConversations] = useState<boolean>(false);
  const [activeConversationId, setActiveConversationId] = useState<string | undefined>(
    initialRoute.conversationId
  );
  const activeConvIdRef = useRef<string | undefined>(initialRoute.conversationId);
  const activeSelectionVersionRef = useRef(0);

  useEffect(() => {
    activeConvIdRef.current = activeConversationId;
  }, [activeConversationId]);

  const [activeConversation, setActiveConversation] = useState<Conversation | null>(null);
  const [isLoadingActiveConversation, setIsLoadingActiveConversation] = useState(false);
  const [reviews, setReviews] = useState<Review[]>(() => {
    try {
      const cached = sessionStorage.getItem("nexarion_reviews_cache");
      return cached ? JSON.parse(cached) : [];
    } catch {
      return [];
    }
  });
  const [pullRequests, setPullRequests] = useState<PullRequest[]>(() => {
    try {
      const cached = sessionStorage.getItem("nexarion_prs_cache");
      return cached ? JSON.parse(cached) : [];
    } catch {
      return [];
    }
  });
  const lastPrFetchRef = useRef<number>(0);
  const [overviewMetrics, setOverviewMetrics] = useState<OverviewMetrics | null>(null);
  const [isOverviewLoading, setIsOverviewLoading] = useState<boolean>(false);
  const [overviewError, setOverviewError] = useState<string | null>(null);
  const [isPrsLoading, setIsPrsLoading] = useState<boolean>(false);
  const [prsError, setPrsError] = useState<string | null>(null);
  const [reviewingPrNumber, setReviewingPrNumber] = useState<string | null>(null);
  const [agents, setAgents] = useState<AgentConfig[]>([]);
  const [agentToast, setAgentToast] = useState<{ message: string; type: "error" | "success" } | null>(null);
  const agentToggleSeqRef = useRef<Map<string, number>>(new Map());
  const agentToastTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [providerStatus, setProviderStatus] = useState<ProviderStatusResponse | null>(null);

  const [isComposerOpen, setIsComposerOpen] = useState(false);
  const [composerInitialDiff, setComposerInitialDiff] = useState<string>("");
  const [composerTitle, setComposerTitle] = useState<string>("");
  const [composerRepo, setComposerRepo] = useState<string>("");
  const [isComposerLoadingDiff, setIsComposerLoadingDiff] = useState<boolean>(false);
  const [composerDiffError, setComposerDiffError] = useState<string | null>(null);
  const prDiffFetchRef = useRef<(() => void) | null>(null);
  const [selectedReview, setSelectedReview] = useState<Review | null>(null);
  const [isDetailOpen, setIsDetailOpen] = useState(false);
  const [isReviewDetailLoading, setIsReviewDetailLoading] = useState(false);
  const [reviewDetailError, setReviewDetailError] = useState<string | null>(null);
  const reviewDetailRequestRef = useRef(0);
  const [isAuthOpen, setIsAuthOpen] = useState(false);
  const [authNotice, setAuthNotice] = useState<string | null>(null);
  const [pendingReauthToken, setPendingReauthToken] = useState<string | null>(null);
  const [pendingReauthError, setPendingReauthError] = useState<string | null>(null);
  const [settingsSection, setSettingsSection] = useState<AccountSectionKey>("all");
  const [activeResource, setActiveResource] = useState<ResourceType | null>(null);
  const [isGitHubModalOpen, setIsGitHubModalOpen] = useState(false);
  const [isSearchOpen, setIsSearchOpen] = useState(false);
  const [githubMode, setGithubMode] = useState<boolean>(false);
  const [githubStatus, setGithubStatus] = useState<GitHubStatus | null>(null);
  const [isConnectingGitHub, setIsConnectingGitHub] = useState(false);
  const [activeRepoContext, setActiveRepoContext] = useState<ConversationRepoContext | null>(null);
  const [liveStatusDetail, setLiveStatusDetail] = useState<string | null>(null);
  const conversationModesRef = useRef<Map<string, ChatMode>>(new Map());
  const conversationCacheRef = useRef<Map<string, Conversation>>(new Map());
  const repoContextCacheRef = useRef<Map<string, ConversationRepoContext | null>>(new Map());
  const inspectionStreamControllersRef = useRef<Map<string, AbortController>>(new Map());

  const applyInspectionJobToState = useCallback(
    (job: InspectionJob, options?: { connectionLost?: boolean; targetConvId?: string; streamingSections?: boolean }) => {
      const targetConv = options?.targetConvId || job.conversation_id;
      const isTerminal =
        job.status === "COMPLETED" ||
        job.status === "PARTIAL" ||
        job.status === "FAILED" ||
        job.status === "CANCELLED";

      setActiveConversation((prev) => {
        if (!prev || prev.id !== targetConv) return prev;
        const msgs = prev.messages || [];
        let matched = false;
        const nextMsgs = msgs.map((m, idx) => {
          const isMatch =
            (job.message_id && m.id === job.message_id) ||
            m.inspectionJob?.id === job.id ||
            (m.role === "assistant" && idx === msgs.length - 1 && m.status === "streaming");
          if (!isMatch) return m;
          matched = true;
          // The main chat stream delivers section text separately from progress snapshots.
          const nextContent = options?.streamingSections && !isTerminal
            ? m.content
            : job.final_report || m.content;
          const nextStatus: Message["status"] = isTerminal
            ? job.status === "FAILED" && !(nextContent || "").trim()
              ? "error"
              : "sent"
            : "streaming";
          return {
            ...m,
            clientKey: m.clientKey || (m.id.startsWith("temp-") ? m.id : undefined),
            id: job.message_id && m.id.startsWith("temp-") ? job.message_id : m.id,
            content: nextContent,
            status: nextStatus,
            error:
              job.status === "FAILED" && !(nextContent || "").trim()
                ? job.error_message || "Repository inspection failed."
                : undefined,
            inspectionJob: job,
            connectionLost: options?.connectionLost ?? false,
            repoMeta: {
              repository: job.repository,
              branch: job.branch,
              commit_sha: job.commit_sha || null,
            },
          };
        });
        if (!matched) {
          nextMsgs.push({
            id: job.message_id || `job-${job.id}`,
            conversation_id: targetConv,
            role: "assistant",
            content: job.final_report || "",
            status: isTerminal ? "sent" : "streaming",
            inspectionJob: job,
            connectionLost: options?.connectionLost ?? false,
            repoMeta: {
              repository: job.repository,
              branch: job.branch,
              commit_sha: job.commit_sha || null,
            },
            created_at: job.created_at || new Date().toISOString(),
          });
        }
        return { ...prev, messages: nextMsgs };
      });
    },
    []
  );

  const tailInspectionJob = useCallback(
    async (jobId: string, convId: string, afterSeq = 0) => {
      const prevCtrl = inspectionStreamControllersRef.current.get(jobId);
      if (prevCtrl) prevCtrl.abort();
      const ctrl = new AbortController();
      inspectionStreamControllersRef.current.set(jobId, ctrl);
      let cursor = afterSeq;

      for (let attempt = 0; attempt < 3; attempt++) {
        if (ctrl.signal.aborted) break;
        let finishedCleanly = false;
        let lastKnownStatus: string | undefined;
        await inspectionApi
          .streamJobEvents(jobId, cursor, {
            signal: ctrl.signal,
            onInspectionJob: ({ job, seq }) => {
              if (typeof seq === "number" && seq > cursor) cursor = seq;
              lastKnownStatus = job.status;
              applyInspectionJobToState(job, { connectionLost: false, targetConvId: convId });
              if (job.status === "PENDING" || job.status === "RUNNING") {
                sharedNexarionEmotionStore.dispatch({ type: "EVALUATION_STARTED" });
              } else if (job.status === "COMPLETED") {
                sharedNexarionEmotionStore.dispatch({ type: "EVALUATION_SUCCEEDED" });
              } else if (job.status === "FAILED") {
                sharedNexarionEmotionStore.dispatch({ type: "EVALUATION_FAILED" });
              }
              if (
                job.status === "COMPLETED" ||
                job.status === "PARTIAL" ||
                job.status === "FAILED" ||
                job.status === "CANCELLED"
              ) {
                finishedCleanly = true;
                setLiveStatusDetail(null);
                setIsSendingMessage(false);
                setGenerationState(job.status === "FAILED" ? "error" : "completed");
                setWaveState("idle");
              }
            },
            onHeartbeat: ({ last_seq }) => {
              if (typeof last_seq === "number" && last_seq > cursor) cursor = last_seq;
            },
            onError: () => {
              // Fall through to snapshot fetch + retry
            },
          })
          .catch(() => {});

        if (finishedCleanly || ctrl.signal.aborted) break;

        try {
          const snap = await inspectionApi.getJob(jobId);
          lastKnownStatus = snap.job.status;
          applyInspectionJobToState(snap.job, {
            connectionLost:
              snap.job.status === "PENDING" || snap.job.status === "RUNNING",
            targetConvId: convId,
          });
          if (
            snap.job.status === "COMPLETED" ||
            snap.job.status === "PARTIAL" ||
            snap.job.status === "FAILED" ||
            snap.job.status === "CANCELLED"
          ) {
            setLiveStatusDetail(null);
            setIsSendingMessage(false);
            setGenerationState(snap.job.status === "FAILED" ? "error" : "completed");
            setWaveState("idle");
            break;
          }
        } catch {
          break;
        }

        if (lastKnownStatus === "PENDING" || lastKnownStatus === "RUNNING") {
          await new Promise((r) => setTimeout(r, 1500 * (attempt + 1)));
        } else {
          break;
        }
      }

      if (inspectionStreamControllersRef.current.get(jobId) === ctrl) {
        inspectionStreamControllersRef.current.delete(jobId);
      }
    },
    [applyInspectionJobToState]
  );

  const handleResumeInspectionJob = useCallback(
    async (jobId: string) => {
      try {
        const res = await inspectionApi.resumeJob(jobId);
        applyInspectionJobToState(res.job, { connectionLost: false });
        setIsSendingMessage(true);
        setGenerationState("reviewing");
        void tailInspectionJob(jobId, res.job.conversation_id, 0);
      } catch (err) {
        console.warn("Failed to resume inspection job:", err);
      }
    },
    [applyInspectionJobToState, tailInspectionJob]
  );

  const handleRetryFailedInspectionJob = useCallback(
    async (jobId: string) => {
      try {
        const res = await inspectionApi.retryFailed(jobId);
        applyInspectionJobToState(res.job, { connectionLost: false });
        setIsSendingMessage(true);
        setGenerationState("reviewing");
        void tailInspectionJob(jobId, res.job.conversation_id, 0);
      } catch (err) {
        console.warn("Failed to retry inspection stage:", err);
      }
    },
    [applyInspectionJobToState, tailInspectionJob]
  );

  const handleCancelInspectionJob = useCallback(
    async (jobId: string) => {
      const ctrl = inspectionStreamControllersRef.current.get(jobId);
      if (ctrl) ctrl.abort();
      try {
        const res = await inspectionApi.cancelJob(jobId);
        applyInspectionJobToState(res.job, { connectionLost: false });
        setLiveStatusDetail(null);
        setIsSendingMessage(false);
        setGenerationState("cancelled");
        setWaveState("idle");
      } catch (err) {
        console.warn("Failed to cancel inspection job:", err);
      }
    },
    [applyInspectionJobToState]
  );

  const handleReconnectInspectionJob = useCallback(
    async (jobId: string) => {
      try {
        const res = await inspectionApi.getJob(jobId);
        applyInspectionJobToState(res.job, { connectionLost: false });
        if (res.job.status === "PENDING" || res.job.status === "RUNNING") {
          void tailInspectionJob(jobId, res.job.conversation_id, 0);
        }
      } catch (err) {
        console.warn("Failed to reconnect inspection job:", err);
      }
    },
    [applyInspectionJobToState, tailInspectionJob]
  );

  useEffect(() => {
    const handleGlobalKeyDown = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
        e.preventDefault();
        setIsSearchOpen((prev) => !prev);
      }
      if ((e.ctrlKey || e.metaKey) && e.key === "[") {
        const target = e.target as HTMLElement | null;
        if (target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA" || target.isContentEditable)) {
          return;
        }
        e.preventDefault();
        handleToggleSidebarCollapse();
      }
    };
    window.addEventListener("keydown", handleGlobalKeyDown);
    return () => window.removeEventListener("keydown", handleGlobalKeyDown);
  }, []);

  useEffect(() => {
    const resetViewportScroll = () => {
      if (window.scrollY !== 0 || window.scrollX !== 0) {
        window.scrollTo(0, 0);
      }
      if (document.documentElement.scrollTop !== 0) {
        document.documentElement.scrollTop = 0;
      }
      if (document.body.scrollTop !== 0) {
        document.body.scrollTop = 0;
      }
    };
    window.addEventListener("scroll", resetViewportScroll, { passive: true });
    window.visualViewport?.addEventListener("resize", resetViewportScroll);
    window.visualViewport?.addEventListener("scroll", resetViewportScroll);
    return () => {
      window.removeEventListener("scroll", resetViewportScroll);
      window.visualViewport?.removeEventListener("resize", resetViewportScroll);
      window.visualViewport?.removeEventListener("scroll", resetViewportScroll);
    };
  }, []);

  useDocumentTitle({
    currentView,
    activeConversationId,
    activeConversation,
    conversations,
    isComposerOpen,
    isDetailOpen,
    selectedReview,
  });

  const [isSendingMessage, setIsSendingMessage] = useState(false);
  const [pendingComposerPrompt, setPendingComposerPrompt] = useState<string | null>(null);
  const [greetingSeed, setGreetingSeed] = useState(0);
  const [isFirstLoginWelcome, setIsFirstLoginWelcome] = useState(false);
  const oauthLoginTokenRef = useRef(false);
  const abortControllerRef = useRef<AbortController | null>(null);
  const activeStreamControllersRef = useRef<Map<string, AbortController>>(new Map());
  const streamedContentRef = useRef<Map<string, string>>(new Map());
  const streamingMessageIdsRef = useRef<Map<string, string>>(new Map());
  const skipFetchConversationIdRef = useRef<string | null>(null);
  const inFlightSubmitRef = useRef<Set<string>>(new Set());
  const mobileMenuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!isMobileMenuOpen) return;

    const handlePointerDown = (event: MouseEvent | TouchEvent) => {
      if (
        mobileMenuRef.current &&
        !mobileMenuRef.current.contains(event.target as Node)
      ) {
        setIsMobileMenuOpen(false);
      }
    };

    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setIsMobileMenuOpen(false);
      }
    };

    document.addEventListener("mousedown", handlePointerDown);
    document.addEventListener("touchstart", handlePointerDown, { passive: true });
    window.addEventListener("keydown", handleKeyDown);

    return () => {
      document.removeEventListener("mousedown", handlePointerDown);
      document.removeEventListener("touchstart", handlePointerDown);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [isMobileMenuOpen]);

  const navigateTo = useCallback(
    (view: NavView, conversationId?: string, replace: boolean = false) => {

      const nextConversationId =
        view === "chat" ? conversationId : (conversationId ?? activeConvIdRef.current);
      const targetPath = getPathFromView(view, view === "chat" ? conversationId : undefined);

      if (!replace && (currentView !== view || activeConversationId !== nextConversationId)) {
        activeSelectionVersionRef.current += 1;
        setNavHistory((prev) => [...prev, { view: currentView, conversationId: activeConversationId }]);
        try {
          window.history.pushState({ view, conversationId: nextConversationId }, "", targetPath);
        } catch {

        }
      } else if (replace) {
        try {
          window.history.replaceState({ view, conversationId: nextConversationId }, "", targetPath);
        } catch {

        }
      }
      setCurrentView(view);
      setActiveConversationId(nextConversationId);
      activeConvIdRef.current = nextConversationId;
      setIsMobileMenuOpen(false);
      if (view !== "chat") {
        setIsMobileNavOpen(false);
      }
    },
    [currentView, activeConversationId]
  );

  const handleSelectView = useCallback(
    (view: NavView) => {
      if (view === currentView) return;
      if (view === "chat") {
        if (!activeConvIdRef.current) {
          setGreetingSeed((prev) => prev + 1);
        }
        navigateTo("chat", activeConvIdRef.current);
      } else {
        navigateTo(view, activeConvIdRef.current);
      }
    },
    [currentView, navigateTo]
  );

  const canGoBack = navHistory.length > 0 || currentView !== "chat" || Boolean(activeConversationId);

  const handleGoBack = useCallback(() => {
    setIsMobileMenuOpen(false);
    if (isSendingMessage && abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
      setIsSendingMessage(false);
    }

    if (navHistory.length > 0) {
      const prev = navHistory[navHistory.length - 1];
      activeSelectionVersionRef.current += 1;
      setNavHistory((hist) => hist.slice(0, -1));
      setCurrentView(prev.view);
      setActiveConversationId(prev.conversationId);
      activeConvIdRef.current = prev.conversationId;
      if (prev.view === "chat" && !prev.conversationId) {
        setGreetingSeed((n) => n + 1);
      }
      setIsSendingMessage(
        prev.conversationId
          ? activeStreamControllersRef.current.has(prev.conversationId)
          : false
      );
      try {
        const targetPath = getPathFromView(prev.view, prev.conversationId);
        window.history.replaceState(
          { view: prev.view, conversationId: prev.conversationId },
          "",
          targetPath
        );
      } catch {

      }
      return;
    }

    if (currentView !== "chat") {
      if (!activeConvIdRef.current) {
        setGreetingSeed((n) => n + 1);
      }
      navigateTo("chat", activeConvIdRef.current);
      const selectedId = activeConvIdRef.current;
      const isGeneratingSelectedConversation = Boolean(
        selectedId && activeStreamControllersRef.current.has(selectedId)
      );
      setIsSendingMessage(isGeneratingSelectedConversation);
      setGenerationState(isGeneratingSelectedConversation ? "streaming" : "idle");
      setWaveState(isGeneratingSelectedConversation ? "responding" : "idle");
      return;
    }

    if (activeConversationId) {
      navigateTo("chat", undefined);
      setIsSendingMessage(false);
      setGenerationState("idle");
      setWaveState("idle");
    }
  }, [navHistory, currentView, activeConversationId, isSendingMessage, navigateTo]);

  useEffect(() => {
    const handlePopState = (e: PopStateEvent) => {
      activeSelectionVersionRef.current += 1;
      if (e.state && e.state.view) {
        setCurrentView(e.state.view);
        setActiveConversationId(e.state.conversationId);
        activeConvIdRef.current = e.state.conversationId;
      } else {
        const route = getViewFromPath(window.location.pathname);
        setCurrentView(route.view);
        setActiveConversationId(route.conversationId);
        activeConvIdRef.current = route.conversationId;
      }
      const selectedId = e.state?.conversationId ?? getViewFromPath(window.location.pathname).conversationId;
      setIsSendingMessage(Boolean(selectedId && activeStreamControllersRef.current.has(selectedId)));
    };
    window.addEventListener("popstate", handlePopState);
    return () => window.removeEventListener("popstate", handlePopState);
  }, []);

  useEffect(() => {
    if (user?.role === "admin") {
      feedbackApi
        .getStats()
        .then((s) => setAdminNewFeedbackCount(s.new_count))
        .catch(() => {});
    }
  }, [user?.role]);

  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.altKey && e.key === "ArrowLeft") {
        e.preventDefault();
        handleGoBack();
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [navHistory, currentView, activeConversationId]);

  const clearUserData = () => {
    setUser(null);
    setIsFirstLoginWelcome(false);
    setConversations([]);
    setActiveConversationId(undefined);
    setActiveConversation(null);
    conversationModesRef.current.clear();
    conversationCacheRef.current.clear();
    repoContextCacheRef.current.clear();
    setReviews([]);
    setSelectedReview(null);
    setIsDetailOpen(false);
    setPullRequests([]);
    lastPrFetchRef.current = 0;
    setOverviewMetrics(null);
    setOverviewError(null);
    setPrsError(null);
    setGenerationState("idle");
    setGenerationType("chat");
    try {
      if (typeof window !== "undefined" && window.sessionStorage) {
        window.sessionStorage.removeItem("nexarion_last_greeting_heading");
        window.sessionStorage.removeItem("nexarion_user_cache");
        window.sessionStorage.removeItem("nexarion_conversations_cache");
        window.sessionStorage.removeItem("nexarion_reviews_cache");
        window.sessionStorage.removeItem("nexarion_prs_cache");
      }
    } catch {

    }
  };

  const fetchOverviewMetrics = async () => {
    setIsOverviewLoading(true);
    setOverviewError(null);
    try {
      const m = await overviewApi.getMetrics();
      setOverviewMetrics(m);
    } catch (err) {
      setOverviewError(
        sanitizeErrorMessage(err instanceof Error ? err.message : "Failed to load overview data")
      );
    } finally {
      setIsOverviewLoading(false);
    }
  };

  const fetchPullRequests = async () => {
    setIsPrsLoading(true);
    setPrsError(null);
    try {
      const prs = await prApi.list();
      setPullRequests(prs);
      lastPrFetchRef.current = Date.now();
      try {
        sessionStorage.setItem("nexarion_prs_cache", JSON.stringify(prs));
      } catch {

      }
    } catch (err) {
      setPrsError(
        sanitizeErrorMessage(err instanceof Error ? err.message : "Failed to load pull requests")
      );
    } finally {
      setIsPrsLoading(false);
    }
  };

  const loadUserData = async (currentUser: User) => {
    setIsLoadingConversations(true);
    try {

      const [convList, reviewList] = await Promise.all([
        conversationApi.list().catch(() => [] as Conversation[]),
        reviewApi.list().catch(() => [] as Review[]),
      ]);

      setConversations(convList);
      try {
        sessionStorage.setItem("nexarion_conversations_cache", JSON.stringify(convList));
      } catch {

      }

      setReviews(reviewList);
      try {
        sessionStorage.setItem("nexarion_reviews_cache", JSON.stringify(reviewList));
      } catch {

      }
    } catch (err) {
      console.error("Failed to load user data:", err);
    } finally {
      setIsLoadingConversations(false);
    }

    void fetchOverviewMetrics();
    githubApi.getStatus().then(setGithubStatus).catch(() => setGithubStatus(null));

    if (!currentUser.github_connected) {
      setPullRequests([]);
      setPrsError(null);
      try {
        sessionStorage.removeItem("nexarion_prs_cache");
      } catch {

      }
    }
  };

  useEffect(() => {
    if (currentView === "prs" && user?.github_connected) {
      const isStale = Date.now() - lastPrFetchRef.current > 60000;
      if ((pullRequests.length === 0 || isStale) && !isPrsLoading) {
        void fetchPullRequests();
      }
    }
  }, [currentView, user?.id, user?.github_connected]);

  const checkAuthAndInitialize = async () => {
    setIsAuthChecking(true);

    agentApi.list().then(setAgents).catch(() => {});
    providerApi.getStatus().then(setProviderStatus).catch(() => {});
    githubApi.getStatus().then(setGithubStatus).catch(() => {});

    try {

      const me = await authApi.getMe();
      setUser(me);
      if (oauthLoginTokenRef.current || !hasUserBeenWelcomed(me.id)) {
        oauthLoginTokenRef.current = false;
        markUserWelcomed(me.id);
        setIsFirstLoginWelcome(true);
        setGreetingSeed((n) => n + 1);
        sharedNexarionEmotionStore.dispatch({ type: "USER_LOGGED_IN", userName: me.name });
      }
      try {
        sessionStorage.setItem("nexarion_user_cache", JSON.stringify(me));
      } catch {

      }
      await loadUserData(me);
    } catch {
      clearUserData();
    } finally {
      setIsAuthChecking(false);
    }
  };

  useEffect(() => {

    const params = new URLSearchParams(window.location.search);
    const urlToken = params.get("token");
    const ghCallbackStatus = params.get("github");
    const authError = params.get("auth_error") || params.get("error");
    const requestedView = params.get("view");
    const reauthDeleteToken = params.get("reauth_delete_token");
    const reauthError = params.get("reauth_error");

    if (urlToken) {
      oauthLoginTokenRef.current = true;
      setToken(urlToken);
      const cleanPath =
        window.location.pathname === "/auth/google/callback" ? "/" : window.location.pathname;
      window.history.replaceState({}, document.title, cleanPath);
    }

    if (reauthDeleteToken) {
      setPendingReauthToken(reauthDeleteToken);
      setPendingReauthError(null);
    }
    if (reauthError) {
      setPendingReauthError(
        reauthError === "google_account_mismatch" || reauthError === "github_account_mismatch"
          ? "The OAuth account you signed in with does not match this Nexarion account."
          : `Re-authentication failed (${reauthError}). Please try again.`
      );
    }
    if (requestedView === "settings" || reauthDeleteToken || reauthError) {
      setCurrentView("settings");
      window.history.replaceState({}, document.title, "/settings");
    }

    if (ghCallbackStatus === "connected") {
      setGithubMode(true);
      window.history.replaceState({}, document.title, window.location.pathname);
    } else if (ghCallbackStatus === "error") {
      window.history.replaceState({}, document.title, window.location.pathname);
    }

    if (authError) {
      console.warn("OAuth authentication notice:", authError);
      window.history.replaceState({}, document.title, "/");
    }

    checkAuthAndInitialize();
  }, []);

  const tryRestoreCachedConversation = useCallback((requestedId: string): boolean => {
    const cachedConv = conversationCacheRef.current.get(requestedId);
    if (!cachedConv) return false;
    const hasPendingActivity =
      Boolean(activeStreamControllersRef.current.has(requestedId)) ||
      Boolean(
        cachedConv.messages?.some(
          (m) =>
            m.status === "sending" ||
            m.status === "streaming" ||
            m.inspectionJob?.status === "PENDING" ||
            m.inspectionJob?.status === "RUNNING"
        )
      );
    const convMode: ChatMode =
      cachedConv.mode === "github"
        ? "github"
        : conversationModesRef.current.get(requestedId) ?? "normal";
    conversationModesRef.current.set(requestedId, convMode);
    setGithubMode(convMode === "github");
    setActiveRepoContext(repoContextCacheRef.current.get(requestedId) ?? null);
    if (!activeStreamControllersRef.current.has(requestedId)) {
      setLiveStatusDetail(null);
    }
    setActiveConversation((prev) =>
      prev?.id === requestedId ? prev : { ...cachedConv, mode: convMode }
    );
    setIsLoadingActiveConversation(false);
    return !hasPendingActivity;
  }, []);

  useEffect(() => {
    if (!activeConversationId) {
      setActiveConversation(null);
      setActiveRepoContext(null);
      setGithubMode(false);
      setLiveStatusDetail(null);
      setIsLoadingActiveConversation(false);
      return;
    }

    if (skipFetchConversationIdRef.current === activeConversationId) {

      skipFetchConversationIdRef.current = null;
      setIsLoadingActiveConversation(false);
      return;
    }

    const requestedId = activeConversationId;
    if (tryRestoreCachedConversation(requestedId)) {
      return;
    }

    let isCurrent = true;
    setIsLoadingActiveConversation(!conversationCacheRef.current.has(requestedId));
    githubApi
      .getConversationRepo(requestedId)
      .then((ctx) => {
        repoContextCacheRef.current.set(requestedId, ctx);
        if (isCurrent && activeConvIdRef.current === requestedId) {
          setActiveRepoContext(ctx);
        }
      })
      .catch(() => {
        repoContextCacheRef.current.set(requestedId, null);
        if (isCurrent && activeConvIdRef.current === requestedId) {
          setActiveRepoContext(null);
        }
      });
    conversationApi
      .get(requestedId)
      .then((conv) => {

        if (isCurrent && activeConvIdRef.current === requestedId) {
          const convMode: ChatMode = conv.mode === "github" ? "github" : "normal";
          conversationModesRef.current.set(requestedId, convMode);
          setGithubMode(convMode === "github");
          if (!activeStreamControllersRef.current.has(requestedId)) {
            setLiveStatusDetail(null);
          }
          const streamedContent = streamedContentRef.current.get(requestedId);
          const streamedMsgId = streamingMessageIdsRef.current.get(requestedId) || `streaming-${requestedId}`;
          const serverMsgs = conv.messages || [];
          const hasAlreadyPersistedReply =
            serverMsgs.some((m) => m.id === streamedMsgId || m.clientKey === streamedMsgId) ||
            (serverMsgs.length > 0 &&
              serverMsgs[serverMsgs.length - 1].role === "assistant" &&
              Boolean(serverMsgs[serverMsgs.length - 1].content?.trim()));
          const hydratedConv: Conversation =
            streamedContent && activeStreamControllersRef.current.has(requestedId) && !hasAlreadyPersistedReply
              ? {
                  ...conv,
                  mode: convMode,
                  messages: [
                    ...serverMsgs,
                    {
                      id: streamedMsgId,
                      clientKey: streamedMsgId,
                      conversation_id: requestedId,
                      role: "assistant",
                      content: streamedContent,
                      status: "streaming",
                      created_at: new Date().toISOString(),
                    },
                  ],
                }
              : { ...conv, mode: convMode };
          conversationCacheRef.current.set(requestedId, hydratedConv);
          setActiveConversation(hydratedConv);

          inspectionApi
            .listConversationJobs(requestedId)
            .then(({ jobs }) => {
              if (!isCurrent || activeConvIdRef.current !== requestedId || !jobs.length) return;
              for (const j of jobs) {
                applyInspectionJobToState(j, { targetConvId: requestedId });
                if (j.status === "PENDING" || j.status === "RUNNING") {
                  setIsSendingMessage(true);
                  setGenerationState("reviewing");
                  void tailInspectionJob(j.id, requestedId, 0);
                }
              }
            })
            .catch(() => {});
        }
      })
      .catch((err) => {
        console.error("Failed to fetch conversation details:", err);
      })
      .finally(() => {
        if (isCurrent && activeConvIdRef.current === requestedId) {
          setIsLoadingActiveConversation(false);
        }
      });

    return () => {
      isCurrent = false;
    };
  }, [activeConversationId]);

  useEffect(() => {
    if (activeConversation?.id && !activeConversation.id.startsWith("temp-")) {
      conversationCacheRef.current.set(activeConversation.id, activeConversation);
    }
  }, [activeConversation]);

  const handleStopGeneration = () => {
    const activeController = activeConversationId
      ? activeStreamControllersRef.current.get(activeConversationId) || abortControllerRef.current
      : [...activeStreamControllersRef.current.entries()].find(([key]) => key.startsWith("pending-"))?.[1]
        || abortControllerRef.current;
    activeController?.abort();
    if (activeConversationId) activeStreamControllersRef.current.delete(activeConversationId);
    if (abortControllerRef.current === activeController) abortControllerRef.current = null;
    setIsSendingMessage(false);
    setGenerationState("cancelled");
    setWaveState("idle");
    setTimeout(() => {
      setGenerationState((current) => (current === "cancelled" ? "idle" : current));
    }, 600);
    setActiveConversation((prev) => {
      if (!prev) return prev;
      return {
        ...prev,
        messages: (prev.messages || []).map((m) =>
          m.status === "streaming" ? { ...m, status: "sent" } : m
        ),
      };
    });
  };

  const handleSendMessage = async (
    content: string,
    diffContext?: string,
    provider?: string,
    model?: string,
    attachments?: Attachment[],
    startNewConversation = false,
    explicitGithubRepo?: string,
    selectedText?: string,
    selectedMessageId?: string
  ) => {
    const submitMutexKey =
      !startNewConversation && activeConversationId ? activeConversationId : "__pending_new__";
    if (inFlightSubmitRef.current.has(submitMutexKey)) return;
    if (isSendingMessage && !startNewConversation) return;
    if (
      !startNewConversation &&
      activeConversationId &&
      activeStreamControllersRef.current.has(activeConversationId)
    ) {
      return;
    }
    inFlightSubmitRef.current.add(submitMutexKey);
    const requestMode: ChatMode = explicitGithubRepo || githubMode ? "github" : "normal";
    setLiveStatusDetail(null);

    const targetConvId = startNewConversation ? undefined : activeConversationId;
    if (targetConvId) {
      conversationModesRef.current.set(targetConvId, requestMode);
    }
    const streamKey = targetConvId || `pending-${Date.now()}`;
    let streamConversationId = targetConvId;
    const selectionVersionAtStart = activeSelectionVersionRef.current;

    const isDiffReview = Boolean(diffContext && diffContext.trim().length > 0);
    setGenerationType(isDiffReview ? "diff" : "chat");
    setGenerationState("submitting");

    const userTempId = `temp-user-${Date.now()}`;
    const asstTempId = `temp-asst-${Date.now()}`;
    streamingMessageIdsRef.current.set(streamKey, asstTempId);
    if (targetConvId) streamingMessageIdsRef.current.set(targetConvId, asstTempId);

    const optimisticUserMsg: Message = {
      id: userTempId,
      clientKey: userTempId,
      conversation_id: targetConvId || streamKey,
      role: "user",
      content,
      status: "sent",
      attachments: attachments && attachments.length > 0 ? attachments : undefined,
      created_at: new Date().toISOString(),
    };

    const optimisticAsstMsg: Message = {
      id: asstTempId,
      clientKey: asstTempId,
      conversation_id: targetConvId || streamKey,
      role: "assistant",
      content: "",
      status: "streaming",
      created_at: new Date().toISOString(),
    };

    if (!targetConvId) {
      const now = new Date().toISOString();
      const title = content.trim().slice(0, 60);
      setConversations((prev) => [
        {
          id: streamKey,
          title: title || "New Conversation",
          mode: requestMode,
          created_at: now,
          updated_at: now,
          message_count: 1,
        },
        ...prev,
      ]);
    }

    setActiveConversation((prev) => {
      if (prev) {
        return {
          ...prev,
          mode: requestMode,
          messages: [...(prev.messages || []), optimisticUserMsg, optimisticAsstMsg],
          attachments: [
            ...(prev.attachments || []),
            ...(attachments || []).filter(
              (a) => !(prev.attachments || []).some((ea) => ea.id === a.id)
            ),
          ],
        };
      }
      return {
        id: streamKey,
        title: content.slice(0, 50),
        mode: requestMode,
        created_at: new Date().toISOString(),
        updated_at: new Date().toISOString(),
        messages: [optimisticUserMsg, optimisticAsstMsg],
        attachments: attachments || [],
      };
    });

    setIsSendingMessage(true);
    setWaveState("receiving");

    setTimeout(() => {
      setGenerationState((curr) =>
        curr === "submitting" ? (isDiffReview ? "reviewing" : "thinking") : curr
      );
      setWaveState((curr) =>
        curr === "receiving" ? (isDiffReview ? "reviewing" : "thinking") : curr
      );
    }, 180);

    const abortController = new AbortController();
    activeStreamControllersRef.current.set(streamKey, abortController);
    const activeJobHolder: { current: { job: InspectionJob; seq: number } | null } = { current: null };
    let reconnectingToJob = false;
    let canonicalAsstId: string | undefined;
    let activeGenerationId: string | undefined;
    let streamCompleted = false;
    const clientRequestId = createClientRequestId();
    const targetProvider = provider || providerStatus?.active_provider;
    const effectiveModel =
      model && !["llm", "nvidia", "ollama", "default", "none"].includes(model.trim().toLowerCase())
        ? model.trim()
        : undefined;
    const attachmentIds = attachments
      ?.map((a) => a.id)
      .filter((id) => Boolean(id) && !id.startsWith("inline-") && !id.startsWith("temp-"));

    try {
      await conversationApi.streamMessage(
        targetConvId || null,
        {
          content,
          diffContext,
          provider: targetProvider,
          model: effectiveModel,
          attachmentIds,
          mode: requestMode,
          githubMode: requestMode === "github",
          githubRepo:
            explicitGithubRepo ||
            (requestMode === "github" ? activeRepoContext?.repository_full_name : undefined),
          selectedText,
          selectedMessageId,
          clientRequestId,
        },
        {
          signal: abortController.signal,
          onStatus: (evt) => {
            if (activeConvIdRef.current === (streamConversationId || targetConvId || undefined)) {
              setLiveStatusDetail(evt.detail || null);
            }
          },
          onRepoMeta: (meta) => {
            if (activeConvIdRef.current !== (streamConversationId || targetConvId || undefined)) return;
            if (requestMode === "github") {
              setActiveRepoContext((prev) => ({
                conversation_id: streamConversationId || targetConvId || prev?.conversation_id || "",
                repository_full_name: meta.repository,
                default_branch: meta.branch,
                selected_branch: meta.branch,
                last_inspected_commit: meta.commit_sha || null,
              }));
            }
            setActiveConversation((prev) => {
              if (!prev) return prev;
              return {
                ...prev,
                messages: (prev.messages || []).map((m) =>
                  matchesStreamAssistant(m, asstTempId, canonicalAsstId, activeGenerationId)
                    ? { ...m, repoMeta: meta }
                    : m
                ),
              };
            });
          },
          onInspectionJob: ({ job, seq }) => {
            if (job.message_id) {
              canonicalAsstId = job.message_id;
            }
            activeJobHolder.current = {
              job,
              seq: Math.max(activeJobHolder.current?.seq ?? 0, seq ?? 0),
            };
            applyInspectionJobToState(job, {
              streamingSections: true,
              connectionLost: false,
              targetConvId: streamConversationId || targetConvId || streamKey,
            });
          },
          onRepoSelect: (evt) => {
            setActiveConversation((prev) => {
              if (!prev) return prev;
              return {
                ...prev,
                messages: (prev.messages || []).map((m) =>
                  matchesStreamAssistant(m, asstTempId, canonicalAsstId, activeGenerationId)
                    ? { ...m, repoCandidates: evt.candidates }
                    : m
                ),
              };
            });
          },
          onInit: (metadata) => {
            streamConversationId = metadata.id;
            if (metadata.assistant_message_id) canonicalAsstId = metadata.assistant_message_id;
            if (metadata.generation_id) activeGenerationId = metadata.generation_id;
            const resolvedMode: ChatMode = metadata.mode ?? requestMode;
            conversationModesRef.current.set(metadata.id, resolvedMode);
            activeStreamControllersRef.current.delete(streamKey);
            activeStreamControllersRef.current.set(metadata.id, abortController);
            const pendingContent = streamedContentRef.current.get(streamKey);
            const pendingMessageId = streamingMessageIdsRef.current.get(streamKey);
            if (pendingMessageId) {
              streamingMessageIdsRef.current.delete(streamKey);
              streamingMessageIdsRef.current.set(metadata.id, pendingMessageId);
            }
            if (pendingContent) {
              streamedContentRef.current.delete(streamKey);
              streamedContentRef.current.set(metadata.id, pendingContent);
            }
            const shouldFocus = targetConvId
              ? activeConvIdRef.current === targetConvId &&
                activeSelectionVersionRef.current === selectionVersionAtStart
              : activeConvIdRef.current === undefined &&
                activeSelectionVersionRef.current === selectionVersionAtStart;
            if (shouldFocus) {
              activeConvIdRef.current = metadata.id;
              setGenerationState(isDiffReview ? "reviewing" : "thinking");
              setWaveState(isDiffReview ? "reviewing" : "thinking");
              if (!targetConvId) {
                skipFetchConversationIdRef.current = metadata.id;
              }
              setActiveConversationId(metadata.id);
            }
            if (!targetConvId) {
              if (shouldFocus) {
                const effectiveUserMsgId = metadata.user_message_id || userTempId;
                setActiveConversation((prev) => {
                  if (!prev) {
                    return {
                      id: metadata.id,
                      title: metadata.title,
                      mode: resolvedMode,
                      created_at: new Date().toISOString(),
                      updated_at: new Date().toISOString(),
                      messages: [
                        { ...optimisticUserMsg, id: effectiveUserMsgId, conversation_id: metadata.id },
                        {
                          ...optimisticAsstMsg,
                          id: canonicalAsstId || optimisticAsstMsg.id,
                          generation_id: activeGenerationId,
                          conversation_id: metadata.id,
                        },
                      ],
                    };
                  }
                  return {
                    ...prev,
                    id: metadata.id,
                    title: metadata.title,
                    mode: resolvedMode,
                    messages: (prev.messages || []).map((m) => {
                      if (m.id === userTempId && metadata.user_message_id) {
                        return { ...m, id: metadata.user_message_id, conversation_id: metadata.id };
                      }
                      if (matchesStreamAssistant(m, asstTempId, canonicalAsstId, activeGenerationId)) {
                        return {
                          ...m,
                          clientKey: m.clientKey || asstTempId,
                          id: canonicalAsstId || m.id,
                          generation_id: activeGenerationId || m.generation_id,
                          conversation_id: metadata.id,
                        };
                      }
                      return { ...m, conversation_id: metadata.id };
                    }),
                  };
                });
              }
              setConversations((prev) => {
                const pendingConversation = prev.find((conversation) => conversation.id === streamKey);
                const resolvedConversation = {
                  id: metadata.id,
                  title: metadata.title,
                  mode: resolvedMode,
                  created_at: pendingConversation?.created_at || new Date().toISOString(),
                  updated_at: new Date().toISOString(),
                  message_count: pendingConversation?.message_count || 1,
                };
                return [
                  resolvedConversation,
                  ...prev.filter(
                    (conversation) =>
                      conversation.id !== metadata.id && conversation.id !== streamKey
                  ),
                ];
              });
            } else {
              setActiveConversation((prev) => {
                if (!prev) return prev;
                return {
                  ...prev,
                  messages: (prev.messages || []).map((m) => {
                    if (m.id === userTempId && metadata.user_message_id) {
                      return { ...m, id: metadata.user_message_id };
                    }
                    if (matchesStreamAssistant(m, asstTempId, canonicalAsstId, activeGenerationId)) {
                      return {
                        ...m,
                        clientKey: m.clientKey || asstTempId,
                        id: canonicalAsstId || m.id,
                        generation_id: activeGenerationId || m.generation_id,
                      };
                    }
                    return m;
                  }),
                };
              });
            }
          },
          onAck: (ackData) => {
            if (ackData.assistant_message_id) canonicalAsstId = ackData.assistant_message_id;
            if (ackData.generation_id) activeGenerationId = ackData.generation_id;
            setActiveConversation((prev) => {
              if (!prev) return prev;
              return {
                ...prev,
                messages: (prev.messages || []).map((m) => {
                  if (ackData.user_message_id && m.id === userTempId) {
                    return { ...m, id: ackData.user_message_id };
                  }
                  if (matchesStreamAssistant(m, asstTempId, canonicalAsstId, activeGenerationId)) {
                    return {
                      ...m,
                      clientKey: m.clientKey || asstTempId,
                      id: canonicalAsstId || m.id,
                      generation_id: activeGenerationId || m.generation_id,
                    };
                  }
                  return m;
                }),
              };
            });
          },
          onToken: (chunk) => {
            if (streamCompleted) return;
            const contentKey = streamConversationId || targetConvId || streamKey;
            streamedContentRef.current.set(
              contentKey,
              (streamedContentRef.current.get(contentKey) || "") + chunk
            );
            const expectedConvId = streamConversationId || targetConvId || undefined;
            if (activeConvIdRef.current !== expectedConvId) return;
            setGenerationState("streaming");
            setWaveState("responding");
            setActiveConversation((prev) => {
              if (!prev) return prev;
              if (streamConversationId && prev.id !== streamConversationId) return prev;
              const msgs = prev.messages || [];
              const hasAsst = msgs.some((m) =>
                matchesStreamAssistant(m, asstTempId, canonicalAsstId, activeGenerationId)
              );
              if (hasAsst) {
                return {
                  ...prev,
                  messages: msgs.map((m) =>
                    matchesStreamAssistant(m, asstTempId, canonicalAsstId, activeGenerationId)
                      ? {
                          ...m,
                          clientKey: m.clientKey || asstTempId,
                          content: m.content + chunk,
                          status: "streaming",
                        }
                      : m
                  ),
                };
              }
              return {
                ...prev,
                messages: [
                  ...msgs,
                  {
                    id: canonicalAsstId || asstTempId,
                    clientKey: asstTempId,
                    generation_id: activeGenerationId,
                    conversation_id: prev.id,
                    role: "assistant",
                    content: chunk,
                    status: "streaming",
                    created_at: new Date().toISOString(),
                  },
                ],
              };
            });
          },
          onDone: (data) => {
            if (streamCompleted) return;
            streamCompleted = true;
            if (data.message_id) canonicalAsstId = data.message_id;
            if (data.generation_id) activeGenerationId = data.generation_id;
            setLiveStatusDetail(null);
            streamedContentRef.current.delete(streamConversationId || targetConvId || streamKey);
            streamingMessageIdsRef.current.delete(streamConversationId || targetConvId || streamKey);
            if (data.conversation_id) {
              setConversations((prev) =>
                prev.map((c) =>
                  c.id === data.conversation_id
                    ? { ...c, updated_at: new Date().toISOString() }
                    : c
                )
              );
            }
            const expectedConvId = data.conversation_id || streamConversationId || targetConvId || undefined;
            if (activeConvIdRef.current !== expectedConvId) return;
            setGenerationState("completed");
            setWaveState("idle");
            setTimeout(() => {
              setGenerationState((curr) => (curr === "completed" ? "idle" : curr));
            }, 600);
            setActiveConversation((prev) => {
              if (!prev) return prev;
              if (expectedConvId && prev.id !== expectedConvId && prev.id !== streamKey) return prev;
              const msgs = prev.messages || [];
              const hasAsst = msgs.some((m) =>
                matchesStreamAssistant(m, asstTempId, canonicalAsstId, activeGenerationId)
              );
              const nextMsgs = hasAsst
                ? msgs.map((m) => {
                    if (matchesStreamAssistant(m, asstTempId, canonicalAsstId, activeGenerationId)) {
                      return {
                        ...m,
                        clientKey: m.clientKey || asstTempId,
                        id: data.message_id || m.id,
                        generation_id: data.generation_id || activeGenerationId || m.generation_id,
                        conversation_id: data.conversation_id || m.conversation_id,
                        content: data.content || m.content,
                        status: "sent" as const,
                        created_at: data.created_at || m.created_at,
                      };
                    }
                    if (data.user_message_id && (m.id === userTempId || m.clientKey === userTempId)) {
                      return {
                        ...m,
                        id: data.user_message_id,
                        conversation_id: data.conversation_id || m.conversation_id,
                      };
                    }
                    return m;
                  })
                : [
                    ...msgs,
                    {
                      id: data.message_id || asstTempId,
                      clientKey: asstTempId,
                      generation_id: data.generation_id || activeGenerationId,
                      conversation_id: data.conversation_id || prev.id,
                      role: "assistant" as const,
                      content: data.content || "",
                      status: "sent" as const,
                      created_at: data.created_at || new Date().toISOString(),
                    },
                  ];
              // Guard against duplicate IDs or duplicate clientKeys ever surviving in state
              const seenMsgKeys = new Set<string>();
              const dedupedMsgs = nextMsgs.filter((m) => {
                const key = m.id;
                if (seenMsgKeys.has(key)) return false;
                seenMsgKeys.add(key);
                return true;
              });
              return {
                ...prev,
                messages: dedupedMsgs,
              };
            });
          },
          onError: (err) => {
            const curJob = activeJobHolder.current;
            if (
              curJob &&
              (curJob.job.status === "PENDING" || curJob.job.status === "RUNNING")
            ) {
              reconnectingToJob = true;
              applyInspectionJobToState(curJob.job, {
                connectionLost: true,
                targetConvId: streamConversationId || targetConvId || streamKey,
              });
              void tailInspectionJob(
                curJob.job.id,
                streamConversationId || targetConvId || curJob.job.conversation_id,
                curJob.seq
              );
              return;
            }
            setLiveStatusDetail(null);
            streamedContentRef.current.delete(streamConversationId || targetConvId || streamKey);
            streamingMessageIdsRef.current.delete(streamConversationId || targetConvId || streamKey);
            if (activeConvIdRef.current !== (streamConversationId || targetConvId || undefined)) return;
            setGenerationState("error");
            setWaveState("error");
            setTimeout(() => {
              setGenerationState((curr) => (curr === "error" ? "idle" : curr));
              setWaveState("idle");
            }, 2500);
            setActiveConversation((prev) => {
              if (!prev) return prev;
              const msgs = prev.messages || [];
              const hasAsst = msgs.some((m) =>
                matchesStreamAssistant(m, asstTempId, canonicalAsstId, activeGenerationId)
              );
              if (hasAsst) {
                return {
                  ...prev,
                  messages: msgs.map((m) =>
                    matchesStreamAssistant(m, asstTempId, canonicalAsstId, activeGenerationId)
                      ? {
                          ...m,
                          status: "error",
                          error:
                            err.user_message ||
                            "Something went wrong while generating your response. Please try again.",
                        }
                      : m
                  ),
                };
              }
              return {
                ...prev,
                messages: [
                  ...msgs,
                  {
                    id: canonicalAsstId || asstTempId,
                    clientKey: asstTempId,
                    generation_id: activeGenerationId,
                    conversation_id: prev.id,
                    role: "assistant",
                    content: "",
                    status: "error",
                    error:
                      err.user_message ||
                      "Something went wrong while generating your response. Please try again.",
                    created_at: new Date().toISOString(),
                  },
                ],
              };
            });
          },
        }
      );
    } catch (err: unknown) {
      if ((err as { name?: string })?.name === "AbortError") {
        if (activeConvIdRef.current === (streamConversationId || targetConvId || undefined)) {
          setGenerationState("cancelled");
          setWaveState("idle");
          setTimeout(() => {
            setGenerationState((curr) => (curr === "cancelled" ? "idle" : curr));
          }, 600);
        }
        setActiveConversation((prev) => {
          if (
            !prev ||
            activeSelectionVersionRef.current !== selectionVersionAtStart ||
            (streamConversationId && prev.id !== streamConversationId)
          ) {
            return prev;
          }
          return {
            ...prev,
            messages: (prev.messages || []).map((m) =>
              m.id === asstTempId && m.status === "streaming"
                ? {
                    ...m,
                    status: m.content.trim() ? "sent" : "error",
                    error: m.content.trim() ? undefined : "Generation stopped.",
                  }
                : m
            ),
          };
        });
      } else if (
        activeJobHolder.current &&
        (activeJobHolder.current.job.status === "PENDING" || activeJobHolder.current.job.status === "RUNNING")
      ) {
        const curJob = activeJobHolder.current;
        reconnectingToJob = true;
        applyInspectionJobToState(curJob.job, {
          connectionLost: true,
          targetConvId: streamConversationId || targetConvId || streamKey,
        });
        void tailInspectionJob(
          curJob.job.id,
          streamConversationId || targetConvId || curJob.job.conversation_id,
          curJob.seq
        );
      } else {
        if (activeConvIdRef.current === (streamConversationId || targetConvId || undefined)) {
          setGenerationState("error");
          setWaveState("error");
          setTimeout(() => {
            setGenerationState((curr) => (curr === "error" ? "idle" : curr));
            setWaveState("idle");
          }, 2500);
        }
        const safeError = sanitizeErrorMessage(err instanceof Error ? err.message : "");
        setActiveConversation((prev) => {
          if (
            !prev ||
            activeSelectionVersionRef.current !== selectionVersionAtStart ||
            (streamConversationId && prev.id !== streamConversationId)
          ) return prev;
          const hasAsst = (prev.messages || []).some((m) =>
            matchesStreamAssistant(m, asstTempId, canonicalAsstId, activeGenerationId)
          );
          if (hasAsst) {
            return {
              ...prev,
              messages: (prev.messages || []).map((m) =>
                matchesStreamAssistant(m, asstTempId, canonicalAsstId, activeGenerationId)
                  ? {
                      ...m,
                      status: "error",
                      error:
                        safeError ||
                        "Something went wrong while generating your response. Please try again.",
                    }
                  : m
              ),
            };
          }
          return {
            ...prev,
            messages: [
              ...(prev.messages || []),
              {
                id: canonicalAsstId || asstTempId,
                clientKey: asstTempId,
                conversation_id: prev.id,
                role: "assistant",
                content: "",
                status: "error",
                error:
                  safeError ||
                  "Something went wrong while generating your response. Please try again.",
                created_at: new Date().toISOString(),
              },
            ],
          };
        });
      }
    } finally {
      inFlightSubmitRef.current.delete(submitMutexKey);
      activeStreamControllersRef.current.delete(streamKey);
      if (streamConversationId) activeStreamControllersRef.current.delete(streamConversationId);
      streamedContentRef.current.delete(streamKey);
      if (streamConversationId) streamedContentRef.current.delete(streamConversationId);
      streamingMessageIdsRef.current.delete(streamKey);
      if (streamConversationId) streamingMessageIdsRef.current.delete(streamConversationId);
      if (activeConvIdRef.current === (streamConversationId || targetConvId || undefined)) {
        if (!reconnectingToJob) {
          setIsSendingMessage(false);
        }
        setLiveStatusDetail(null);
      }
    }
  };

  const handleRetryMessage = async (failedMsgId: string) => {
    if (isSendingMessage || !activeConversation) return;

    const msgIndex = (activeConversation.messages || []).findIndex((m) => m.id === failedMsgId);
    if (msgIndex === -1) return;

    const targetMsg = activeConversation.messages![msgIndex];

    if (
      targetMsg.role === "assistant" &&
      targetMsg.inspectionJob &&
      (targetMsg.inspectionJob.status === "PARTIAL" ||
        targetMsg.inspectionJob.status === "FAILED" ||
        targetMsg.inspectionJob.status === "CANCELLED")
    ) {
      await handleRetryFailedInspectionJob(targetMsg.inspectionJob.id);
      return;
    }

    if (targetMsg.role === "assistant") {
      // Regenerate the assistant reply for the conversation context without duplicating user messages
      await handleRegenerateMessage(targetMsg.id);
    } else {

      const userPrompt = targetMsg.content;
      const targetAtts = targetMsg.attachments;
      setActiveConversation((prev) => {
        if (!prev) return prev;
        return {
          ...prev,
          messages: (prev.messages || []).filter((m) => m.id !== failedMsgId),
        };
      });
      await handleSendMessage(userPrompt, undefined, undefined, undefined, targetAtts);
    }
  };

  const handleRegenerateMessage = async (
    messageId?: string,
    provider?: string,
    model?: string,
    diffContext?: string
  ) => {
    const targetConvId = activeConversationId;
    if (!targetConvId || inFlightSubmitRef.current.has(targetConvId) || activeStreamControllersRef.current.has(targetConvId)) return;
    inFlightSubmitRef.current.add(targetConvId);

    const targetMsgObj = messageId
      ? activeConversation?.messages?.find((m) => m.id === messageId)
      : activeConversation?.messages?.filter((m) => m.role === "assistant").pop();
    const targetMsgId = targetMsgObj?.id;
    if (!targetMsgId) {
      inFlightSubmitRef.current.delete(targetConvId);
      return;
    }

    const requestMode: ChatMode = githubMode ? "github" : "normal";
    setLiveStatusDetail(null);

    const abortController = new AbortController();
    activeStreamControllersRef.current.set(targetConvId, abortController);
    abortControllerRef.current = abortController;

    const isDiffReview = Boolean(diffContext && diffContext.trim().length > 0);
    setGenerationType(isDiffReview ? "diff" : "chat");
    setGenerationState("submitting");

    setActiveConversation((prev) => {
      if (!prev || prev.id !== targetConvId) return prev;
      return {
        ...prev,
        messages: (prev.messages || []).map((m) =>
          m.id === targetMsgId
            ? { ...m, clientKey: m.clientKey || m.id, content: "", status: "streaming", error: undefined, inspectionJob: undefined, repoMeta: undefined, repoCandidates: undefined }
            : m
        ),
      };
    });

    setIsSendingMessage(true);
    setWaveState(isDiffReview ? "reviewing" : "thinking");
    setTimeout(() => {
      if (activeConvIdRef.current !== targetConvId) return;
      setGenerationState((curr) =>
        curr === "submitting" ? (isDiffReview ? "reviewing" : "thinking") : curr
      );
    }, 180);

    const targetProvider = provider || providerStatus?.active_provider;
    const effectiveModel =
      model && !["llm", "nvidia", "ollama", "default", "none"].includes(model.trim().toLowerCase())
        ? model.trim()
        : undefined;

    try {
      await conversationApi.streamRegenerate(
        targetConvId,
        {
          messageId: targetMsgId,
          provider: targetProvider,
          model: effectiveModel,
          diffContext,
          mode: requestMode,
          githubMode: requestMode === "github",
          githubRepo: requestMode === "github" ? activeRepoContext?.repository_full_name : undefined,
          clientRequestId: createClientRequestId(),
        },
        {
          signal: abortController.signal,
          onInspectionJob: ({ job }) => {
            applyInspectionJobToState(job, { targetConvId, streamingSections: true });
          },
          onStatus: (evt) => {
            if (activeConvIdRef.current === targetConvId) {
              setLiveStatusDetail(evt.detail || null);
            }
          },
          onRepoMeta: (meta) => {
            if (requestMode === "github" && activeConvIdRef.current === targetConvId) {
              setActiveRepoContext(() => ({
                conversation_id: targetConvId,
                repository_full_name: meta.repository,
                default_branch: meta.branch,
                selected_branch: meta.branch,
                last_inspected_commit: meta.commit_sha || null,
              }));
            }
            setActiveConversation((prev) => {
              if (!prev || prev.id !== targetConvId) return prev;
              return {
                ...prev,
                messages: (prev.messages || []).map((m) =>
                  m.id === targetMsgId ? { ...m, repoMeta: meta } : m
                ),
              };
            });
          },
          onRepoSelect: (evt) => {
            setActiveConversation((prev) => {
              if (!prev || prev.id !== targetConvId) return prev;
              return {
                ...prev,
                messages: (prev.messages || []).map((m) =>
                  m.id === targetMsgId ? { ...m, repoCandidates: evt.candidates } : m
                ),
              };
            });
          },
          onToken: (chunk) => {
            if (activeConvIdRef.current === targetConvId) {
              setGenerationState("streaming");
              setWaveState("responding");
            }
            setActiveConversation((prev) => {
              if (!prev || prev.id !== targetConvId) return prev;
              return {
                ...prev,
                messages: (prev.messages || []).map((m) =>
                  m.id === targetMsgId ? { ...m, content: m.content + chunk } : m
                ),
              };
            });
          },
          onDone: (data) => {
            if (activeConvIdRef.current === targetConvId) {
              setLiveStatusDetail(null);
              setGenerationState("completed");
              setWaveState("idle");
              setTimeout(() => {
                if (activeConvIdRef.current === targetConvId) {
                  setGenerationState((curr) => (curr === "completed" ? "idle" : curr));
                }
              }, 600);
            }
            setActiveConversation((prev) => {
              if (!prev || prev.id !== targetConvId) return prev;
              return {
                ...prev,
                messages: (prev.messages || []).map((m) =>
                  m.id === targetMsgId
                    ? {
                        ...m,
                        id: data.message_id || m.id,
                        content: data.content || m.content,
                        status: "sent",
                        created_at: data.created_at || m.created_at,
                      }
                    : m
                ),
              };
            });
          },
          onError: (err) => {
            if (activeConvIdRef.current === targetConvId) {
              setLiveStatusDetail(null);
              setGenerationState("error");
              setWaveState("error");
              setTimeout(() => {
                if (activeConvIdRef.current === targetConvId) {
                  setGenerationState((curr) => (curr === "error" ? "idle" : curr));
                  setWaveState("idle");
                }
              }, 2500);
            }
            setActiveConversation((prev) => {
              if (!prev || prev.id !== targetConvId) return prev;
              return {
                ...prev,
                messages: (prev.messages || []).map((m) =>
                  m.id === targetMsgId
                    ? {
                        ...m,
                        status: "error",
                        error:
                          err.user_message ||
                          "Something went wrong while generating your response. Please try again.",
                      }
                    : m
                ),
              };
            });
          },
        }
      );
    } catch (err: unknown) {
      if ((err as { name?: string })?.name === "AbortError") {
        if (activeConvIdRef.current === targetConvId) {
          setGenerationState("cancelled");
          setWaveState("idle");
          setTimeout(() => {
            if (activeConvIdRef.current === targetConvId) {
              setGenerationState((curr) => (curr === "cancelled" ? "idle" : curr));
            }
          }, 600);
        }
        setActiveConversation((prev) => {
          if (!prev || prev.id !== targetConvId) return prev;
          return {
            ...prev,
            messages: (prev.messages || []).map((m) =>
              m.id === targetMsgId && m.status === "streaming"
                ? {
                    ...m,
                    status: m.content.trim() ? "sent" : "error",
                    error: m.content.trim() ? undefined : "Generation stopped.",
                  }
                : m
            ),
          };
        });
      } else {
        if (activeConvIdRef.current === targetConvId) {
          setGenerationState("error");
          setWaveState("error");
          setTimeout(() => {
            if (activeConvIdRef.current === targetConvId) {
              setGenerationState((curr) => (curr === "error" ? "idle" : curr));
              setWaveState("idle");
            }
          }, 2500);
        }
        const safeError = sanitizeErrorMessage(err instanceof Error ? err.message : "");
        setActiveConversation((prev) => {
          if (!prev || prev.id !== targetConvId) return prev;
          return {
            ...prev,
            messages: (prev.messages || []).map((m) =>
              m.id === targetMsgId
                ? {
                    ...m,
                    status: "error",
                    error:
                      safeError ||
                      "Something went wrong while generating your response. Please try again.",
                  }
                : m
            ),
          };
        });
      }
    } finally {
      inFlightSubmitRef.current.delete(targetConvId);
      activeStreamControllersRef.current.delete(targetConvId);
      if (abortControllerRef.current === abortController) {
        abortControllerRef.current = null;
      }
      if (activeConvIdRef.current === targetConvId) {
        setLiveStatusDetail(null);
        setIsSendingMessage(false);
      }
    }
  };

  const handleEditMessage = async (
    messageId: string,
    newContent: string,
    diffContext?: string,
    provider?: string,
    model?: string,
    attachmentIds?: string[],
    onSaved?: () => void
  ) => {
    const targetConvId = activeConversationId;
    if (
      !targetConvId ||
      inFlightSubmitRef.current.has(targetConvId) ||
      isSendingMessage ||
      activeStreamControllersRef.current.has(targetConvId)
    ) {
      return;
    }
    inFlightSubmitRef.current.add(targetConvId);

    const conv = activeConversation;
    if (!conv || !conv.messages) {
      inFlightSubmitRef.current.delete(targetConvId);
      return;
    }

    const targetIdx = conv.messages.findIndex((m) => m.id === messageId);
    if (targetIdx === -1) {
      inFlightSubmitRef.current.delete(targetConvId);
      return;
    }

    const previousConv = conv;

    const existingAttachmentIds =
      conv.messages[targetIdx].attachments?.map((a) => a.id) || [];
    const effectiveAttachmentIds = (
      attachmentIds ?? (existingAttachmentIds.length > 0 ? existingAttachmentIds : undefined)
    )?.filter((id) => Boolean(id) && !id.startsWith("inline-") && !id.startsWith("temp-"));

    const updatedUserMsg: Message = {
      ...conv.messages[targetIdx],
      clientKey: conv.messages[targetIdx].clientKey || conv.messages[targetIdx].id,
      content: newContent,
      status: "sent",
    };

    const asstTempId = `temp-asst-${Date.now()}`;
    const optimisticAsstMsg: Message = {
      id: asstTempId,
      clientKey: asstTempId,
      conversation_id: targetConvId,
      role: "assistant",
      content: "",
      status: "streaming",
      created_at: new Date().toISOString(),
    };

    const abortController = new AbortController();
    activeStreamControllersRef.current.set(targetConvId, abortController);
    abortControllerRef.current = abortController;

    const newMessages = [
      ...conv.messages.slice(0, targetIdx),
      updatedUserMsg,
      optimisticAsstMsg,
    ];

    setActiveConversation({
      ...conv,
      messages: newMessages,
    });

    const requestMode: ChatMode = githubMode ? "github" : "normal";
    setLiveStatusDetail(null);
    setIsSendingMessage(true);
    setWaveState("receiving");
    setGenerationType(diffContext ? "diff" : "chat");
    setGenerationState("submitting");

    setTimeout(() => {
      if (activeConvIdRef.current !== targetConvId) return;
      setGenerationState(diffContext ? "reviewing" : "thinking");
      setWaveState(diffContext ? "reviewing" : "thinking");
    }, 180);

    const targetProvider = provider || providerStatus?.active_provider;
    const effectiveModel =
      model && !["llm", "nvidia", "ollama", "default", "none"].includes(model.trim().toLowerCase())
        ? model.trim()
        : undefined;

    try {
      await conversationApi.streamEditMessage(
        targetConvId,
        messageId,
        {
          content: newContent,
          diffContext,
          provider: targetProvider,
          model: effectiveModel,
          attachmentIds: effectiveAttachmentIds,
          mode: requestMode,
          githubMode: requestMode === "github",
          githubRepo: requestMode === "github" ? activeRepoContext?.repository_full_name : undefined,
          clientRequestId: createClientRequestId(),
        },
        {
          signal: abortController.signal,
          onInspectionJob: ({ job }) => {
            // Edits keep their temporary message ID until onDone replaces it.
            setActiveConversation((prev) => !prev || prev.id !== targetConvId ? prev : {
              ...prev,
              messages: (prev.messages || []).map((m) =>
                m.id === asstTempId ? { ...m, inspectionJob: job } : m
              ),
            });
          },
          onStatus: (evt) => {
            if (activeConvIdRef.current === targetConvId) {
              setLiveStatusDetail(evt.detail || null);
            }
          },
          onRepoMeta: (meta) => {
            if (requestMode === "github" && activeConvIdRef.current === targetConvId) {
              setActiveRepoContext(() => ({
                conversation_id: targetConvId,
                repository_full_name: meta.repository,
                default_branch: meta.branch,
                selected_branch: meta.branch,
                last_inspected_commit: meta.commit_sha || null,
              }));
            }
            setActiveConversation((prev) => {
              if (!prev || prev.id !== targetConvId) return prev;
              return {
                ...prev,
                messages: (prev.messages || []).map((m) =>
                  m.id === asstTempId ? { ...m, repoMeta: meta } : m
                ),
              };
            });
          },
          onRepoSelect: (evt) => {
            setActiveConversation((prev) => {
              if (!prev || prev.id !== targetConvId) return prev;
              return {
                ...prev,
                messages: (prev.messages || []).map((m) =>
                  m.id === asstTempId ? { ...m, repoCandidates: evt.candidates } : m
                ),
              };
            });
          },
          onAck: (ackData) => {
            if (ackData.user_message_id) {
              setActiveConversation((prev) => {
                if (!prev || prev.id !== targetConvId) return prev;
                return {
                  ...prev,
                  messages: (prev.messages || []).map((m) =>
                    m.id === messageId || (m.role === "user" && m.id.startsWith("temp-user-"))
                      ? { ...m, id: ackData.user_message_id! }
                      : m
                  ),
                };
              });
            }
          },
          onSaved: () => {
            if (onSaved) onSaved();
          },
          onToken: (chunk) => {
            if (activeConvIdRef.current === targetConvId) {
              setGenerationState("streaming");
              setWaveState("responding");
            }
            setActiveConversation((prev) => {
              if (!prev || prev.id !== targetConvId) return prev;
              return {
                ...prev,
                messages: (prev.messages || []).map((m) =>
                  m.id === asstTempId ? { ...m, content: m.content + chunk } : m
                ),
              };
            });
          },
          onDone: (data) => {
            if (activeConvIdRef.current === targetConvId) {
              setLiveStatusDetail(null);
              setGenerationState("completed");
              setWaveState("idle");
              setTimeout(() => {
                if (activeConvIdRef.current === targetConvId) {
                  setGenerationState((curr) => (curr === "completed" ? "idle" : curr));
                }
              }, 600);
            }
            setActiveConversation((prev) => {
              if (!prev || prev.id !== targetConvId) return prev;
              return {
                ...prev,
                messages: (prev.messages || []).map((m) => {
                  if (m.id === asstTempId) {
                    return {
                      ...m,
                      id: data.message_id || m.id,
                      content: data.content || m.content,
                      status: "sent",
                      created_at: data.created_at || m.created_at,
                    };
                  }
                  if (data.user_message_id && (m.id === messageId || m.id.startsWith("temp-user-"))) {
                    return {
                      ...m,
                      id: data.user_message_id,
                    };
                  }
                  return m;
                }),
              };
            });
          },
          onError: (err) => {
            if (activeConvIdRef.current === targetConvId) {
              setLiveStatusDetail(null);
              setGenerationState("error");
              setWaveState("error");
              setTimeout(() => {
                if (activeConvIdRef.current === targetConvId) {
                  setGenerationState((curr) => (curr === "error" ? "idle" : curr));
                  setWaveState("idle");
                }
              }, 2500);
            }
            setActiveConversation((prev) => {
              if (!prev || prev.id !== targetConvId) return prev;
              return {
                ...prev,
                messages: (prev.messages || []).map((m) =>
                  m.id === asstTempId
                    ? {
                        ...m,
                        status: "error",
                        error:
                          err.user_message ||
                          "Something went wrong while generating your response. Please try again.",
                      }
                    : m
                ),
              };
            });
          },
        }
      );
    } catch (err: unknown) {
      if ((err as { name?: string })?.name === "AbortError") {
        if (activeConvIdRef.current === targetConvId) {
          setGenerationState("cancelled");
          setWaveState("idle");
          setTimeout(() => {
            if (activeConvIdRef.current === targetConvId) {
              setGenerationState((curr) => (curr === "cancelled" ? "idle" : curr));
            }
          }, 600);
        }
        setActiveConversation((prev) => {
          if (!prev || prev.id !== targetConvId) return prev;
          return {
            ...prev,
            messages: (prev.messages || []).map((m) =>
              m.id === asstTempId && m.status === "streaming"
                ? {
                    ...m,
                    status: m.content.trim() ? "sent" : "error",
                    error: m.content.trim() ? undefined : "Generation stopped.",
                  }
                : m
            ),
          };
        });
      } else {
        setActiveConversation(previousConv);
        if (activeConvIdRef.current === targetConvId) {
          setGenerationState("error");
          setWaveState("error");
          setTimeout(() => {
            if (activeConvIdRef.current === targetConvId) {
              setGenerationState((curr) => (curr === "error" ? "idle" : curr));
              setWaveState("idle");
            }
          }, 2500);
        }
        throw err;
      }
    } finally {
      inFlightSubmitRef.current.delete(targetConvId);
      activeStreamControllersRef.current.delete(targetConvId);
      if (abortControllerRef.current === abortController) {
        abortControllerRef.current = null;
      }
      if (activeConvIdRef.current === targetConvId) {
        setLiveStatusDetail(null);
        setIsSendingMessage(false);
      }
    }
  };

  const handleFeedbackMessage = async (
    messageId: string,
    feedback: "helpful" | "unhelpful" | null
  ) => {
    if (!activeConversationId) return;
    try {
      const updatedMsg = await conversationApi.setFeedback(
        activeConversationId,
        messageId,
        feedback
      );
      setActiveConversation((prev) => {
        if (!prev || !prev.messages) return prev;
        return {
          ...prev,
          messages: prev.messages.map((m) =>
            m.id === messageId ? { ...m, feedback: updatedMsg.feedback } : m
          ),
        };
      });
    } catch (err) {
      console.error("Failed to submit feedback:", err);
    }
  };

  const handleNewChat = useCallback(() => {
    activeSelectionVersionRef.current += 1;
    setIsMobileMenuOpen(false);
    if (isSendingMessage && abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
      setIsSendingMessage(false);
      setGenerationState("idle");
      setWaveState("idle");
    }
    setIsSendingMessage(false);
    setGenerationState("idle");
    setWaveState("idle");
    setIsMobileNavOpen(false);
    setActiveConversation(null);
    setActiveRepoContext(null);
    setGithubMode(false);
    setLiveStatusDetail(null);
    setIsLoadingActiveConversation(false);
    setGreetingSeed((prev) => prev + 1);
    navigateTo("chat", undefined);
  }, [isSendingMessage, navigateTo]);

  const handleSelectConversation = useCallback(
    (id: string) => {
      setIsMobileNavOpen(false);
      if (id === activeConversationId) {
        navigateTo("chat", id, true);
        return;
      }
      if (isSendingMessage && abortControllerRef.current) {
        abortControllerRef.current.abort();
        abortControllerRef.current = null;
        setIsSendingMessage(false);
        setGenerationState("idle");
        setWaveState("idle");
      }
      const cachedConv = conversationCacheRef.current.get(id);
      const cachedMode: ChatMode =
        cachedConv?.mode === "github"
          ? "github"
          : conversationModesRef.current.get(id) ?? "normal";
      setGithubMode(cachedMode === "github");
      setActiveRepoContext(repoContextCacheRef.current.get(id) ?? null);
      setLiveStatusDetail(null);
      if (cachedConv) {
        setIsLoadingActiveConversation(false);
        setActiveConversation(cachedConv);
      } else {
        setIsLoadingActiveConversation(true);
        setActiveConversation(null);
      }
      navigateTo("chat", id);
      const isGeneratingSelectedConversation = activeStreamControllersRef.current.has(id);
      setIsSendingMessage(isGeneratingSelectedConversation);
      setGenerationState(isGeneratingSelectedConversation ? "streaming" : "idle");
      setWaveState(isGeneratingSelectedConversation ? "responding" : "idle");
    },
    [activeConversationId, isSendingMessage, navigateTo]
  );

  const handleDeleteConversation = async (id: string) => {
    try {
      await conversationApi.delete(id);
      conversationCacheRef.current.delete(id);
      repoContextCacheRef.current.delete(id);
      conversationModesRef.current.delete(id);
      const remaining = conversations.filter((c) => c.id !== id);
      setConversations(remaining);
      if (activeConversationId === id) {
        if (remaining.length > 0) {
          setActiveConversationId(remaining[0].id);
        } else {
          handleNewChat();
        }
      }
    } catch (err) {
      console.error("Failed to delete conversation:", err);
    }
  };

  const handleRenameConversation = async (id: string, title: string) => {
    try {
      setConversations((prev) =>
        prev.map((c) => (c.id === id ? { ...c, title } : c))
      );
      const cached = conversationCacheRef.current.get(id);
      if (cached) {
        conversationCacheRef.current.set(id, { ...cached, title });
      }
      if (activeConversation?.id === id) {
        setActiveConversation((prev) => (prev ? { ...prev, title } : prev));
      }
      await conversationApi.update(id, { title });
    } catch (err) {
      console.error("Failed to rename conversation:", err);
      conversationApi.list().then(setConversations).catch(() => {});
    }
  };

  const handleTogglePinConversation = async (id: string, isPinned: boolean) => {
    try {
      setConversations((prev) =>
        prev.map((c) => (c.id === id ? { ...c, is_pinned: isPinned } : c))
      );
      const cached = conversationCacheRef.current.get(id);
      if (cached) {
        conversationCacheRef.current.set(id, { ...cached, is_pinned: isPinned });
      }
      if (activeConversation?.id === id) {
        setActiveConversation((prev) => (prev ? { ...prev, is_pinned: isPinned } : prev));
      }
      await conversationApi.update(id, { is_pinned: isPinned });
    } catch (err) {
      console.error("Failed to toggle pin:", err);
      conversationApi.list().then(setConversations).catch(() => {});
    }
  };

  const handleSetConversationSection = async (id: string, sectionName: string | null) => {
    try {
      setConversations((prev) =>
        prev.map((c) => (c.id === id ? { ...c, section_name: sectionName } : c))
      );
      const cached = conversationCacheRef.current.get(id);
      if (cached) {
        conversationCacheRef.current.set(id, { ...cached, section_name: sectionName });
      }
      if (activeConversation?.id === id) {
        setActiveConversation((prev) => (prev ? { ...prev, section_name: sectionName } : prev));
      }
      await conversationApi.update(id, { section_name: sectionName });
    } catch (err) {
      console.error("Failed to set section:", err);
      conversationApi.list().then(setConversations).catch(() => {});
    }
  };

  const handleArchiveConversation = async (id: string) => {
    try {
      setConversations((prev) =>
        prev.map((c) => (c.id === id ? { ...c, is_archived: true } : c))
      );
      const cached = conversationCacheRef.current.get(id);
      if (cached) {
        conversationCacheRef.current.set(id, { ...cached, is_archived: true });
      }
      if (activeConversationId === id) {
        const remainingActive = conversations.filter(
          (c) => c.id !== id && !c.is_archived
        );
        if (remainingActive.length > 0) {
          setActiveConversationId(remainingActive[0].id);
        } else {
          handleNewChat();
        }
      }
      await conversationApi.update(id, { is_archived: true });
    } catch (err) {
      console.error("Failed to archive conversation:", err);
      conversationApi.list(true).then(setConversations).catch(() => {});
    }
  };

  const handleUnarchiveConversation = async (id: string) => {
    try {
      setConversations((prev) =>
        prev.map((c) => (c.id === id ? { ...c, is_archived: false } : c))
      );
      await conversationApi.update(id, { is_archived: false });
    } catch (err) {
      console.error("Failed to unarchive conversation:", err);
      conversationApi.list(true).then(setConversations).catch(() => {});
    }
  };

  const handleDeleteReview = async (id: string) => {
    try {
      await reviewApi.delete(id);
      setReviews((prev) => prev.filter((r) => r.id !== id));
      if (selectedReview?.id === id) {
        setIsDetailOpen(false);
        setSelectedReview(null);
      }
      fetchOverviewMetrics().catch(() => {});
    } catch (err) {
      console.error("Failed to delete review:", err);
      throw err;
    }
  };

  const handleClearReviews = async () => {
    try {
      await reviewApi.clearAll();
      conversationModesRef.current.clear();
    conversationCacheRef.current.clear();
    repoContextCacheRef.current.clear();
    setReviews([]);
      setSelectedReview(null);
      setIsDetailOpen(false);
      fetchOverviewMetrics().catch(() => {});
    } catch (err) {
      console.error("Failed to clear reviews:", err);
      throw err;
    }
  };

  const handleOpenReviewDetail = async (review: Review, forceRefresh = false) => {
    const requestId = ++reviewDetailRequestRef.current;
    setSelectedReview(review);
    setIsDetailOpen(true);
    setReviewDetailError(null);
    const hasDetails =
      !forceRefresh && review.diff_content !== undefined && review.findings !== undefined;
    setIsReviewDetailLoading(!hasDetails);
    if (hasDetails) return;
    try {
      const full = await reviewApi.get(review.id);
      if (reviewDetailRequestRef.current === requestId) {
        setSelectedReview(full);
        setReviewDetailError(null);
      }
    } catch (err) {
      if (reviewDetailRequestRef.current === requestId) {
        setReviewDetailError(
          err instanceof Error
            ? `Could not load review details: ${err.message}`
            : "Could not load diff and agent findings. Please try again."
        );
      }
    } finally {
      if (reviewDetailRequestRef.current === requestId) setIsReviewDetailLoading(false);
    }
  };

  const handleUpdateFindingVerification = async (
    reviewId: string,
    findingId: string,
    status: "unreviewed" | "true_positive" | "false_positive" | "duplicate"
  ) => {
    const updated = await reviewApi.updateFindingVerification(
      reviewId,
      findingId,
      status
    );
    setSelectedReview((prev) => (prev && prev.id === reviewId ? updated : prev));
    setReviews((prev) =>
      prev.map((item) =>
        item.id === reviewId
          ? {
              ...item,
              verification_summary: updated.verification_summary,
            }
          : item
      )
    );
  };

  const handleRunHybridVerification = async (reviewId: string) => {
    const updated = await reviewApi.verifyFindings(reviewId);
    setSelectedReview((prev) => (prev && prev.id === reviewId ? updated : prev));
    setReviews((prev) =>
      prev.map((item) =>
        item.id === reviewId
          ? {
              ...item,
              verification_summary: updated.verification_summary,
            }
          : item
      )
    );
  };

  const handleReviewCreated = (review: Review) => {
    reviewDetailRequestRef.current += 1;
    setReviews((prev) => [review, ...prev]);
    setSelectedReview(review);
    setIsDetailOpen(true);
    setIsReviewDetailLoading(false);
    setReviewDetailError(null);
    const findings = review.findings || [];
    if (findings.some((f) => f.severity === "CRITICAL")) {
      sharedNexarionEmotionStore.dispatch({ type: "CRITICAL_FINDINGS_DETECTED" });
    } else if (findings.length === 0) {
      sharedNexarionEmotionStore.dispatch({ type: "AUDIT_PASSED_CLEAN" });
    } else {
      sharedNexarionEmotionStore.dispatch({ type: "CODE_REVIEW_COMPLETED" });
    }
    fetchOverviewMetrics().catch(() => {});
  };

  const handleStartReview = (sampleDiff?: string) => {
    setComposerInitialDiff(sampleDiff || "");
    setComposerTitle("");
    setComposerRepo("");
    setIsComposerLoadingDiff(false);
    setComposerDiffError(null);
    prDiffFetchRef.current = null;
    setIsComposerOpen(true);
  };

  const handleReviewPr = (pr: PullRequest) => {
    const title = pr.title || `Review PR #${pr.pr_number}`;
    const repo = pr.repository_name || "";
    setReviewingPrNumber(String(pr.pr_number));
    setComposerTitle(title);
    setComposerRepo(repo);
    setComposerInitialDiff("");
    setComposerDiffError(null);
    setIsComposerLoadingDiff(true);

    setIsComposerOpen(true);

    const fetchDiff = async () => {
      setIsComposerLoadingDiff(true);
      setComposerDiffError(null);
      try {
        let diffContent = "";
        if (repo && repo.includes("/")) {
          const [owner, repoName] = repo.split("/");
          const diffData = await githubApi.getDiff(owner, repoName, pr.pr_number);
          diffContent = diffData.diff;
        }
        setComposerInitialDiff(diffContent);
      } catch (err) {
        console.warn("Could not fetch remote diff for PR:", err);
        setComposerDiffError(err instanceof Error ? err.message : "Failed to load PR changes.");
      } finally {
        setIsComposerLoadingDiff(false);
        setReviewingPrNumber(null);
      }
    };

    prDiffFetchRef.current = fetchDiff;
    fetchDiff();
  };

  const handleToggleAgent = useCallback(
    async (agentId: string, isEnabled: boolean) => {
      // 1. Avoid duplicate requests if agent is already in the target state
      const currentAgent = agents.find((a) => a.agent_id === agentId);
      if (currentAgent && currentAgent.is_enabled === isEnabled) {
        return;
      }

      const previousConfirmedState = currentAgent ? currentAgent.is_enabled : !isEnabled;

      // 2. Increment per-agent sequence to prevent race conditions on rapid clicking
      const nextSeq = (agentToggleSeqRef.current.get(agentId) || 0) + 1;
      agentToggleSeqRef.current.set(agentId, nextSeq);

      // 3. Optimistic UI update: immediate transition (< 100ms)
      setAgents((prev) =>
        prev.map((a) => (a.agent_id === agentId ? { ...a, is_enabled: isEnabled } : a))
      );

      // 4. Send configuration update to backend asynchronously
      try {
        const updated = await agentApi.toggleAgent(agentId, isEnabled);
        // Only reconcile if this is still the latest user action
        if (agentToggleSeqRef.current.get(agentId) === nextSeq) {
          setAgents((prev) =>
            prev.map((a) => (a.agent_id === agentId ? { ...a, ...updated, is_enabled: updated.is_enabled } : a))
          );
        }
      } catch (err) {
        // Rollback if this request failed and no newer action was taken
        if (agentToggleSeqRef.current.get(agentId) === nextSeq) {
          setAgents((prev) =>
            prev.map((a) => (a.agent_id === agentId ? { ...a, is_enabled: previousConfirmedState } : a))
          );
          const rawMessage = err instanceof Error ? err.message : `Failed to update agent '${agentId}'.`;
          const safeMessage = sanitizeErrorMessage(rawMessage);
          setAgentToast({
            message: `Could not toggle agent: ${safeMessage}`,
            type: "error",
          });
          if (agentToastTimerRef.current) {
            clearTimeout(agentToastTimerRef.current);
          }
          agentToastTimerRef.current = setTimeout(() => {
            setAgentToast(null);
          }, 4500);
        }
      }
    },
    [agents]
  );

  const handleLogout = async () => {
    try {
      await authApi.logout();
    } catch {

    } finally {
      clearUserData();
      setGithubStatus(null);
      setGithubMode(false);
      setActiveRepoContext(null);
      navigateTo("chat", undefined);
      setIsAuthOpen(true);
    }
  };

  const handleAccountDeleted = () => {
    for (const ctrl of activeStreamControllersRef.current.values()) {
      try {
        ctrl.abort();
      } catch {

      }
    }
    activeStreamControllersRef.current.clear();
    if (abortControllerRef.current) {
      try {
        abortControllerRef.current.abort();
      } catch {

      }
      abortControllerRef.current = null;
    }
    clearToken();
    clearUserData();
    setGithubStatus(null);
    setGithubMode(false);
    setActiveRepoContext(null);
    setLiveStatusDetail(null);
    setPendingReauthToken(null);
    setPendingReauthError(null);
    navigateTo("chat", undefined, true);
    setAuthNotice("Your Nexarion account and all associated data have been permanently deleted.");
    setIsAuthOpen(true);
  };

  return (
    <div className="relative h-full h-[100dvh] w-full max-w-full bg-black text-white flex flex-col font-sans overflow-hidden">

      {isAuthChecking && (
        <div className="absolute top-0 left-0 right-0 h-0.5 bg-gradient-to-r from-transparent via-white/80 to-transparent animate-pulse z-50 pointer-events-none" />
      )}

      {/* Tap-anywhere backdrop to auto-close 3-dots mobile menu */}
      {isMobileMenuOpen && (
        <div
          className="fixed inset-0 z-20 bg-black/25 backdrop-blur-[1px] md:hidden cursor-pointer"
          onClick={() => setIsMobileMenuOpen(false)}
          onTouchStart={() => setIsMobileMenuOpen(false)}
          aria-hidden="true"
        />
      )}

      {/* Mobile Header Bar */}
      <header className="md:hidden flex-shrink-0 flex items-center justify-between px-2.5 sm:px-4 py-2 pt-[max(0.625rem,env(safe-area-inset-top))] bg-black/90 backdrop-blur-md border-b border-white/10 z-30">
        <div className="flex items-center gap-1 min-w-0">
          <button
            type="button"
            onClick={() => setIsMobileNavOpen(true)}
            className="w-11 h-11 flex items-center justify-center rounded-xl text-neutral-300 hover:text-white hover:bg-white/10 active:bg-white/20 transition-colors cursor-pointer flex-shrink-0"
            aria-label={isMobileNavOpen ? "Close sidebar" : "Open sidebar"}
            title="Open sidebar"
          >
            <MenuIcon className="w-5 h-5" />
          </button>

          {canGoBack && (
            <button
              type="button"
              onClick={handleGoBack}
              className="w-11 h-11 flex items-center justify-center rounded-xl text-neutral-300 hover:text-white hover:bg-white/10 active:bg-white/20 transition-colors flex-shrink-0 cursor-pointer"
              aria-label="Go back"
              title="Go back"
            >
              <BackIcon className="w-5 h-5" />
            </button>
          )}

          <div className="min-w-0 px-1.5 flex flex-col justify-center">
            {currentView === "chat" ? (
              <>
                <h1 className="text-sm sm:text-base font-semibold text-white tracking-tight truncate max-w-[160px] xs:max-w-[220px] sm:max-w-xs">
                  {activeConversation?.title || "NEXARION"}
                </h1>
                <span className="text-[11px] text-neutral-400 font-mono truncate block">
                  {activeConversation
                    ? `${activeConversation.messages?.length || 0} messages`
                    : "Coding Assistant"}
                </span>
              </>
            ) : (
              <>
                <h1 className="text-xs sm:text-sm font-semibold text-white tracking-tight truncate max-w-[180px] sm:max-w-xs capitalize">
                  {currentView === "prs"
                    ? "Pull Requests"
                    : currentView === "audit"
                    ? "Repo Audit"
                    : currentView === "history"
                    ? "Review History"
                    : currentView === "feedback"
                    ? "User Feedback"
                    : currentView}
                </h1>
                <span className="text-[11px] text-neutral-400 font-mono truncate block">
                  NEXARION Code Review
                </span>
              </>
            )}
          </div>
        </div>

        <div className="flex items-center gap-1 flex-shrink-0">
          <button
            type="button"
            onClick={() => setIsSearchOpen(true)}
            className="h-9 px-2.5 rounded-xl bg-white/5 hover:bg-white/10 active:bg-white/20 text-neutral-300 hover:text-white font-mono text-xs flex items-center gap-1.5 transition-colors cursor-pointer shadow-sm border border-white/10"
            title="Search chats (Ctrl + K)"
            aria-label="Search chats"
          >
            <SearchIcon className="w-4 h-4" />
            <span className="hidden xs:inline">Search</span>
          </button>

          <button
            type="button"
            onClick={handleNewChat}
            className="h-9 px-2.5 rounded-xl bg-white/10 hover:bg-white/20 active:bg-white/30 text-white font-mono text-xs flex items-center gap-1.5 transition-colors cursor-pointer shadow-sm border border-white/10"
            title="Start new conversation"
            aria-label="New chat"
          >
            <PlusIcon className="w-4 h-4" />
            <span className="hidden xs:inline">Chat</span>
          </button>

          <div className="relative" ref={mobileMenuRef}>
            <button
              type="button"
              onClick={() => setIsMobileMenuOpen((prev) => !prev)}
              className={`w-11 h-11 flex items-center justify-center rounded-xl text-neutral-400 hover:text-white hover:bg-white/10 active:bg-white/20 transition-colors cursor-pointer ${
                isMobileMenuOpen ? "text-white bg-white/10 ring-1 ring-white/25" : ""
              }`}
              aria-label="More actions"
              aria-expanded={isMobileMenuOpen}
              aria-haspopup="true"
              title="More actions"
            >
              <svg className="w-5 h-5" viewBox="0 0 24 24" fill="currentColor">
                <circle cx="12" cy="5" r="1.75" />
                <circle cx="12" cy="12" r="1.75" />
                <circle cx="12" cy="19" r="1.75" />
              </svg>
            </button>

            {isMobileMenuOpen && (
              <div
                role="menu"
                aria-orientation="vertical"
                className="absolute right-0 top-full mt-1.5 w-48 py-1.5 rounded-xl bg-neutral-900 border border-white/15 shadow-2xl z-50 animate-fade-in text-xs font-mono"
              >
                <button
                  type="button"
                  onClick={() => {
                    setIsMobileMenuOpen(false);
                    handleStartReview();
                  }}
                  className="w-full flex items-center gap-2.5 px-3.5 py-2.5 text-left text-neutral-200 hover:text-white hover:bg-white/10 transition-colors cursor-pointer"
                >
                  <CodeIcon className="w-4 h-4 text-neutral-400" />
                  <span>+ New Review</span>
                </button>

                {currentView === "chat" && activeConversation && (
                  <button
                    type="button"
                    onClick={() => {
                      setIsMobileMenuOpen(false);
                      handleDeleteConversation(activeConversation.id);
                    }}
                    className="w-full flex items-center gap-2.5 px-3.5 py-2.5 text-left text-red-400 hover:text-red-300 hover:bg-red-500/10 transition-colors cursor-pointer"
                  >
                    <CloseIcon className="w-4 h-4" />
                    <span>Delete Thread</span>
                  </button>
                )}

                <div className="my-1 border-t border-white/10" />

                <button
                  type="button"
                  onClick={() => {
                    setIsMobileMenuOpen(false);
                    setSettingsSection("all");
                    navigateTo("settings");
                  }}
                  className="w-full flex items-center gap-2.5 px-3.5 py-2.5 text-left text-neutral-300 hover:text-white hover:bg-white/10 transition-colors cursor-pointer"
                >
                  <SettingsIcon className="w-4 h-4 text-neutral-400" />
                  <span>Settings</span>
                </button>
              </div>
            )}
          </div>
        </div>
      </header>

      <div className="flex-1 flex w-full min-h-0 overflow-hidden relative">

        <Sidebar
          currentView={currentView}
          onSelectView={handleSelectView}
          conversations={conversations}
          activeConversationId={activeConversationId}
          onSelectConversation={handleSelectConversation}
          onNewChat={handleNewChat}
          onNewReview={() => handleStartReview()}
          onRenameConversation={handleRenameConversation}
          onTogglePinConversation={handleTogglePinConversation}
          onSetConversationSection={handleSetConversationSection}
          onArchiveConversation={handleArchiveConversation}
          onUnarchiveConversation={handleUnarchiveConversation}
          onDeleteConversation={handleDeleteConversation}
          onDeleteReview={handleDeleteReview}
          onOpenGitHub={() => setIsGitHubModalOpen(true)}
          reviews={reviews}
          user={user}
          adminNewFeedbackCount={adminNewFeedbackCount}
          isLoadingConversations={isLoadingConversations}
          onOpenSettings={() => {
            setSettingsSection("all");
            handleSelectView("settings");
          }}
          onOpenSettingsSection={(section) => {
            setSettingsSection(section);
            handleSelectView("settings");
          }}
          onLogout={handleLogout}
          onOpenAuth={() => setIsAuthOpen(true)}
          isMobileOpen={isMobileNavOpen}
          onCloseMobile={() => setIsMobileNavOpen(false)}
          onOpenSearch={() => setIsSearchOpen(true)}
          isCollapsed={isSidebarCollapsed}
          onToggleCollapse={handleToggleSidebarCollapse}
          sidebarWidth={sidebarWidth}
          onResizeWidth={handleResizeSidebarWidth}
        />

        <main
          className={`flex-1 flex flex-col min-w-0 transition-[padding] duration-200 w-full min-h-0 relative z-10 overflow-hidden main-layout-content ${
            isSidebarCollapsed ? "sidebar-collapsed md:pl-16" : ""
          }`}
        >

          {currentView !== "chat" && (
            <div className="hidden md:flex flex-shrink-0 items-center justify-between px-6 py-4 min-h-[61px] border-b border-white/10 bg-black/60 backdrop-blur-md">
              <button
                type="button"
                onClick={handleGoBack}
                className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-white/5 hover:bg-white/10 text-neutral-300 hover:text-white border border-white/10 text-xs font-mono transition-colors cursor-pointer"
                aria-label="Back"
                title="Back (Alt + Left Arrow)"
              >
                <BackIcon className="w-[18px] h-[18px]" />
                <span>Back</span>
              </button>
              <span className="text-xs font-mono text-neutral-400 capitalize">
                {currentView === "prs" ? "Pull Requests" : currentView === "feedback" ? "User Feedback" : currentView}
              </span>
            </div>
          )}

          <div className="flex-1 flex flex-col w-full min-w-0 min-h-0 relative">
            <div
              className={
                currentView === "chat"
                  ? "flex-1 flex flex-col w-full min-w-0 h-full min-h-0 overflow-hidden"
                  : "hidden"
              }
            >
              <AIConversationWorkspace
                conversation={activeConversation}
                isLoadingConversation={isLoadingActiveConversation}
                loadingConversationTitle={
                  conversations.find((item) => item.id === activeConversationId)?.title
                }
                user={user}
                generationState={generationState}
                generationType={generationType}
                onSendMessage={(
                  content,
                  diffContext,
                  provider,
                  model,
                  attachments,
                  selectedText,
                  selectedMessageId
                ) =>
                  handleSendMessage(
                    content,
                    diffContext,
                    provider,
                    model,
                    attachments,
                    false,
                    undefined,
                    selectedText,
                    selectedMessageId
                  )
                }
                onEditMessage={handleEditMessage}
                onNewConversation={handleNewChat}
                onDeleteConversation={handleDeleteConversation}
                onStartReview={handleStartReview}
                onNavigatePrs={() => handleSelectView("prs")}
                onNavigateAgents={() => handleSelectView("agents")}
                onNavigateHistory={() => handleSelectView("history")}
                onBack={canGoBack ? handleGoBack : undefined}
                activeProvider={
                  providerStatus?.active_provider === "nvidia"
                    ? "llm"
                    : providerStatus?.active_provider || "llm"
                }
                providerStatus={providerStatus}
                isSending={isSendingMessage}
                setWaveState={setWaveState}
                onRegenerateMessage={handleRegenerateMessage}
                onFeedbackMessage={handleFeedbackMessage}
                onRetryMessage={handleRetryMessage}
                onStopGeneration={handleStopGeneration}
                isSidebarCollapsed={isSidebarCollapsed}
                initialPrompt={pendingComposerPrompt}
                onPromptConsumed={() => setPendingComposerPrompt(null)}
                greetingSeed={greetingSeed}
                isFirstLoginWelcome={isFirstLoginWelcome}
                onConsumeFirstLoginWelcome={() => setIsFirstLoginWelcome(false)}
                githubMode={githubMode}
                onToggleGitHubMode={(next) => {
                  const target = typeof next === "boolean" ? next : !githubMode;
                  const nextMode: ChatMode = target ? "github" : "normal";
                  setGithubMode(target);
                  if (!target) {
                    setLiveStatusDetail(null);
                  }
                  if (activeConversationId) {
                    conversationModesRef.current.set(activeConversationId, nextMode);
                    setActiveConversation((prev) =>
                      prev && prev.id === activeConversationId ? { ...prev, mode: nextMode } : prev
                    );
                    setConversations((prev) =>
                      prev.map((c) => (c.id === activeConversationId ? { ...c, mode: nextMode } : c))
                    );
                    const cached = conversationCacheRef.current.get(activeConversationId);
                    if (cached) {
                      conversationCacheRef.current.set(activeConversationId, { ...cached, mode: nextMode });
                    }
                    conversationApi.update(activeConversationId, { mode: nextMode }).catch(() => {});
                  }
                  if (target) {
                    githubApi.getStatus().then(setGithubStatus).catch(() => {});
                  }
                }}
                githubStatus={githubStatus}
                isConnectingGitHub={isConnectingGitHub}
                activeRepoContext={activeRepoContext}
                liveStatusDetail={liveStatusDetail}
                onConnectGitHub={async () => {
                  if (!user) {
                    setIsAuthOpen(true);
                    return;
                  }
                  setIsConnectingGitHub(true);
                  try {
                    const oauthRes = await githubApi.getAuthUrl(window.location.origin);
                    if (oauthRes.url) {
                      window.location.href = oauthRes.url;
                      return;
                    }
                    handleSelectView("settings");
                  } catch {
                    handleSelectView("settings");
                  } finally {
                    setIsConnectingGitHub(false);
                  }
                }}
                onOpenGitHubSettings={() => handleSelectView("settings")}
                onResumeInspectionJob={handleResumeInspectionJob}
                onRetryFailedInspectionJob={handleRetryFailedInspectionJob}
                onCancelInspectionJob={handleCancelInspectionJob}
                onReconnectInspectionJob={handleReconnectInspectionJob}
                onSelectRepoCandidate={async (repo: GitHubRepo, prompt?: string) => {
                  if (activeConversationId) {
                    try {
                      const ctx = await githubApi.setConversationRepo(activeConversationId, {
                        repository_full_name: repo.full_name,
                        repository_id: String(repo.id),
                        default_branch: repo.default_branch,
                        selected_branch: repo.default_branch,
                      });
                      repoContextCacheRef.current.set(activeConversationId, ctx);
                      setActiveRepoContext(ctx);
                    } catch (err) {
                      console.warn("Failed saving repo selection:", err);
                    }
                  }
                  const resumePrompt = prompt?.trim() || `Explore ${repo.full_name}`;
                  void handleSendMessage(resumePrompt, undefined, undefined, undefined, undefined, false, repo.full_name);
                }}
              />
            </div>

            {currentView === "overview" && (
              <div className="flex-1 flex flex-col w-full h-full min-h-0 overflow-y-auto overscroll-y-contain">
                <OverviewPage
                  metrics={overviewMetrics}
                  isLoading={isOverviewLoading}
                  error={overviewError}
                  onRetry={fetchOverviewMetrics}
                  onStartReview={() => handleStartReview()}
                  onOpenReviewDetail={handleOpenReviewDetail}
                  onNavigatePrs={() => handleSelectView("prs")}
                  onNavigateAgents={() => handleSelectView("agents")}
                  onNavigateHistory={() => handleSelectView("history")}
                  onConnectGitHub={() => setIsGitHubModalOpen(true)}
                />
              </div>
            )}

            {currentView === "audit" && (
              <div className="flex-1 flex flex-col w-full h-full min-h-0 overflow-y-auto overscroll-y-contain chat-scroll-container">
                <AuditDashboardPage
                  user={user}
                  githubConnected={Boolean(user?.github_connected)}
                  onConnectGitHub={() => setIsGitHubModalOpen(true)}
                  onOpenAuth={() => setIsAuthOpen(true)}
                />
              </div>
            )}

            {currentView === "prs" && (
              <div className="flex-1 flex flex-col w-full h-full min-h-0 overflow-y-auto overscroll-y-contain">
                <PullRequestsPage
                  pullRequests={pullRequests}
                  isLoading={isPrsLoading}
                  error={prsError}
                  isGitHubConnected={Boolean(user?.github_connected)}
                  isReviewingId={reviewingPrNumber}
                  onRetry={fetchPullRequests}
                  onConnectGitHub={() => setIsGitHubModalOpen(true)}
                  onReviewPr={handleReviewPr}
                />
              </div>
            )}

            {currentView === "agents" && (
              <div className="flex-1 flex flex-col w-full h-full min-h-0 overflow-y-auto overscroll-y-contain">
                <AgentsPage agents={agents} onToggleAgent={handleToggleAgent} />
              </div>
            )}

            {currentView === "history" && (
              <div className="flex-1 flex flex-col w-full h-full min-h-0 overflow-y-auto overflow-x-hidden overscroll-y-contain">
                <HistoryPage
                  reviews={reviews}
                  onOpenReviewDetail={handleOpenReviewDetail}
                  onStartReview={() => handleStartReview()}
                  onDeleteReview={handleDeleteReview}
                  onClearReviews={handleClearReviews}
                />
              </div>
            )}

            {currentView === "settings" && (
              <div className="flex-1 flex flex-col w-full h-full min-h-0 overflow-y-auto overscroll-y-contain">
                <SettingsPage
                  user={user}
                  initialSection={settingsSection}
                  onUserUpdated={(updatedUser) => {
                    setUser(updatedUser);
                    try {
                      sessionStorage.setItem("nexarion_user_cache", JSON.stringify(updatedUser));
                    } catch {

                    }
                    if (updatedUser.github_connected) {
                      fetchOverviewMetrics();
                    } else {
                      setPullRequests([]);
                      setPrsError(null);
                      setGithubStatus((prev) =>
                        prev ? { ...prev, connected: false, connection_status: "disconnected" } : null
                      );
                    }
                  }}
                  onAccountDeleted={handleAccountDeleted}
                  pendingReauthToken={pendingReauthToken}
                  pendingReauthError={pendingReauthError}
                  onClearPendingReauth={() => {
                    setPendingReauthToken(null);
                    setPendingReauthError(null);
                  }}
                />
              </div>
            )}

            {currentView === "feedback" && (
              <div className="flex-1 flex flex-col w-full h-full min-h-0 overflow-y-auto overscroll-y-contain">
                <AdminFeedbackPage
                  currentUser={user}
                  onNavigateHome={() => handleSelectView("chat")}
                  onStatsUpdated={(s) => setAdminNewFeedbackCount(s.new_count)}
                />
              </div>
            )}
          </div>
        </main>
      </div>

      <ReviewComposerModal
        isOpen={isComposerOpen}
        onClose={() => {
          setIsComposerOpen(false);
          setIsComposerLoadingDiff(false);
          setComposerDiffError(null);
        }}
        onReviewCreated={handleReviewCreated}
        setWaveState={setWaveState}
        initialDiff={composerInitialDiff}
        initialTitle={composerTitle}
        initialRepo={composerRepo}
        isLoadingDiff={isComposerLoadingDiff}
        diffError={composerDiffError}
        onRetryFetchDiff={() => {
          if (prDiffFetchRef.current) {
            prDiffFetchRef.current();
          }
        }}
      />

      <ReviewDetailModal
        review={selectedReview}
        isOpen={isDetailOpen}
        isLoadingDetails={isReviewDetailLoading}
        detailError={reviewDetailError}
        onRetryLoadDetails={() => {
          if (selectedReview) void handleOpenReviewDetail(selectedReview, true);
        }}
        onUpdateFindingStatus={handleUpdateFindingVerification}
        onRunHybridVerification={handleRunHybridVerification}
        onClose={() => {
          setIsDetailOpen(false);
          setReviewDetailError(null);
        }}
      />

      <AuthModal
        isOpen={isAuthOpen}
        onClose={() => {
          setIsAuthOpen(false);
          setAuthNotice(null);
        }}
        notice={authNotice}
        onClearNotice={() => setAuthNotice(null)}
        onSuccess={(newUser) => {
          setAuthNotice(null);
          setUser(newUser);
          markUserWelcomed(newUser.id);
          setIsFirstLoginWelcome(true);
          setGreetingSeed((n) => n + 1);
          sharedNexarionEmotionStore.dispatch({ type: "USER_LOGGED_IN", userName: newUser.name });
          loadUserData(newUser);
        }}
      />

      <ResourceModal
        resource={activeResource}
        onClose={() => setActiveResource(null)}
      />

      <GitHubPrPickerModal
        isOpen={isGitHubModalOpen}
        onClose={() => setIsGitHubModalOpen(false)}
        onAttachDiff={(diffText, title) => {
          navigateTo("chat", undefined);
          setActiveConversation(null);
          const attachmentName =
            title.replace(/[^a-z0-9_-]+/gi, "-").replace(/^-|-$/g, "").slice(0, 100) ||
            "pull-request";
          const diffAttachment: Attachment = {
            id: `inline-diff-${Date.now()}`,
            filename: `${attachmentName}.diff`,
            file_type: "diff",
            mime_type: "text/x-diff",
            file_size: new Blob([diffText]).size,
            content: diffText,
            status: "ready",
            created_at: new Date().toISOString(),
          };
          void handleSendMessage(
            `Analyze this pull request: ${title}`,
            diffText,
            undefined,
            undefined,
            [diffAttachment],
            true
          );
        }}
        onReviewCreated={(review) => {
          handleReviewCreated(review);
        }}
        onOpenSettings={() => navigateTo("settings")}
      />

      <ChatSearchModal
        isOpen={isSearchOpen}
        onClose={() => setIsSearchOpen(false)}
        recentConversations={conversations}
        onSelectConversation={(id) => {
          handleSelectConversation(id);
          setIsSearchOpen(false);
        }}
      />

      {agentToast && (
        <div
          role="alert"
          className="fixed bottom-6 right-6 z-50 flex items-center gap-3 px-4 py-3 rounded-xl bg-neutral-900/95 border border-red-500/40 text-red-200 text-xs sm:text-sm shadow-2xl backdrop-blur-md animate-in fade-in slide-in-from-bottom-2 duration-200"
        >
          <span className="w-2 h-2 rounded-full bg-red-400 shrink-0" />
          <span className="font-sans">{agentToast.message}</span>
          <button
            type="button"
            onClick={() => setAgentToast(null)}
            className="ml-2 text-neutral-400 hover:text-white transition-colors text-base leading-none p-1"
            aria-label="Dismiss error notification"
          >
            &times;
          </button>
        </div>
      )}
    </div>
  );
};
