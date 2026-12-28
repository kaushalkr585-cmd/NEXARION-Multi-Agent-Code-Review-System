export type WaveState = "idle" | "receiving" | "thinking" | "reviewing" | "responding" | "error";

export type GenerationState =
  | "idle"
  | "submitting"
  | "connecting"
  | "thinking"
  | "streaming"
  | "reviewing"
  | "finalizing"
  | "completed"
  | "error"
  | "cancelled";

export type GenerationType = "chat" | "diff" | "review";

export type NavView = "chat" | "overview" | "audit" | "prs" | "agents" | "history" | "settings" | "feedback";

export interface User {
  id: string;
  name: string;
  email: string;
  avatar_url?: string | null;
  plan?: string;
  theme: string;
  role?: "user" | "admin" | string;
  github_connected: boolean;
  github_username?: string | null;
  auth_provider?: string;
  google_email?: string | null;
  google_linked?: boolean;
  has_password?: boolean;
  email_verified?: boolean;
  pending_email?: string | null;
  created_at: string;
}

export interface Attachment {
  id: string;
  filename: string;
  file_type: "pdf" | "txt" | "diff" | "code" | string;
  mime_type?: string;
  file_size: number;
  page_count?: number;
  chunk_count?: number;
  status?: "uploading" | "ready" | "error";
  error?: string;
  file?: File;
  content?: string;
  created_at?: string;
}

export interface FeedbackItem {
  id: string;
  user_id: string;
  user?: {
    id: string;
    name: string;
    email: string;
    avatar_url?: string | null;
    role: string;
  } | null;
  conversation_id?: string | null;
  message_id?: string | null;
  conversation_ref?: string | null;
  message_ref?: string | null;
  conversation_title?: string | null;
  category: string;
  details?: string | null;
  reported_response: string;
  status: "new" | "reviewing" | "resolved" | string;
  email_notification_status: "pending" | "sent" | "failed" | string;
  email_error?: string | null;
  email_message_id?: string | null;
  email_sent_at?: string | null;
  created_at: string;
  updated_at: string;
}

export interface FeedbackListResponse {
  items: FeedbackItem[];
  total: number;
  page: number;
  limit: number;
  pages: number;
}

export interface FeedbackStats {
  total: number;
  new_count: number;
  reviewing_count: number;
  resolved_count: number;
  failed_emails: number;
}


export type InspectionJobStatus =
  | "PENDING"
  | "RUNNING"
  | "COMPLETED"
  | "PARTIAL"
  | "FAILED"
  | "CANCELLED";

export interface InspectionStageState {
  status: "PENDING" | "RUNNING" | "COMPLETED" | "PARTIAL" | "FAILED" | string;
  started_at?: string | null;
  completed_at?: string | null;
  duration_ms?: number | null;
  retry_count?: number;
  error_type?: string | null;
  error_message?: string | null;
}

export interface InspectionReportSection {
  key: string;
  title: string;
  status: "PENDING" | "RUNNING" | "COMPLETED" | "FAILED" | string;
  content?: string;
  duration_ms?: number | null;
  retry_count?: number;
  model?: string | null;
  error_type?: string | null;
  error_message?: string | null;
}

export interface InspectionJob {
  id: string;
  conversation_id: string;
  message_id?: string | null;
  user_id?: string | null;
  repository: string;
  owner: string;
  repo: string;
  branch: string;
  commit_sha?: string | null;
  prompt: string;
  provider: string;
  model_name: string;
  chat_mode: ChatMode;
  status: InspectionJobStatus;
  current_stage: string;
  last_completed_checkpoint: string;
  cancel_requested: boolean;
  metrics: {
    discovered: number;
    retrieved: number;
    inspected: number;
    analysed: number;
    failed_files: number;
    completed_agents: string[];
    failed_agents?: Array<{ agent: string; error_type?: string; error_message?: string }>;
    total_report_sections: number;
    completed_report_sections: number;
    failed_report_sections?: number;
    current_section?: string | null;
    stage_timings_ms?: Record<string, number>;
  };
  stage_states?: Record<string, InspectionStageState>;
  report_sections?: InspectionReportSection[];
  final_report?: string;
  error_code?: string | null;
  error_message?: string | null;
  started_at?: string | null;
  completed_at?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface Message {
  id: string;
  clientKey?: string;
  generation_id?: string;
  conversation_id: string;
  role: "user" | "assistant" | "system";
  content: string;
  feedback?: "helpful" | "unhelpful" | null;
  status?: "sending" | "streaming" | "sent" | "error";
  error?: string;
  attachments?: Attachment[];
  repoCandidates?: GitHubRepo[];
  repoMeta?: {
    repository: string;
    branch: string;
    commit_sha?: string | null;
  };
  inspectionJob?: InspectionJob;
  connectionLost?: boolean;
  created_at: string;
}

export type ChatMode = "normal" | "github";

export interface Conversation {
  id: string;
  title: string;
  mode?: ChatMode;
  is_pinned?: boolean;
  is_archived?: boolean;
  is_shared?: boolean;
  section_name?: string | null;
  created_at: string;
  updated_at: string;
  message_count?: number;
  messages?: Message[];
  attachments?: Attachment[];
}

export interface ConversationSearchResult {
  id: string;
  title: string;
  match_type: "title" | "message" | "both";
  snippet: string;
  role?: "user" | "assistant" | null;
  created_at: string;
  updated_at: string;
  message_count: number;
  is_archived?: boolean;
}

export type FindingVerificationStatus =
  | "unreviewed"
  | "true_positive"
  | "false_positive"
  | "duplicate";

export type FindingDiffStatus =
  | "in_diff_added"
  | "in_diff_context"
  | "near_diff"
  | "off_diff"
  | "unknown";

export type FindingAiVerdict =
  | "likely_real"
  | "needs_check"
  | "likely_false_positive";

export interface FindingVerificationSummary {
  total_findings: number;
  confirmed_true_count: number;
  false_positive_count: number;
  duplicate_count: number;
  unreviewed_count: number;
  grounded_unique_count: number;
  possible_duplicate_count: number;
  off_diff_count: number;
  ai_verified_count?: number;
  likely_real_count?: number;
  needs_check_count?: number;
  likely_false_count?: number;
  precision?: number | null;
}

export interface Finding {
  id: string;
  agent: string;
  title: string;
  description: string;
  severity: "CRITICAL" | "ERROR" | "WARNING" | "INFO";
  category: "SECURITY" | "QUALITY" | "PERFORMANCE" | "DOCUMENTATION" | "STYLE";
  file_path: string;
  line_start: number;
  line_end?: number | null;
  suggested_fix?: string | null;
  rule_id?: string | null;
  evidence?: string | null;
  verification_status?: FindingVerificationStatus;
  source_type?: "static_rule" | "llm" | string;
  diff_status?: FindingDiffStatus | string;
  is_possible_duplicate?: boolean;
  duplicate_of_id?: string | null;
  consensus_agents?: string[];
  code_snippet?: string | null;
  grounding_reasons?: string[];
  ai_verdict?: FindingAiVerdict | string | null;
  ai_confidence?: number | null;
  ai_reason?: string | null;
  ai_verified_at?: string | null;
  ai_verifier_model?: string | null;
}

export interface Review {
  id: string;
  repository_name: string;
  pr_identifier: string;
  title: string;
  provider: string;
  model_name: string;
  agents_used: string[];
  finding_count: number;
  has_critical: boolean;
  duration_seconds: number;
  created_at: string;
  diff_content?: string;
  findings?: Finding[];
  verification_summary?: FindingVerificationSummary;
}

export interface ReviewJobStatus {
  status: "queued" | "running" | "completed" | "failed";
  agents: Record<string, "queued" | "running" | "completed" | "failed">;
  completed_agents: number;
  total_agents: number;
  review?: Review;
  error?: string;
}

export interface PullRequest {
  id: string;
  repository_name: string;
  pr_number: number;
  title: string;
  source_branch: string;
  target_branch: string;
  author: string;
  status: "open" | "closed" | "merged" | "draft";
  additions: number;
  deletions: number;
  changed_files: number;
  created_at: string;
}

export interface AgentConfig {
  id: string;
  agent_id: string;
  name: string;
  description: string;
  is_enabled: boolean;
  provider: string;
  model_name: string;
  capabilities: string[];
  options?: Record<string, unknown>;
}

export interface ProviderStatus {
  provider: string;
  name: string;
  is_available: boolean;
  current_model: string;
  endpoint: string;
  type: "local" | "cloud";
  note?: string | null;
  available_models?: string[];
}

export interface ProviderStatusResponse {
  active_provider: string;
  providers: ProviderStatus[];
}

export interface ProviderTestResponse {
  provider: string;
  success: boolean;
  message: string;
  latency_ms?: number | null;
  models?: string[];
}

export interface GitHubStatus {
  connected: boolean;
  username?: string | null;
  configured: boolean;
  auth_type: string;
  auth_method?: string;
  connection_status?: "connected" | "expired" | "revoked" | "disconnected" | "not_connected" | string;
  app_configured?: boolean;
  installation_id?: string | null;
}

export interface ConversationRepoContext {
  conversation_id: string;
  repository_full_name: string;
  repository_id?: string | null;
  default_branch: string;
  selected_branch: string;
  last_inspected_commit?: string | null;
}

export interface GitHubRepo {
  id: number;
  name: string;
  full_name: string;
  owner: string;
  private: boolean;
  html_url: string;
  default_branch: string;
  description?: string;
  language?: string;
  visibility?: string;
  updated_at?: string;
}

export interface GitHubPullRequest {
  number: number;
  title: string;
  state: string;
  author: string;
  html_url: string;
  created_at?: string;
  updated_at?: string;
  head_branch: string;
  base_branch: string;
  body?: string;
}

export interface OverviewMetrics {
  total_reviews: number;
  total_findings: number;
  critical_findings: number;
  pull_requests_count: number | null;
  open_pull_requests_count: number | null;
  active_agents_count: number;
  total_agents_count: number;
  github_connected: boolean;
  recent_reviews: Review[];
}

export type AuditJobStatus = "PENDING" | "RUNNING" | "COMPLETED" | "PARTIAL" | "FAILED" | "CANCELLED";

export interface AuditFindingItem {
  id: string;
  domain: "security" | "performance" | "bundle" | "architecture";
  severity: "critical" | "high" | "medium" | "low";
  rule_id: string;
  title: string;
  detail: string;
  file_path?: string | null;
  line?: number | null;
  recommendation: string;
}

export interface AuditErrorRecord {
  category: string;
  stage: string;
  message: string;
  recoverable: boolean;
  action_hint: string;
}

export interface AuditReport {
  audit_id: string;
  repository: string;
  branch: string;
  head_sha?: string | null;
  status: string;
  generated_at: string;
  duration_ms: number;
  intelligence: {
    repository: string;
    branch: string;
    architecture_style: string;
    primary_languages: string[];
    tech_stack: string[];
    detected_layers: string[];
    has_frontend: boolean;
    has_backend: boolean;
    has_docker: boolean;
    has_ci: boolean;
    total_indexed_files: number;
    capabilities?: {
      supports_production_build?: boolean;
      can_execute_production_build_here?: boolean;
      supports_bundle_analysis?: boolean;
      supports_lighthouse?: boolean;
      can_execute_lighthouse_here?: boolean;
      unavailable_reasons?: Record<string, string>;
    };
  };
  commits: {
    total_returned: number;
    latest_sha?: string | null;
    contributors: Array<{ author: string; commit_count: number }>;
    recent_commits: Array<{ sha: string; short_sha: string; message: string; author: string; date?: string }>;
  };
  build?: {
    overall_status: string;
    sandbox_isolation: string;
    total_duration_ms: number;
    targets: Array<{
      root_path: string;
      package_manager: string;
      bundler?: string | null;
      status: string;
      skipped_reason?: string | null;
      output_dir?: string | null;
      total_artifacts: number;
      total_size_bytes: number;
      total_gzip_bytes: number;
      js_bytes: number;
      css_bytes: number;
      errors: string[];
    }>;
  } | null;
  lighthouse?: {
    status: string;
    target_url?: string | null;
    source_mode: string;
    form_factor: string;
    reason?: string | null;
    scores: {
      performance?: number | null;
      accessibility?: number | null;
      best_practices?: number | null;
      seo?: number | null;
    };
    metrics: {
      first_contentful_paint_ms?: number | null;
      largest_contentful_paint_ms?: number | null;
      total_blocking_time_ms?: number | null;
      cumulative_layout_shift?: number | null;
      speed_index_ms?: number | null;
    };
    opportunities: Array<{
      id: string;
      title: string;
      display_value?: string | null;
      savings_ms?: number | null;
      severity: string;
    }>;
  } | null;
  bundle?: {
    status: string;
    measurement_mode: string;
    bundler?: string | null;
    total_js_bytes: number;
    total_js_gzip_bytes: number;
    total_css_bytes: number;
    sourcemap_count: number;
    oversized_chunk_count: number;
    code_splitting_detected: boolean;
    top_chunks: Array<{
      path: string;
      asset_type: string;
      raw_bytes: number;
      gzip_bytes: number;
      is_oversized: boolean;
    }>;
    heavy_dependencies_detected: Array<{ package: string; version: string; reason: string }>;
  } | null;
  security?: {
    status: string;
    files_scanned: number;
    dependencies_checked: number;
    dependency_audit_source: string;
    critical_count: number;
    high_count: number;
    medium_count: number;
    low_count: number;
  } | null;
  architecture?: {
    status: string;
    files_analyzed: number;
    total_lines_of_code: number;
    circular_dependencies_count: number;
    duplication_clusters: number;
    average_complexity?: number | null;
  } | null;
  unified_findings: AuditFindingItem[];
  executive_summary: string;
  recommendations: string[];
  errors: AuditErrorRecord[];
}

export interface AuditJob {
  id: string;
  repository: string;
  owner: string;
  repo: string;
  branch: string;
  head_sha?: string | null;
  target_url?: string | null;
  status: AuditJobStatus;
  current_stage: string;
  progress_percent: number;
  cancel_requested: boolean;
  stage_states: Record<string, { status: string; message?: string; error_category?: string }>;
  error_category?: string | null;
  error_message?: string | null;
  report?: AuditReport | null;
  summary_markdown?: string;
  started_at?: string | null;
  completed_at?: string | null;
  created_at?: string | null;
}

export interface AuditLogEntry {
  seq: number;
  event_type: string;
  level: string;
  message: string;
  created_at?: string | null;
}
