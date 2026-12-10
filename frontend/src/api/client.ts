import type {
  AnalyzeRequest,
  AnalyzeResponse,
  ArtifactRoot,
  ArtifactTextResponse,
  ChatRequest,
  ChatResponse,
  ConversationHistoryResponse,
  ErrorCode,
  ErrorResponse,
  GenerateTestsRequest,
  GenerateTestsResponse,
  HealthResponse,
  LoginRequest,
  LogoutResponse,
  RegisterRequest,
  RepositoryIngestResponse,
  RepositoryListResponse,
  RepositoryStatusResponse,
  TokenResponse,
  UserPublic,
} from '../types/api';
import { mockApi } from './mockApi';

export const TOKEN_STORAGE_KEY = 'codesense_token';

const API_BASE_URL = (import.meta.env.VITE_API_BASE_URL || 'http://localhost:8000').replace(
  /\/+$/,
  '',
);

export const IS_MOCK_MODE = import.meta.env.VITE_USE_MOCK_API === 'true';

export class ApiError extends Error {
  status: number;
  errorCode: ErrorCode | 'NETWORK_ERROR';
  detail: string;
  errors: Record<string, unknown>[] | null;

  constructor(
    status: number,
    detail: string,
    errorCode: ErrorCode | 'NETWORK_ERROR' = 'INTERNAL_ERROR',
    errors: Record<string, unknown>[] | null = null,
  ) {
    super(detail);
    this.name = 'ApiError';
    this.status = status;
    this.detail = detail;
    this.errorCode = errorCode;
    this.errors = errors;
  }
}

type UnauthorizedHandler = () => void;
let unauthorizedHandler: UnauthorizedHandler | null = null;

export function setUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  unauthorizedHandler = handler;
}

export function getToken(): string | null {
  try {
    return window.localStorage.getItem(TOKEN_STORAGE_KEY);
  } catch {
    return null;
  }
}

export function setToken(token: string): void {
  try {
    window.localStorage.setItem(TOKEN_STORAGE_KEY, token);
  } catch {
    // Ignore storage quota errors
  }
}

export function clearToken(): void {
  try {
    window.localStorage.removeItem(TOKEN_STORAGE_KEY);
  } catch {
    // Ignore storage errors
  }
}

function buildAuthHeaders(extra?: HeadersInit): Headers {
  const headers = new Headers(extra);
  const token = getToken();
  if (token) {
    headers.set('Authorization', `Bearer ${token}`);
  }
  return headers;
}

async function handleErrorResponse(response: Response, triggerLogoutOn401: boolean): Promise<never> {
  let parsed: Partial<ErrorResponse> | null = null;
  try {
    parsed = (await response.json()) as Partial<ErrorResponse>;
  } catch {
    parsed = null;
  }

  const errorCode: ErrorCode | 'NETWORK_ERROR' = parsed?.error_code ?? 'INTERNAL_ERROR';
  let detail = parsed?.detail || `Request failed with status ${response.status}`;

  if (response.status === 503 && errorCode === 'LLM_UNAVAILABLE') {
    detail = 'Gemini API key not configured';
  }

  if (response.status === 401 && triggerLogoutOn401) {
    clearToken();
    unauthorizedHandler?.();
  }

  throw new ApiError(response.status, detail, errorCode, parsed?.errors ?? null);
}

async function requestJson<T>(
  path: string,
  options: {
    method?: string;
    body?: unknown;
    auth?: boolean;
    triggerLogoutOn401?: boolean;
  } = {},
): Promise<T> {
  const { method = 'GET', body, auth = true, triggerLogoutOn401 = auth } = options;
  const headers = auth ? buildAuthHeaders() : new Headers();
  if (body !== undefined) {
    headers.set('Content-Type', 'application/json');
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch {
    throw new ApiError(
      0,
      `Unable to reach CodeSense API at ${API_BASE_URL}. Ensure the backend server is running.`,
      'NETWORK_ERROR',
    );
  }

  if (!response.ok) {
    return handleErrorResponse(response, triggerLogoutOn401);
  }

  return (await response.json()) as T;
}

async function requestMultipart<T>(path: string, formData: FormData): Promise<T> {
  const headers = buildAuthHeaders();

  let response: Response;
  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      method: 'POST',
      headers,
      body: formData,
    });
  } catch {
    throw new ApiError(
      0,
      `Unable to reach CodeSense API at ${API_BASE_URL}. Ensure the backend server is running.`,
      'NETWORK_ERROR',
    );
  }

  if (!response.ok) {
    return handleErrorResponse(response, true);
  }

  return (await response.json()) as T;
}

export const apiClient = {
  async register(payload: RegisterRequest): Promise<TokenResponse> {
    if (IS_MOCK_MODE) {
      const res = await mockApi.register(payload);
      setToken(res.access_token);
      return res;
    }
    const res = await requestJson<TokenResponse>('/api/auth/register', {
      method: 'POST',
      body: payload,
      auth: false,
    });
    setToken(res.access_token);
    return res;
  },

  async login(payload: LoginRequest): Promise<TokenResponse> {
    if (IS_MOCK_MODE) {
      const res = await mockApi.login(payload);
      setToken(res.access_token);
      return res;
    }
    const res = await requestJson<TokenResponse>('/api/auth/login', {
      method: 'POST',
      body: payload,
      auth: false,
    });
    setToken(res.access_token);
    return res;
  },

  async logout(): Promise<LogoutResponse> {
    if (IS_MOCK_MODE) {
      clearToken();
      return mockApi.logout();
    }
    try {
      return await requestJson<LogoutResponse>('/api/auth/logout', {
        method: 'POST',
        auth: true,
        triggerLogoutOn401: false,
      });
    } finally {
      clearToken();
    }
  },

  async me(): Promise<UserPublic> {
    if (IS_MOCK_MODE) {
      return mockApi.me();
    }
    return requestJson<UserPublic>('/api/auth/me', { method: 'GET', auth: true });
  },

  async getHealth(): Promise<HealthResponse> {
    if (IS_MOCK_MODE) {
      return mockApi.getHealth();
    }
    return requestJson<HealthResponse>('/api/health', { method: 'GET', auth: false });
  },

  async ingestGithub(
    githubUrl: string,
    branch?: string,
    name?: string,
    includePaths?: string,
  ): Promise<RepositoryIngestResponse> {
    if (IS_MOCK_MODE) {
      return mockApi.ingestGithub(githubUrl, branch, name);
    }
    const formData = new FormData();
    formData.append('github_url', githubUrl.trim());
    if (branch?.trim()) formData.append('branch', branch.trim());
    if (name?.trim()) formData.append('name', name.trim());
    if (includePaths?.trim()) formData.append('include_paths', includePaths.trim());
    return requestMultipart<RepositoryIngestResponse>('/api/repository/ingest', formData);
  },

  async ingestZip(
    file: File,
    name?: string,
    includePaths?: string,
  ): Promise<RepositoryIngestResponse> {
    if (IS_MOCK_MODE) {
      return mockApi.ingestZip(file, name);
    }
    const formData = new FormData();
    formData.append('file', file);
    if (name?.trim()) formData.append('name', name.trim());
    if (includePaths?.trim()) formData.append('include_paths', includePaths.trim());
    return requestMultipart<RepositoryIngestResponse>('/api/repository/ingest', formData);
  },

  async getStatus(repoId: string): Promise<RepositoryStatusResponse> {
    if (IS_MOCK_MODE) {
      return mockApi.getStatus(repoId);
    }
    return requestJson<RepositoryStatusResponse>(
      `/api/repository/${encodeURIComponent(repoId)}/status`,
    );
  },

  async listRepositories(): Promise<RepositoryListResponse> {
    if (IS_MOCK_MODE) {
      return mockApi.listRepositories();
    }
    return requestJson<RepositoryListResponse>('/api/repositories');
  },

  async getArtifactText(
    repoId: string,
    path: string,
    startLine: number,
    endLine: number,
    source: ArtifactRoot = 'source',
  ): Promise<ArtifactTextResponse> {
    if (IS_MOCK_MODE) {
      return mockApi.getArtifactText(repoId, path, startLine, endLine, source);
    }
    const params = new URLSearchParams({
      path,
      source,
      start_line: String(Math.max(1, startLine)),
      end_line: String(Math.max(1, endLine)),
    });
    return requestJson<ArtifactTextResponse>(
      `/api/repository/${encodeURIComponent(repoId)}/artifact?${params.toString()}`,
    );
  },

  async getArtifactBlobUrl(
    repoId: string,
    path: string,
    source: ArtifactRoot = 'source',
  ): Promise<{ url: string; contentType: string }> {
    if (IS_MOCK_MODE) {
      return mockApi.getArtifactBlobUrl(repoId, path, source);
    }
    const params = new URLSearchParams({ path, source });
    const headers = buildAuthHeaders();

    let response: Response;
    try {
      response = await fetch(
        `${API_BASE_URL}/api/repository/${encodeURIComponent(repoId)}/artifact?${params.toString()}`,
        { method: 'GET', headers },
      );
    } catch {
      throw new ApiError(
        0,
        `Unable to reach CodeSense API at ${API_BASE_URL}.`,
        'NETWORK_ERROR',
      );
    }

    if (!response.ok) {
      return handleErrorResponse(response, true);
    }

    const blob = await response.blob();
    return {
      url: URL.createObjectURL(blob),
      contentType: response.headers.get('content-type') || blob.type || 'application/octet-stream',
    };
  },

  async chat(payload: ChatRequest): Promise<ChatResponse> {
    if (IS_MOCK_MODE) {
      return mockApi.chat(payload);
    }
    return requestJson<ChatResponse>('/api/chat', {
      method: 'POST',
      body: payload,
    });
  },

  async analyze(payload: AnalyzeRequest): Promise<AnalyzeResponse> {
    if (IS_MOCK_MODE) {
      return mockApi.analyze(payload);
    }
    return requestJson<AnalyzeResponse>('/api/analyze', {
      method: 'POST',
      body: payload,
    });
  },

  async generateTests(payload: GenerateTestsRequest): Promise<GenerateTestsResponse> {
    if (IS_MOCK_MODE) {
      return mockApi.generateTests(payload);
    }
    return requestJson<GenerateTestsResponse>('/api/generate-tests', {
      method: 'POST',
      body: payload,
    });
  },

  async getConversations(repoId: string): Promise<ConversationHistoryResponse> {
    if (IS_MOCK_MODE) {
      return mockApi.getConversations(repoId);
    }
    return requestJson<ConversationHistoryResponse>(
      `/api/conversations/${encodeURIComponent(repoId)}`,
    );
  },
};
