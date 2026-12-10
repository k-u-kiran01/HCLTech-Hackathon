import type { ReactNode } from 'react';
import {
  Activity,
  Code2,
  FlaskConical,
  FolderGit2,
  LogOut,
  MessageSquareText,
  PanelRightClose,
  PanelRightOpen,
  Plus,
  SearchCode,
} from 'lucide-react';
import { IS_MOCK_MODE } from '../api/client';
import type { RepositoryStatusResponse, UserPublic } from '../types/api';
import { IngestionStatusBadge } from './StatusBadge';

export type WorkspaceTab = 'chat' | 'analysis' | 'tests' | 'repo';

interface AppShellProps {
  user: UserPublic;
  repositories: RepositoryStatusResponse[];
  selectedRepo: RepositoryStatusResponse | null;
  onSelectRepo: (repoId: string) => void;
  activeTab: WorkspaceTab;
  onTabChange: (tab: WorkspaceTab) => void;
  showEvidencePanel: boolean;
  onToggleEvidencePanel: () => void;
  onLogout: () => void;
  mainContent: ReactNode;
  evidencePanel: ReactNode;
}

const NAV_TABS: { id: WorkspaceTab; label: string; icon: typeof MessageSquareText }[] = [
  { id: 'chat', label: 'Chat', icon: MessageSquareText },
  { id: 'analysis', label: 'Analysis', icon: SearchCode },
  { id: 'tests', label: 'Tests', icon: FlaskConical },
  { id: 'repo', label: 'Repo Status', icon: Activity },
];

export function AppShell({
  user,
  repositories,
  selectedRepo,
  onSelectRepo,
  activeTab,
  onTabChange,
  showEvidencePanel,
  onToggleEvidencePanel,
  onLogout,
  mainContent,
  evidencePanel,
}: AppShellProps) {
  return (
    <div className="min-h-screen flex flex-col bg-surface text-on-surface">
      {/* Top Repository & Navigation Bar (modeled after Stitch code.html) */}
      <header className="sticky top-0 z-20 bg-surface-container-lowest border-b border-outline-variant px-page-margin py-gutter-sm">
        <div className="flex flex-wrap items-center justify-between gap-gutter-md">
          {/* Brand + Repo Selector */}
          <div className="flex flex-wrap items-center gap-gutter-md min-w-0">
            <div className="flex items-center gap-gutter-sm">
              <span className="inline-flex items-center justify-center w-8 h-8 rounded bg-primary text-on-primary shrink-0">
                <Code2 className="w-[18px] h-[18px]" aria-hidden="true" />
              </span>
              <span className="font-headline text-headline-md text-on-surface tracking-tight">
                codeSense
              </span>
              {IS_MOCK_MODE && (
                <span className="px-2 py-0.5 rounded-full bg-primary-tint text-on-primary-tint border border-primary/20 font-label text-label-sm">
                  Mock
                </span>
              )}
            </div>

            <span className="hidden md:inline-block h-5 w-px bg-outline-variant" />

            {/* Repository Selector */}
            <div className="flex items-center gap-gutter-sm">
              <div className="flex items-center gap-2 px-2.5 py-1.5 rounded bg-surface-container-low border border-outline-variant focus-within:border-primary">
                <FolderGit2 className="w-4 h-4 text-on-surface-muted shrink-0" aria-hidden="true" />
                <select
                  aria-label="Select repository"
                  value={selectedRepo?.repo_id ?? ''}
                  onChange={(e) => onSelectRepo(e.target.value)}
                  className="bg-transparent border-0 p-0 pr-2 font-mono text-mono-sm text-on-surface focus:outline-none max-w-[220px] truncate"
                >
                  {repositories.length === 0 ? (
                    <option value="">No repositories yet</option>
                  ) : (
                    repositories.map((repo) => (
                      <option key={repo.repo_id} value={repo.repo_id}>
                        {repo.name}
                      </option>
                    ))
                  )}
                </select>
              </div>

              {selectedRepo && <IngestionStatusBadge status={selectedRepo.status} />}

              <button
                type="button"
                onClick={() => onTabChange('repo')}
                className="inline-flex items-center gap-1 px-2.5 py-1.5 rounded bg-surface-container-lowest text-on-surface border border-outline-variant font-label text-label-sm hover:bg-surface-container-low transition-colors"
                title="Ingest a new repository"
              >
                <Plus className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
                <span className="hidden sm:inline">Ingest</span>
              </button>
            </div>
          </div>

          {/* Center Workspace Navigation Tabs */}
          <nav aria-label="Workspace sections">
            <div
              role="tablist"
              className="inline-flex items-center p-1 rounded bg-surface-container border border-outline-variant gap-1"
            >
              {NAV_TABS.map(({ id, label, icon: Icon }) => {
                const active = activeTab === id;
                return (
                  <button
                    key={id}
                    type="button"
                    role="tab"
                    aria-selected={active}
                    onClick={() => onTabChange(id)}
                    className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-xs font-label text-label-lg transition-colors whitespace-nowrap ${
                      active
                        ? 'bg-surface-container-lowest text-primary border border-outline-variant'
                        : 'text-on-surface-muted hover:text-on-surface'
                    }`}
                  >
                    <Icon className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>{label}</span>
                  </button>
                );
              })}
            </div>
          </nav>

          {/* Right User + Evidence Toggle + Logout */}
          <div className="flex items-center gap-gutter-sm">
            {selectedRepo && (
              <span className="hidden xl:inline-flex items-center px-2.5 py-0.5 rounded-full bg-surface-container text-on-surface border border-outline-variant font-mono text-mono-sm tabular-nums">
                {selectedRepo.total_files} files
              </span>
            )}

            <button
              type="button"
              onClick={onToggleEvidencePanel}
              aria-label={showEvidencePanel ? 'Hide evidence panel' : 'Show evidence panel'}
              title={showEvidencePanel ? 'Hide Evidence Inspector' : 'Show Evidence Inspector'}
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded bg-surface-container-lowest text-on-surface border border-outline-variant font-label text-label-sm hover:bg-surface-container-low transition-colors"
            >
              {showEvidencePanel ? (
                <PanelRightClose className="w-4 h-4 text-secondary" aria-hidden="true" />
              ) : (
                <PanelRightOpen className="w-4 h-4 text-secondary" aria-hidden="true" />
              )}
              <span className="hidden md:inline">Evidence</span>
            </button>

            <span className="hidden sm:inline-block h-5 w-px bg-outline-variant" />

            <span
              className="hidden sm:inline-flex items-center px-2.5 py-1 rounded bg-surface-container-low border border-outline-variant font-mono text-mono-sm text-on-surface-muted"
              title={user.email}
            >
              @{user.username}
            </span>

            <button
              type="button"
              onClick={onLogout}
              aria-label="Log out"
              title="Log out"
              className="inline-flex items-center gap-1.5 px-2.5 py-1.5 rounded bg-surface-container-lowest text-on-surface border border-outline-variant font-label text-label-sm hover:bg-error-container hover:text-on-error-container hover:border-error/30 transition-colors"
            >
              <LogOut className="w-3.5 h-3.5" aria-hidden="true" />
              <span className="hidden sm:inline">Logout</span>
            </button>
          </div>
        </div>
      </header>

      {/* Main Split-Pane Workspace */}
      <main className="flex-1 grid grid-cols-1 lg:grid-cols-12 min-h-0">
        <section
          className={`flex flex-col min-w-0 bg-surface ${
            showEvidencePanel ? 'lg:col-span-7 xl:col-span-8' : 'lg:col-span-12'
          }`}
        >
          {mainContent}
        </section>

        {showEvidencePanel && (
          <aside className="lg:col-span-5 xl:col-span-4 bg-surface-container-low border-t lg:border-t-0 lg:border-l border-outline-variant flex flex-col min-w-0">
            {evidencePanel}
          </aside>
        )}
      </main>
    </div>
  );
}
