import { useCallback, useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import {
  ApiError,
  apiClient,
  clearToken,
  getToken,
  setUnauthorizedHandler,
} from './api/client';
import { AnalysisView } from './components/AnalysisView';
import { AppShell, type WorkspaceTab } from './components/AppShell';
import { AuthPage } from './components/AuthPage';
import { ChatView, type EvidenceSelectionPayload } from './components/ChatView';
import { EvidencePanel } from './components/EvidencePanel';
import { IngestPanel } from './components/IngestPanel';
import { RepoStatus } from './components/RepoStatus';
import { TestsView } from './components/TestsView';
import type {
  BudgetUsage,
  Citation,
  RepositoryIngestResponse,
  RepositoryStatusResponse,
  ToolCallTrace,
  UserPublic,
} from './types/api';

interface InspectionState {
  citations: Citation[];
  toolTrace: ToolCallTrace[];
  budgetUsage: BudgetUsage | null;
  selectedCitationId: string | null;
}

const EMPTY_INSPECTION: InspectionState = {
  citations: [],
  toolTrace: [],
  budgetUsage: null,
  selectedCitationId: null,
};

export default function App() {
  const [user, setUser] = useState<UserPublic | null>(null);
  const [authChecking, setAuthChecking] = useState(true);
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);

  const [repositories, setRepositories] = useState<RepositoryStatusResponse[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<WorkspaceTab>('repo');
  const [showEvidencePanel, setShowEvidencePanel] = useState(true);
  const [repoLoadError, setRepoLoadError] = useState<string | null>(null);

  const [inspection, setInspection] = useState<InspectionState>(EMPTY_INSPECTION);

  const selectedRepo =
    repositories.find((r) => r.repo_id === selectedRepoId) ?? repositories[0] ?? null;

  const refreshRepositories = useCallback(async (preferredRepoId?: string) => {
    try {
      setRepoLoadError(null);
      const res = await apiClient.listRepositories();
      setRepositories(res.repositories);
      setSelectedRepoId((current) => {
        if (preferredRepoId && res.repositories.some((r) => r.repo_id === preferredRepoId)) {
          return preferredRepoId;
        }
        if (current && res.repositories.some((r) => r.repo_id === current)) {
          return current;
        }
        return res.repositories[0]?.repo_id ?? null;
      });
      if (res.repositories.length > 0 && !preferredRepoId) {
        const first = res.repositories[0];
        if (first.status === 'READY' || first.status === 'PARTIAL_READY') {
          setActiveTab('chat');
        }
      }
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) return;
      setRepoLoadError(err instanceof Error ? err.message : 'Failed to load repositories.');
    }
  }, []);

  useEffect(() => {
    setUnauthorizedHandler(() => {
      setUser(null);
      setRepositories([]);
      setSelectedRepoId(null);
      setInspection(EMPTY_INSPECTION);
      setSessionNotice('Your session expired or was revoked. Please sign in again.');
    });
    return () => setUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    let active = true;
    async function bootstrap() {
      const token = getToken();
      if (!token) {
        if (active) setAuthChecking(false);
        return;
      }
      try {
        const me = await apiClient.me();
        if (!active) return;
        setUser(me);
        await refreshRepositories();
      } catch {
        clearToken();
        if (active) setUser(null);
      } finally {
        if (active) setAuthChecking(false);
      }
    }
    void bootstrap();
    return () => {
      active = false;
    };
  }, [refreshRepositories]);

  async function handleAuthenticated(authenticatedUser: UserPublic) {
    setSessionNotice(null);
    setUser(authenticatedUser);
    await refreshRepositories();
  }

  async function handleLogout() {
    try {
      await apiClient.logout();
    } catch {
      clearToken();
    } finally {
      setUser(null);
      setRepositories([]);
      setSelectedRepoId(null);
      setInspection(EMPTY_INSPECTION);
      setSessionNotice(null);
    }
  }

  const handleSelectRepo = useCallback((repoId: string) => {
    setSelectedRepoId(repoId);
    setInspection(EMPTY_INSPECTION);
  }, []);

  const handleStatusUpdated = useCallback((updated: RepositoryStatusResponse) => {
    setRepositories((prev) => {
      const exists = prev.some((r) => r.repo_id === updated.repo_id);
      if (!exists) return [updated, ...prev];
      return prev.map((r) => (r.repo_id === updated.repo_id ? updated : r));
    });
  }, []);

  async function handleIngested(response: RepositoryIngestResponse) {
    setActiveTab('repo');
    setInspection(EMPTY_INSPECTION);
    await refreshRepositories(response.repo_id);
    setSelectedRepoId(response.repo_id);
  }

  const handleInspectEvidence = useCallback((payload: EvidenceSelectionPayload) => {
    setShowEvidencePanel(true);
    setInspection({
      citations: payload.citations,
      toolTrace: payload.toolTrace,
      budgetUsage: payload.budgetUsage,
      selectedCitationId:
        payload.selectedCitationId ?? payload.citations[0]?.citation_id ?? null,
    });
  }, []);

  if (authChecking) {
    return (
      <div className="min-h-screen bg-surface text-on-surface flex items-center justify-center">
        <div className="flex items-center gap-2 text-on-surface-muted font-body text-body-md">
          <Loader2 className="w-4 h-4 animate-spin text-primary" />
          <span>Restoring codeSense session...</span>
        </div>
      </div>
    );
  }

  if (!user) {
    return <AuthPage onAuthenticated={handleAuthenticated} sessionNotice={sessionNotice} />;
  }

  let mainContent;
  if (activeTab === 'repo') {
    mainContent = (
      <div className="flex-1 overflow-y-auto px-gutter-xl py-gutter-xl">
        <div className="max-w-4xl mx-auto flex flex-col gap-gutter-lg">
          {repoLoadError && (
            <div className="px-gutter-md py-gutter-sm rounded bg-error-container text-on-error-container border border-error/30 font-body text-body-sm">
              {repoLoadError}
            </div>
          )}
          <IngestPanel onIngested={handleIngested} />
          <RepoStatus repo={selectedRepo} onStatusUpdated={handleStatusUpdated} />
        </div>
      </div>
    );
  } else if (activeTab === 'analysis') {
    mainContent = (
      <AnalysisView
        repo={selectedRepo}
        onInspectEvidence={handleInspectEvidence}
        onGoToRepoTab={() => setActiveTab('repo')}
      />
    );
  } else if (activeTab === 'tests') {
    mainContent = (
      <TestsView
        repo={selectedRepo}
        onInspectEvidence={handleInspectEvidence}
        onGoToRepoTab={() => setActiveTab('repo')}
      />
    );
  } else {
    mainContent = (
      <ChatView
        repo={selectedRepo}
        onInspectEvidence={handleInspectEvidence}
        onGoToRepoTab={() => setActiveTab('repo')}
      />
    );
  }

  return (
    <AppShell
      user={user}
      repositories={repositories}
      selectedRepo={selectedRepo}
      onSelectRepo={handleSelectRepo}
      activeTab={activeTab}
      onTabChange={setActiveTab}
      showEvidencePanel={showEvidencePanel}
      onToggleEvidencePanel={() => setShowEvidencePanel((v) => !v)}
      onLogout={handleLogout}
      mainContent={mainContent}
      evidencePanel={
        <EvidencePanel
          repoId={selectedRepo?.repo_id ?? null}
          citations={inspection.citations}
          toolTrace={inspection.toolTrace}
          budgetUsage={inspection.budgetUsage}
          selectedCitationId={inspection.selectedCitationId}
          onSelectCitationId={(cid) =>
            setInspection((prev) => ({ ...prev, selectedCitationId: cid }))
          }
        />
      }
    />
  );
}
