import type {
  AnalyzeRequest,
  AnalyzeResponse,
  ArtifactRoot,
  ArtifactTextResponse,
  ChatRequest,
  ChatResponse,
  Citation,
  ConversationHistoryResponse,
  ConversationSummary,
  GenerateTestsRequest,
  GenerateTestsResponse,
  HealthResponse,
  IngestionStatus,
  LoginRequest,
  LogoutResponse,
  RegisterRequest,
  RepositoryIngestResponse,
  RepositoryListResponse,
  RepositoryStatusResponse,
  TokenResponse,
  ToolCallTrace,
  UserPublic,
} from '../types/api';

const MOCK_DELAY_MS = 280;

const delay = (ms = MOCK_DELAY_MS) => new Promise((resolve) => setTimeout(resolve, ms));

const MOCK_USER: UserPublic = {
  user_id: '0123456789abcdef0123456789abcdef',
  username: 'evaluator',
  email: 'evaluator@codesense.dev',
  created_at: '2026-12-10T06:30:00Z',
};

const MOCK_ARCH_SVG = `<svg xmlns="http://www.w3.org/2000/svg" width="840" height="440" viewBox="0 0 840 440">
  <rect width="840" height="440" fill="#F8FAF9"/>
  <rect x="24" y="20" width="792" height="400" rx="8" fill="#FFFFFF" stroke="#D5D9D8" stroke-width="1.5"/>
  <text x="44" y="54" font-family="Plus Jakarta Sans, sans-serif" font-size="16" font-weight="700" fill="#191C1C">token-forge — Compilation &amp; Verification Architecture</text>
  <text x="44" y="74" font-family="Red Hat Mono, monospace" font-size="12" fill="#5C5F5E">docs/architecture-pipeline.svg • Cross-modal evidence artifact</text>

  <rect x="60" y="110" width="190" height="74" rx="6" fill="#F2F4F3" stroke="#757877" stroke-width="1.5"/>
  <text x="155" y="142" text-anchor="middle" font-family="Plus Jakarta Sans, sans-serif" font-size="14" font-weight="600" fill="#191C1C">CLI Entry</text>
  <text x="155" y="164" text-anchor="middle" font-family="Red Hat Mono, monospace" font-size="11" fill="#5C5F5E">src/cli.ts::runCli</text>

  <line x1="250" y1="147" x2="318" y2="147" stroke="#903F00" stroke-width="2"/>
  <polygon points="318,142 328,147 318,152" fill="#903F00"/>

  <rect x="328" y="110" width="210" height="74" rx="6" fill="#FFEDE5" stroke="#903F00" stroke-width="1.5"/>
  <text x="433" y="142" text-anchor="middle" font-family="Plus Jakarta Sans, sans-serif" font-size="14" font-weight="600" fill="#532200">YAML AST Resolver</text>
  <text x="433" y="164" text-anchor="middle" font-family="Red Hat Mono, monospace" font-size="11" fill="#903F00">src/parser/yaml-ast.ts:114</text>

  <line x1="538" y1="147" x2="604" y2="147" stroke="#006A61" stroke-width="2"/>
  <polygon points="604,142 614,147 604,152" fill="#006A61"/>

  <rect x="614" y="110" width="176" height="74" rx="6" fill="#E6F7F5" stroke="#006A61" stroke-width="1.5"/>
  <text x="702" y="142" text-anchor="middle" font-family="Plus Jakarta Sans, sans-serif" font-size="14" font-weight="600" fill="#003732">WCAG Contrast Gate</text>
  <text x="702" y="164" text-anchor="middle" font-family="Red Hat Mono, monospace" font-size="11" fill="#006A61">src/utils/contrast.ts:22</text>

  <line x1="702" y1="184" x2="702" y2="254" stroke="#006A61" stroke-width="2"/>
  <polygon points="697,254 702,264 707,254" fill="#006A61"/>

  <rect x="520" y="264" width="270" height="78" rx="6" fill="#FFFFFF" stroke="#005998" stroke-width="1.5"/>
  <text x="655" y="296" text-anchor="middle" font-family="Plus Jakarta Sans, sans-serif" font-size="14" font-weight="600" fill="#001D36">Tailwind Config Emitter</text>
  <text x="655" y="318" text-anchor="middle" font-family="Red Hat Mono, monospace" font-size="11" fill="#005998">src/emitter/tailwind.ts:48</text>

  <rect x="60" y="264" width="380" height="78" rx="6" fill="#F2F4F3" stroke="#D5D9D8" stroke-width="1.5"/>
  <text x="80" y="294" font-family="Plus Jakarta Sans, sans-serif" font-size="13" font-weight="600" fill="#191C1C">Cross-Modal Verification Notes</text>
  <text x="80" y="314" font-family="Rubik, sans-serif" font-size="12" fill="#5C5F5E">• Diagram shows synchronous contrast check before emission.</text>
  <text x="80" y="332" font-family="Rubik, sans-serif" font-size="12" fill="#5C5F5E">• Code skips contrast gate when --fast-emit flag is set.</text>
</svg>`;

const MOCK_FILES: Record<string, string[]> = {
  'src/parser/yaml-ast.ts': [
    'import { parseDocument } from "yaml";',
    'import { CyclicTokenError, MissingAliasError } from "./errors";',
    '',
    'export interface TokenNode {',
    '  path: string;',
    '  value?: string;',
    '  isAlias?: boolean;',
    '  ref?: string;',
    '  children: TokenNode[];',
    '}',
    '',
    'export interface ResolvedNode {',
    '  path: string;',
    '  resolvedValue: string;',
    '}',
    '',
    'const ALIAS_PATTERN = /^\\{([a-zA-Z0-9_.-]+)\\}$/;',
    '',
    'export function parseYamlTokens(raw: string): TokenNode {',
    '  const doc = parseDocument(raw);',
    '  return normalizeAst(doc.toJS(), []);',
    '}',
    '',
    'function normalizeAst(input: unknown, prefix: string[]): TokenNode {',
    '  const path = prefix.join(".");',
    '  if (typeof input === "string") {',
    '    const match = input.match(ALIAS_PATTERN);',
    '    return {',
    '      path,',
    '      value: input,',
    '      isAlias: Boolean(match),',
    '      ref: match ? match[1] : undefined,',
    '      children: [],',
    '    };',
    '  }',
    '  const entries = Object.entries((input ?? {}) as Record<string, unknown>);',
    '  return {',
    '    path,',
    '    children: entries.map(([k, v]) => normalizeAst(v, [...prefix, k])),',
    '  };',
    '}',
    '',
    '/** Recursively resolves {token.path} aliases in YAML AST. */',
    'export function resolveTokenRefs(',
    '  ast: TokenNode,',
    '  index: Map<string, TokenNode>,',
    '  seen = new Set<string>(),',
    '): ResolvedNode[] {',
    '  if (seen.has(ast.path)) {',
    '    throw new CyclicTokenError(ast.path);',
    '  }',
    '  seen.add(ast.path);',
    '  const results: ResolvedNode[] = [];',
    '  for (const node of ast.children) {',
    '    if (node.isAlias && node.ref) {',
    '      const target = index.get(node.ref);',
    '      if (!target) throw new MissingAliasError(node.ref);',
    '      results.push(...resolveTokenRefs(target, index, new Set(seen)));',
    '    } else if (node.children.length > 0) {',
    '      results.push(...resolveTokenRefs(node, index, new Set(seen)));',
    '    } else if (node.value !== undefined) {',
    '      results.push({ path: node.path, resolvedValue: node.value });',
    '    }',
    '  }',
    '  return results;',
    '}',
  ],
  'src/utils/contrast.ts': [
    'import { wcagContrast } from "culori";',
    '',
    'export class ContrastError extends Error {',
    '  constructor(message: string) {',
    '    super(message);',
    '    this.name = "ContrastError";',
    '  }',
    '}',
    '',
    'export function wcagLuminanceRatio(fg: string, bg: string): number {',
    '  const ratio = wcagContrast(fg, bg);',
    '  if (!Number.isFinite(ratio)) {',
    '    throw new ContrastError(`Invalid color pair: ${fg} on ${bg}`);',
    '  }',
    '  return ratio;',
    '}',
    '',
    '/** Enforces WCAG 2.1 AA minimum 4.5:1 contrast for foreground/surface pairs. */',
    'export function assertContrastAA(fg: string, bg: string): number {',
    '  const ratio = wcagLuminanceRatio(fg, bg);',
    '  if (ratio < 4.5) {',
    '    throw new ContrastError(`Ratio ${ratio.toFixed(2)}:1 below 4.5:1`);',
    '  }',
    '  return ratio;',
    '}',
  ],
  'src/emitter/tailwind.ts': [
    'import { assertContrastAA } from "../utils/contrast";',
    'import type { ResolvedNode } from "../parser/yaml-ast";',
    '',
    'export interface EmitOptions {',
    '  fastEmit?: boolean;',
    '  prefix?: string;',
    '}',
    '',
    'export function emitTailwindConfig(',
    '  tokens: ResolvedNode[],',
    '  options: EmitOptions = {},',
    '): string {',
    '  const colors: Record<string, string> = {};',
    '  for (const token of tokens) {',
    '    if (token.path.startsWith("colors.")) {',
    '      const key = token.path.replace(/^colors\\./, "").replace(/\\./g, "-");',
    '      colors[key] = token.resolvedValue;',
    '    }',
    '  }',
    '  if (!options.fastEmit && colors["primary"] && colors["on-primary"]) {',
    '    assertContrastAA(colors["on-primary"], colors["primary"]);',
    '  }',
    '  return `export default { theme: { extend: { colors: ${JSON.stringify(colors, null, 2)} } } };\\n`;',
    '}',
  ],
};

const INITIAL_REPO: RepositoryStatusResponse = {
  repo_id: 'repo_acme_token_forge_0001',
  owner_user_id: MOCK_USER.user_id,
  name: 'acme/token-forge',
  status: 'PARTIAL_READY',
  input_type: 'github_url',
  source_url: 'https://github.com/acme/token-forge',
  branch: 'main',
  commit_sha: '9f4a21c7e8b34a01',
  license_name: 'MIT',
  created_at: '2026-12-10T06:35:00Z',
  updated_at: '2026-12-10T06:36:14Z',
  total_files: 42,
  category_counts: {
    source_code: 24,
    documentation: 7,
    image: 3,
    pdf: 1,
    config: 4,
    log: 2,
    test_report: 1,
  },
  health: {
    status: 'PARTIAL_READY',
    parser_coverage_ratio: 0.952,
    total_evidence_objects: 186,
    total_symbols: 94,
    total_graph_edges: 218,
    total_cross_modal_links: 19,
    modalities: {
      code: true,
      docs: true,
      pdfs: true,
      images: true,
      logs_and_tests: true,
      api_and_sql: false,
    },
    indexes: {
      vector_index: true,
      bm25_index: true,
      code_graph: true,
      cross_modal_links: true,
      evidence_store: true,
    },
    limitations: [
      '2 legacy binary assets were skipped during OCR/vision extraction.',
      'No OpenAPI or SQL schema files were detected in this repository.',
    ],
    failed_files: [
      {
        relative_path: 'docs/assets/legacy-banner.psd',
        category: 'unsupported',
        stage: 'classification',
        reason: 'Unsupported binary image format (.psd)',
        fallback_applied: false,
      },
      {
        relative_path: 'docs/spec/old-theme-matrix.pdf',
        category: 'pdf',
        stage: 'ocr',
        reason: 'Page 4 contained scanned low-DPI table; partial text recovered',
        fallback_applied: true,
      },
    ],
    error_message: null,
  },
  error_message: null,
};

const SAMPLE_CITATIONS: Citation[] = [
  {
    citation_id: 'E1',
    evidence_id: 'ev_1111222233334444',
    modality: 'code',
    file_path: 'src/parser/yaml-ast.ts',
    start_line: 43,
    end_line: 64,
    page_number: null,
    artifact_ref: 'src/parser/yaml-ast.ts',
    artifact_root: 'source',
    symbol_names: ['resolveTokenRefs'],
    snippet:
      'export function resolveTokenRefs(ast: TokenNode, index: Map<string, TokenNode>, seen = new Set<string>()): ResolvedNode[] {\n  if (seen.has(ast.path)) throw new CyclicTokenError(ast.path);',
    verified: true,
  },
  {
    citation_id: 'E2',
    evidence_id: 'ev_5555666677778888',
    modality: 'image',
    file_path: 'docs/architecture-pipeline.svg',
    start_line: null,
    end_line: null,
    page_number: null,
    artifact_ref: 'docs/architecture-pipeline.svg',
    artifact_root: 'source',
    symbol_names: ['CLI Entry', 'YAML AST Resolver', 'WCAG Contrast Gate', 'Tailwind Config Emitter'],
    snippet:
      'Architecture diagram showing CLI Entry -> YAML AST Resolver -> WCAG Contrast Gate -> Tailwind Config Emitter. Note: diagram depicts synchronous contrast gate without conditional bypass.',
    verified: true,
  },
  {
    citation_id: 'E3',
    evidence_id: 'ev_9999aaaabbbbcccc',
    modality: 'code',
    file_path: 'src/emitter/tailwind.ts',
    start_line: 19,
    end_line: 23,
    page_number: null,
    artifact_ref: 'src/emitter/tailwind.ts',
    artifact_root: 'source',
    symbol_names: ['emitTailwindConfig'],
    snippet:
      'if (!options.fastEmit && colors["primary"] && colors["on-primary"]) {\n  assertContrastAA(colors["on-primary"], colors["primary"]);\n}',
    verified: true,
  },
  {
    citation_id: 'E4',
    evidence_id: 'ev_ddddeeeeffff0000',
    modality: 'pdf',
    file_path: 'docs/spec/old-theme-matrix.pdf',
    start_line: null,
    end_line: null,
    page_number: 2,
    artifact_ref: 'docs/spec/old-theme-matrix.pdf',
    artifact_root: 'source',
    symbol_names: [],
    snippet:
      'Section 2.3 Contrast Compliance: All foreground on-* tokens MUST pass WCAG 2.1 AA (4.5:1 ratio) prior to CSS/Tailwind config emission.',
    verified: true,
  },
];

const SAMPLE_TRACE: ToolCallTrace[] = [
  {
    step: 1,
    iteration: 1,
    tool_name: 'vector_search',
    arguments: { query: 'YAML token alias resolution contrast gate tailwind emit', modality: null },
    success: true,
    results_count: 6,
    duration_ms: 142.4,
    error: null,
  },
  {
    step: 2,
    iteration: 1,
    tool_name: 'cross_modal_links',
    arguments: { query: 'WCAG Contrast Gate', file_path: 'docs/architecture-pipeline.svg' },
    success: true,
    results_count: 3,
    duration_ms: 28.1,
    error: null,
  },
  {
    step: 3,
    iteration: 2,
    tool_name: 'visual_inspect',
    arguments: {
      file_path: 'docs/architecture-pipeline.svg',
      query: 'Verify whether the diagram indicates any bypass of the contrast check',
    },
    success: true,
    results_count: 1,
    duration_ms: 812.7,
    error: null,
  },
  {
    step: 4,
    iteration: 2,
    tool_name: 'inspect_file',
    arguments: { file_path: 'src/emitter/tailwind.ts', start_line: 1, end_line: 30 },
    success: true,
    results_count: 1,
    duration_ms: 9.2,
    error: null,
  },
];

const mockRepos = new Map<string, RepositoryStatusResponse>([[INITIAL_REPO.repo_id, INITIAL_REPO]]);
const mockPollCounts = new Map<string, number>();

const mockConversations = new Map<string, ConversationSummary[]>([
  [
    INITIAL_REPO.repo_id,
    [
      {
        conversation_id: 'conv_demo_001',
        repo_id: INITIAL_REPO.repo_id,
        title: 'YAML parsing & diagram consistency',
        created_at: '2026-12-10T06:40:00Z',
        updated_at: '2026-12-10T06:41:00Z',
        messages: [
          {
            message_id: 'msg_001',
            role: 'user',
            content:
              'How does token-forge resolve YAML aliases and validate contrast compared to the architecture diagram?',
            citations: [],
            findings: [],
            tool_trace: [],
            status: null,
            created_at: '2026-12-10T06:40:00Z',
          },
          {
            message_id: 'msg_002',
            role: 'assistant',
            content:
              '### Pipeline Summary\n\n`token-forge` resolves `{token.path}` aliases recursively in `resolveTokenRefs()` while tracking a `seen` set to reject cycles [E1].\n\n### Cross-Modal Consistency Check\n\n- The architecture diagram (`docs/architecture-pipeline.svg`) shows an **unconditional** WCAG Contrast Gate between the YAML AST Resolver and the Tailwind Config Emitter [E2].\n- The PDF theme specification similarly mandates WCAG 2.1 AA validation prior to emission [E4].\n- However, `emitTailwindConfig()` skips `assertContrastAA()` whenever `options.fastEmit` is truthy, and only checks the `primary`/`on-primary` pair [E3].',
            citations: SAMPLE_CITATIONS,
            findings: [],
            tool_trace: SAMPLE_TRACE,
            status: 'PARTIAL',
            created_at: '2026-12-10T06:41:00Z',
          },
        ],
      },
    ],
  ],
]);

export const mockApi = {
  async register(payload: RegisterRequest): Promise<TokenResponse> {
    await delay();
    return {
      access_token: 'mock-jwt-token-' + payload.username,
      token_type: 'bearer',
      expires_in_seconds: 28800,
      user: {
        ...MOCK_USER,
        username: payload.username,
        email: payload.email,
      },
    };
  },

  async login(payload: LoginRequest): Promise<TokenResponse> {
    await delay();
    return {
      access_token: 'mock-jwt-token-' + payload.identifier,
      token_type: 'bearer',
      expires_in_seconds: 28800,
      user: {
        ...MOCK_USER,
        username: payload.identifier.includes('@') ? 'evaluator' : payload.identifier,
      },
    };
  },

  async logout(): Promise<LogoutResponse> {
    await delay(120);
    return { message: 'Logged out successfully' };
  },

  async me(): Promise<UserPublic> {
    await delay(120);
    return MOCK_USER;
  },

  async getHealth(): Promise<HealthResponse> {
    await delay(100);
    return {
      status: 'ok',
      service: 'CodeSense (Mock Mode)',
      components: { ingestion: 'mock', orchestrator: 'mock' },
      gemini_configured: true,
    };
  },

  async listRepositories(): Promise<RepositoryListResponse> {
    await delay(180);
    return { repositories: Array.from(mockRepos.values()) };
  },

  async ingestGithub(
    githubUrl: string,
    branch?: string,
    name?: string,
  ): Promise<RepositoryIngestResponse> {
    await delay();
    const cleaned = githubUrl.replace(/\/+$/, '').split('/').slice(-2).join('/') || 'demo/repo';
    const repoId = `repo_${Date.now().toString(16)}`;
    const repoName = name?.trim() || cleaned;
    const now = new Date().toISOString();

    const record: RepositoryStatusResponse = {
      ...INITIAL_REPO,
      repo_id: repoId,
      name: repoName,
      status: 'QUEUED',
      input_type: 'github_url',
      source_url: githubUrl,
      branch: branch?.trim() || 'main',
      created_at: now,
      updated_at: now,
      health: null,
    };
    mockRepos.set(repoId, record);
    mockPollCounts.set(repoId, 0);

    return {
      repo_id: repoId,
      name: repoName,
      status: 'QUEUED',
      input_type: 'github_url',
      source_url: githubUrl,
      branch: branch?.trim() || 'main',
      commit_sha: null,
      license_name: null,
      message: 'Repository queued for ingestion (mock)',
    };
  },

  async ingestZip(file: File, name?: string): Promise<RepositoryIngestResponse> {
    await delay();
    const repoId = `repo_zip_${Date.now().toString(16)}`;
    const repoName = name?.trim() || file.name.replace(/\.zip$/i, '');
    const now = new Date().toISOString();

    const record: RepositoryStatusResponse = {
      ...INITIAL_REPO,
      repo_id: repoId,
      name: repoName,
      status: 'QUEUED',
      input_type: 'zip_upload',
      source_url: null,
      branch: null,
      created_at: now,
      updated_at: now,
      health: null,
    };
    mockRepos.set(repoId, record);
    mockPollCounts.set(repoId, 0);

    return {
      repo_id: repoId,
      name: repoName,
      status: 'QUEUED',
      input_type: 'zip_upload',
      source_url: null,
      branch: null,
      commit_sha: null,
      license_name: null,
      message: `ZIP archive "${file.name}" queued for ingestion (mock)`,
    };
  },

  async getStatus(repoId: string): Promise<RepositoryStatusResponse> {
    await delay(150);
    const repo = mockRepos.get(repoId) ?? INITIAL_REPO;
    if (repo.status === 'READY' || repo.status === 'PARTIAL_READY' || repo.status === 'FAILED') {
      return repo;
    }

    const step = (mockPollCounts.get(repoId) ?? 0) + 1;
    mockPollCounts.set(repoId, step);
    const stages: IngestionStatus[] = ['ACQUIRING', 'PREPROCESSING', 'INDEXING', 'READY'];
    const nextStatus = stages[Math.min(step - 1, stages.length - 1)];

    const updated: RepositoryStatusResponse = {
      ...repo,
      status: nextStatus,
      updated_at: new Date().toISOString(),
      health:
        nextStatus === 'READY'
          ? {
              ...INITIAL_REPO.health!,
              status: 'READY',
            }
          : null,
    };
    mockRepos.set(repoId, updated);
    return updated;
  },

  async getArtifactText(
    _repoId: string,
    path: string,
    startLine: number,
    endLine: number,
    _source: ArtifactRoot = 'source',
  ): Promise<ArtifactTextResponse> {
    await delay(140);
    const lines = MOCK_FILES[path] ?? [
      `// Preview excerpt for ${path}`,
      'export function placeholder() {',
      '  return "Mock artifact text";',
      '}',
    ];
    const safeStart = Math.max(1, Math.min(startLine, lines.length));
    const safeEnd = Math.max(safeStart, Math.min(endLine, lines.length));
    return {
      file_path: path,
      start_line: safeStart,
      end_line: safeEnd,
      total_lines: lines.length,
      content: lines.slice(safeStart - 1, safeEnd).join('\n'),
    };
  },

  async getArtifactBlobUrl(
    _repoId: string,
    _path: string,
    _source: ArtifactRoot = 'source',
  ): Promise<{ url: string; contentType: string }> {
    await delay(140);
    const blob = new Blob([MOCK_ARCH_SVG], { type: 'image/svg+xml' });
    return { url: URL.createObjectURL(blob), contentType: 'image/svg+xml' };
  },

  async getConversations(repoId: string): Promise<ConversationHistoryResponse> {
    await delay(140);
    return {
      repo_id: repoId,
      conversations: mockConversations.get(repoId) ?? [],
    };
  },

  async chat(payload: ChatRequest): Promise<ChatResponse> {
    await delay(450);
    const convId = payload.conversation_id ?? `conv_${Date.now().toString(16)}`;
    const now = new Date().toISOString();

    const needsClarification =
      !payload.clarification_response &&
      /\b(clarify|ambiguous|which service)\b/i.test(payload.query);

    const response: ChatResponse = needsClarification
      ? {
          conversation_id: convId,
          repo_id: payload.repo_id,
          investigation_type: 'code_understanding',
          status: 'NEEDS_CLARIFICATION',
          answer:
            'Multiple modules match your request (`src/parser/yaml-ast.ts` and `src/emitter/tailwind.ts`). Please specify which stage you want investigated [E1].',
          clarification_question:
            'Are you asking about YAML alias resolution in `yaml-ast.ts` or contrast enforcement in `tailwind.ts`?',
          citations: [SAMPLE_CITATIONS[0]],
          findings: [],
          limitations: [],
          unsupported_claims_removed: [],
          tool_trace: SAMPLE_TRACE.slice(0, 2),
          budget_usage: {
            iterations_used: 1,
            tool_calls_used: 2,
            input_tokens: 1840,
            output_tokens: 190,
            thinking_tokens: 320,
            latency_ms: 610,
          },
          created_at: now,
        }
      : {
          conversation_id: convId,
          repo_id: payload.repo_id,
          investigation_type: 'multimodal_analysis',
          status: 'PARTIAL',
          answer:
            `### Grounded Investigation${payload.clarification_response ? ` (${payload.clarification_response})` : ''}\n\n` +
            '1. **Alias resolution**: `resolveTokenRefs()` recursively walks `ast.children`, guarding against cycles via `seen.has(ast.path)` [E1].\n' +
            '2. **Diagram vs. code drift**: `docs/architecture-pipeline.svg` depicts an always-on WCAG Contrast Gate [E2], whereas `emitTailwindConfig()` skips `assertContrastAA()` when `options.fastEmit` is enabled and only checks `primary` / `on-primary` [E3].\n' +
            '3. **Specification requirement**: Page 2 of `docs/spec/old-theme-matrix.pdf` requires AA contrast checks across all `on-*` foreground pairs [E4].',
          clarification_question: null,
          citations: SAMPLE_CITATIONS,
          findings: [],
          limitations: [
            'Secondary surface token pairs (secondary, tertiary, error) have no unit test coverage in the indexed test reports.',
          ],
          unsupported_claims_removed: [
            'Removed claim that CLI defaults to --fast-emit=true because no CLI argument parser evidence confirmed that default.',
          ],
          tool_trace: SAMPLE_TRACE,
          budget_usage: {
            iterations_used: 2,
            tool_calls_used: 4,
            input_tokens: 4120,
            output_tokens: 512,
            thinking_tokens: 890,
            latency_ms: 1420,
          },
          created_at: now,
        };

    const existingList = mockConversations.get(payload.repo_id) ?? [];
    const existingConv = existingList.find((c) => c.conversation_id === convId);
    const userMsg = {
      message_id: `msg_u_${Date.now()}`,
      role: 'user',
      content: payload.clarification_response
        ? `${payload.query}\n\nClarification: ${payload.clarification_response}`
        : payload.query,
      citations: [],
      findings: [],
      tool_trace: [],
      status: null,
      created_at: now,
    };
    const asstMsg = {
      message_id: `msg_a_${Date.now() + 1}`,
      role: 'assistant',
      content: response.answer,
      citations: response.citations,
      findings: response.findings,
      tool_trace: response.tool_trace,
      status: response.status,
      created_at: now,
    };

    if (existingConv) {
      existingConv.messages.push(userMsg, asstMsg);
      existingConv.updated_at = now;
    } else {
      mockConversations.set(payload.repo_id, [
        {
          conversation_id: convId,
          repo_id: payload.repo_id,
          title: payload.query.slice(0, 48),
          created_at: now,
          updated_at: now,
          messages: [userMsg, asstMsg],
        },
        ...existingList,
      ]);
    }

    return response;
  },

  async analyze(payload: AnalyzeRequest): Promise<AnalyzeResponse> {
    await delay(500);
    return {
      repo_id: payload.repo_id,
      analysis_type: payload.analysis_type,
      status: 'PARTIAL',
      summary:
        `Completed **${payload.analysis_type.replace(/_/g, ' ')}** for target \`${payload.target}\`. ` +
        'Cross-modal verification found a documented architecture gate (`docs/architecture-pipeline.svg`) [E2] that can be bypassed in `emitTailwindConfig()` [E3], plus an unbounded alias recursion risk if `seen` is cloned per branch without depth limits [E1].',
      findings: [
        {
          title: 'Contrast gate bypassed under fastEmit flag',
          category: 'architecture_drift',
          severity: 'high',
          description:
            'The architecture diagram [E2] and PDF spec [E4] require WCAG 2.1 AA contrast validation on every emission, but `emitTailwindConfig` skips `assertContrastAA()` when `options.fastEmit` is true [E3].',
          file_path: 'src/emitter/tailwind.ts',
          start_line: 19,
          end_line: 23,
          recommendation:
            'Remove the `fastEmit` bypass or emit a non-zero exit warning and validate all `on-*` foreground/surface pairs.',
          citation_ids: ['E2', 'E3', 'E4'],
        },
        {
          title: 'Only primary/on-primary color pair is validated',
          category: 'accessibility_gap',
          severity: 'medium',
          description:
            '`emitTailwindConfig` checks `colors["on-primary"]` against `colors["primary"]`, leaving `secondary`, `tertiary`, and `error` surface pairings unverified [E3].',
          file_path: 'src/emitter/tailwind.ts',
          start_line: 19,
          end_line: 22,
          recommendation:
            'Iterate through every `on-<role>` key and assert WCAG AA contrast against its base `<role>` color.',
          citation_ids: ['E3', 'E4'],
        },
        {
          title: 'Recursive alias cloning increases memory on deep graphs',
          category: 'maintainability',
          severity: 'low',
          description:
            '`resolveTokenRefs` allocates a new `Set(seen)` on every recursive call without a max depth guard [E1].',
          file_path: 'src/parser/yaml-ast.ts',
          start_line: 53,
          end_line: 61,
          recommendation: 'Add a configurable max depth check (e.g. 32) alongside cycle detection.',
          citation_ids: ['E1'],
        },
      ],
      citations: SAMPLE_CITATIONS,
      limitations: [
        'Runtime CLI flags were not executed; static source inspection only.',
      ],
      tool_trace: SAMPLE_TRACE,
      budget_usage: {
        iterations_used: 2,
        tool_calls_used: 4,
        input_tokens: 3980,
        output_tokens: 640,
        thinking_tokens: 720,
        latency_ms: 1380,
      },
      created_at: new Date().toISOString(),
    };
  },

  async generateTests(payload: GenerateTestsRequest): Promise<GenerateTestsResponse> {
    await delay(520);
    const framework = payload.testing_framework?.trim() || 'vitest';
    const fullCode = `import { describe, it, expect } from "${framework}";
import { resolveTokenRefs, type TokenNode } from "../src/parser/yaml-ast";
import { CyclicTokenError, MissingAliasError } from "../src/parser/errors";

describe("resolveTokenRefs", () => {
  it("resolves nested alias references cleanly", () => {
    const base: TokenNode = { path: "colors.primary", value: "#903F00", children: [] };
    const alias: TokenNode = { path: "colors.brand", isAlias: true, ref: "colors.primary", children: [] };
    const root: TokenNode = { path: "", children: [base, alias] };
    const index = new Map<string, TokenNode>([["colors.primary", base]]);

    const resolved = resolveTokenRefs(root, index);
    expect(resolved).toContainEqual({ path: "colors.primary", resolvedValue: "#903F00" });
  });

  it("throws CyclicTokenError when an alias cycle is encountered", () => {
    const nodeA: TokenNode = { path: "colors.a", isAlias: true, ref: "colors.b", children: [] };
    const nodeB: TokenNode = { path: "colors.b", isAlias: true, ref: "colors.a", children: [] };
    const root: TokenNode = { path: "", children: [nodeA] };
    const index = new Map<string, TokenNode>([
      ["colors.a", nodeA],
      ["colors.b", nodeB],
    ]);

    expect(() => resolveTokenRefs(root, index)).toThrow(CyclicTokenError);
  });

  it("throws MissingAliasError for unresolved alias targets", () => {
    const broken: TokenNode = { path: "colors.accent", isAlias: true, ref: "colors.unknown", children: [] };
    const root: TokenNode = { path: "", children: [broken] };

    expect(() => resolveTokenRefs(root, new Map())).toThrow(MissingAliasError);
  });
});
`;

    return {
      repo_id: payload.repo_id,
      target_path: payload.target_path,
      symbol_name: payload.symbol_name ?? 'resolveTokenRefs',
      testing_framework: framework,
      status: 'COMPLETE',
      target_behavior_explanation:
        '`resolveTokenRefs()` recursively resolves `{token.path}` references against an indexed map of `TokenNode`s, raising `CyclicTokenError` if `ast.path` is already in `seen` and `MissingAliasError` if `node.ref` is absent from the index [E1].',
      suggested_test_file_path: 'tests/parser/yaml-ast.test.ts',
      full_test_code: fullCode,
      test_cases: [
        {
          name: 'resolves nested alias references cleanly',
          description: 'Verifies valid alias targets resolve to concrete hex values without error.',
          test_type: 'unit',
          code: 'expect(resolved).toContainEqual({ path: "colors.primary", resolvedValue: "#903F00" });',
        },
        {
          name: 'throws CyclicTokenError when an alias cycle is encountered',
          description: 'Confirms mutual A -> B -> A references terminate with CyclicTokenError.',
          test_type: 'edge_case',
          code: 'expect(() => resolveTokenRefs(root, index)).toThrow(CyclicTokenError);',
        },
        {
          name: 'throws MissingAliasError for unresolved alias targets',
          description: 'Ensures dangling references fail explicitly instead of emitting undefined.',
          test_type: 'error_handling',
          code: 'expect(() => resolveTokenRefs(root, new Map())).toThrow(MissingAliasError);',
        },
      ],
      citations: [SAMPLE_CITATIONS[0]],
      limitations: [],
      tool_trace: [SAMPLE_TRACE[0], SAMPLE_TRACE[3]],
      budget_usage: {
        iterations_used: 1,
        tool_calls_used: 2,
        input_tokens: 2340,
        output_tokens: 580,
        thinking_tokens: 410,
        latency_ms: 940,
      },
      manual_review_required: true,
      auto_executed: false,
      safety_notice:
        'Suggested unit tests are generated for manual review only and have NOT been executed automatically.',
      created_at: new Date().toISOString(),
    };
  },
};
