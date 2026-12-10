import { useCallback, useEffect, useState } from 'react';
import { FileSearch, Loader2 } from 'lucide-react';
import {
  ApiError,
  apiClient,
  clearToken,
  getToken,
  setUnauthorizedHandler,
} from './api/client';
import { AppShell, type WorkspaceTab } from './components/AppShell';
import { AuthPage } from './components/AuthPage';
import { IngestPanel } from './components/IngestPanel';
import { RepoStatus } from './components/RepoStatus';
import type {
  RepositoryIngestResponse,
  RepositoryStatusResponse,
  UserPublic,
} from './types/api';

export default function App() {
  const [user, setUser] = useState<UserPublic | null>(null);
  const [authChecking, setAuthChecking] = useState(true);
  const [sessionNotice, setSessionNotice] = useState<string | null>(null);

  const [repositories, setRepositories] = useState<RepositoryStatusResponse[]>([]);
  const [selectedRepoId, setSelectedRepoId] = useState<string | null>(null);
  const [activeTab, setActiveTab] = useState<WorkspaceTab>('repo');
  const [showEvidencePanel, setShowEvidencePanel] = useState(true);
  const [repoLoadError, setRepoLoadError] = useState<string | null>(null);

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
      setSessionNotice(null);
    }
  }

  const handleStatusUpdated = useCallback((updated: RepositoryStatusResponse) => {
    setRepositories((prev) => {
      const exists = prev.some((r) => r.repo_id === updated.repo_id);
      if (!exists) return [updated, ...prev];
      return prev.map((r) => (r.repo_id === updated.repo_id ? updated : r));
    });
  }, []);

  async function handleIngested(response: RepositoryIngestResponse) {
    setActiveTab('repo');
    await refreshRepositories(response.repo_id);
    setSelectedRepoId(response.repo_id);
  }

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

  return (
    <AppShell
      user={user}
      repositories={repositories}
      selectedRepo={selectedRepo}
      onSelectRepo={(repoId) => setSelectedRepoId(repoId)}
      activeTab={activeTab}
      onTabChange={setActiveTab}
      showEvidencePanel={showEvidencePanel}
      onToggleEvidencePanel={() => setShowEvidencePanel((v) => !v)}
      onLogout={handleLogout}
      mainContent={
        <div className="p-gutter-xl max-w-4xl w-full mx-auto flex flex-col gap-gutter-lg">
          {repoLoadError && (
            <div className="px-gutter-md py-gutter-sm rounded bg-error-container text-on-error-container border border-error/30 font-body text-body-sm">
              {repoLoadError}
            </div>
          )}

          {activeTab === 'repo' ? (
            <>
              <IngestPanel onIngested={handleIngested} />
              <RepoStatus repo={selectedRepo} onStatusUpdated={handleStatusUpdated} />
            </>
          ) : (
            <div className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-xl">
              <h2 className="font-headline text-headline-md text-on-surface">
                Workspace tab: {activeTab}
              </h2>
              <p className="font-body text-body-md text-on-surface-muted mt-1">
                {selectedRepo
                  ? `Active repository: ${selectedRepo.name} (${selectedRepo.status})`
                  : 'No repositories ingested yet. Switch to Repo Status to ingest one.'}
              </p>
            </div>
          )}
        </div>
      }
      evidencePanel={
        <div className="flex-1 flex flex-col">
          <div className="px-gutter-lg py-gutter-md bg-surface-container-lowest border-b border-outline-variant flex items-center gap-2">
            <FileSearch className="w-4 h-4 text-secondary" />
            <span className="font-title text-title-md text-on-surface">Evidence Inspector</span>
          </div>
          <div className="p-gutter-xl text-on-surface-muted font-body text-body-sm">
            Citations and agent tool traces will appear here.
          </div>
        </div>
      }
    />
  );
}
