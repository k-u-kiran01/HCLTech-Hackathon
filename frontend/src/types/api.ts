/**
 * Shared API TypeScript types mirroring backend/app/schemas/{auth,repository,rag,evidence}.py.
 * Enums are string-literal unions of Pydantic enum values; Optional[T] is T | null.
 */

// ------------------------------------------------------------------------------
// Enums (string-literal unions matching Pydantic str Enums)
// ------------------------------------------------------------------------------

export type InputType = 'github_url' | 'zip_upload';

export type IngestionStatus =
  | 'QUEUED'
  | 'ACQUIRING'
  | 'PREPROCESSING'
  | 'INDEXING'
  | 'READY'
  | 'PARTIAL_READY'
  | 'FAILED';

export type FileCategory =
  | 'source_code'
  | 'documentation'
  | 'pdf'
  | 'image'
  | 'api_spec'
  | 'sql_schema'
  | 'log'
  | 'test_report'
  | 'config'
  | 'unsupported';

export type Modality =
  | 'code'
  | 'documentation'
  | 'pdf'
  | 'image'
  | 'log'
  | 'test_report'
  | 'api_spec'
  | 'sql_schema'
  | 'config'
  | 'finding';

export type LinkStatus = 'VERIFIED' | 'INFERRED';

export type ArtifactRoot = 'source' | 'artifacts';

export type InvestigationType =
  | 'code_understanding'
  | 'impact_analysis'
  | 'root_cause_analysis'
  | 'security_analysis'
  | 'test_generation'
  | 'multimodal_analysis';

export type AnalysisInvestigationType = Exclude<InvestigationType, 'test_generation'>;

export type ResponseStatus =
  | 'COMPLETE'
  | 'PARTIAL'
  | 'ABSTAINED'
  | 'NEEDS_CLARIFICATION';

export type ErrorCode =
  | 'AUTH_INVALID_CREDENTIALS'
  | 'AUTH_CONFLICT'
  | 'FORBIDDEN_REPO_ACCESS'
  | 'INVALID_GITHUB_URL'
  | 'INVALID_ZIP_ARCHIVE'
  | 'PAYLOAD_TOO_LARGE'
  | 'INVALID_PATH'
  | 'REPO_NOT_READY'
  | 'NOT_FOUND'
  | 'VALIDATION_ERROR'
  | 'LLM_UNAVAILABLE'
  | 'INTERNAL_ERROR';

export type ToolName =
  | 'vector_search'
  | 'bm25_search'
  | 'symbol_lookup'
  | 'graph_traverse'
  | 'inspect_file'
  | 'visual_inspect'
  | 'cross_modal_links'
  | 'static_security_scan';

export type FindingSeverity = 'info' | 'low' | 'medium' | 'high' | 'critical';

// ------------------------------------------------------------------------------
// Auth schemas (backend/app/schemas/auth.py)
// ------------------------------------------------------------------------------

export interface RegisterRequest {
  username: string;
  email: string;
  password: string;
}

export interface LoginRequest {
  identifier: string;
  password: string;
}

export interface UserPublic {
  user_id: string;
  username: string;
  email: string;
  created_at: string;
}

export interface TokenResponse {
  access_token: string;
  token_type: string;
  expires_in_seconds: number;
  user: UserPublic;
}

export interface LogoutResponse {
  message: string;
}

// ------------------------------------------------------------------------------
// Repository schemas (backend/app/schemas/repository.py)
// ------------------------------------------------------------------------------

export interface FailedFileRecord {
  relative_path: string;
  category: FileCategory;
  stage: string;
  reason: string;
  fallback_applied: boolean;
}

export interface ModalityAvailability {
  code: boolean;
  docs: boolean;
  pdfs: boolean;
  images: boolean;
  logs_and_tests: boolean;
  api_and_sql: boolean;
}

export interface IndexReadiness {
  vector_index: boolean;
  bm25_index: boolean;
  code_graph: boolean;
  cross_modal_links: boolean;
  evidence_store: boolean;
}

export interface HealthCheckResult {
  status: IngestionStatus;
  parser_coverage_ratio: number;
  total_evidence_objects: number;
  total_symbols: number;
  total_graph_edges: number;
  total_cross_modal_links: number;
  modalities: ModalityAvailability;
  indexes: IndexReadiness;
  limitations: string[];
  failed_files: FailedFileRecord[];
  error_message: string | null;
}

export interface RepositoryIngestResponse {
  repo_id: string;
  name: string;
  status: IngestionStatus;
  input_type: InputType;
  source_url: string | null;
  branch: string | null;
  commit_sha: string | null;
  license_name: string | null;
  message: string;
}

export interface RepositoryStatusResponse {
  repo_id: string;
  owner_user_id: string;
  name: string;
  status: IngestionStatus;
  input_type: InputType;
  source_url: string | null;
  branch: string | null;
  commit_sha: string | null;
  license_name: string | null;
  created_at: string;
  updated_at: string;
  total_files: number;
  category_counts: Record<string, number>;
  health: HealthCheckResult | null;
  error_message: string | null;
}

export interface RepositoryListResponse {
  repositories: RepositoryStatusResponse[];
}

// ------------------------------------------------------------------------------
// RAG, Analysis, Citations, Traces & Tests (backend/app/schemas/rag.py)
// ------------------------------------------------------------------------------

export interface ErrorResponse {
  detail: string;
  error_code: ErrorCode;
  errors?: Record<string, unknown>[] | null;
}

export interface ToolCallTrace {
  step: number;
  iteration: number;
  tool_name: ToolName;
  arguments: Record<string, unknown>;
  success: boolean;
  results_count: number;
  duration_ms: number;
  error: string | null;
}

export interface Citation {
  citation_id: string;
  evidence_id: string;
  modality: Modality;
  file_path: string;
  start_line: number | null;
  end_line: number | null;
  page_number: number | null;
  artifact_ref: string | null;
  artifact_root: ArtifactRoot;
  symbol_names: string[];
  snippet: string;
  verified: boolean;
}

export interface AnalysisFinding {
  title: string;
  category: string;
  severity: FindingSeverity;
  description: string;
  file_path: string | null;
  start_line: number | null;
  end_line: number | null;
  recommendation: string | null;
  citation_ids: string[];
}

export interface BudgetUsage {
  iterations_used: number;
  tool_calls_used: number;
  input_tokens: number;
  output_tokens: number;
  thinking_tokens: number;
  latency_ms: number;
}

export interface ChatRequest {
  repo_id: string;
  query: string;
  conversation_id?: string | null;
  clarification_response?: string | null;
}

export interface ChatResponse {
  conversation_id: string;
  repo_id: string;
  investigation_type: InvestigationType;
  status: ResponseStatus;
  answer: string;
  clarification_question: string | null;
  citations: Citation[];
  findings: AnalysisFinding[];
  limitations: string[];
  unsupported_claims_removed: string[];
  tool_trace: ToolCallTrace[];
  budget_usage: BudgetUsage;
  created_at: string;
}

export interface AnalyzeRequest {
  repo_id: string;
  analysis_type: AnalysisInvestigationType;
  target: string;
  additional_context?: string | null;
}

export interface AnalyzeResponse {
  repo_id: string;
  analysis_type: InvestigationType;
  status: ResponseStatus;
  summary: string;
  findings: AnalysisFinding[];
  citations: Citation[];
  limitations: string[];
  tool_trace: ToolCallTrace[];
  budget_usage: BudgetUsage;
  created_at: string;
}

export interface GenerateTestsRequest {
  repo_id: string;
  target_path: string;
  symbol_name?: string | null;
  testing_framework?: string | null;
  focus_notes?: string | null;
}

export interface GeneratedTestCase {
  name: string;
  description: string;
  test_type: string;
  code: string;
}

export interface GenerateTestsResponse {
  repo_id: string;
  target_path: string;
  symbol_name: string | null;
  testing_framework: string;
  status: ResponseStatus;
  target_behavior_explanation: string;
  suggested_test_file_path: string;
  full_test_code: string;
  test_cases: GeneratedTestCase[];
  citations: Citation[];
  limitations: string[];
  tool_trace: ToolCallTrace[];
  budget_usage: BudgetUsage;
  manual_review_required: boolean;
  auto_executed: boolean;
  safety_notice: string;
  created_at: string;
}

export interface StoredMessage {
  message_id: string;
  role: string;
  content: string;
  citations: Citation[];
  findings: AnalysisFinding[];
  tool_trace: ToolCallTrace[];
  status: ResponseStatus | null;
  created_at: string;
}

export interface ConversationSummary {
  conversation_id: string;
  repo_id: string;
  title: string;
  created_at: string;
  updated_at: string;
  messages: StoredMessage[];
}

export interface ConversationHistoryResponse {
  repo_id: string;
  conversations: ConversationSummary[];
}

// ------------------------------------------------------------------------------
// Supporting REST responses (docs/SHARED_CONTRACTS.md §5.3)
// ------------------------------------------------------------------------------

export interface ArtifactTextResponse {
  file_path: string;
  start_line: number;
  end_line: number;
  total_lines: number;
  content: string;
}

export interface HealthResponse {
  status: string;
  service: string;
  components: Record<string, string>;
  gemini_configured: boolean;
}
