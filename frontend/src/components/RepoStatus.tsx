import { useCallback, useEffect, useState } from 'react';
import {
  AlertTriangle,
  CheckCircle2,
  GitBranch,
  GitCommitHorizontal,
  Loader2,
  MinusCircle,
  RefreshCw,
  Scale,
  XCircle,
} from 'lucide-react';
import { ApiError, apiClient } from '../api/client';
import type { IngestionStatus, RepositoryStatusResponse } from '../types/api';
import { IngestionStatusBadge } from './StatusBadge';

const POLL_INTERVAL_MS = 2500;
const MAX_FAILED_FILES_SHOWN = 50;

const TERMINAL_STATUSES = new Set<IngestionStatus>(['READY', 'PARTIAL_READY', 'FAILED']);

interface RepoStatusProps {
  repo: RepositoryStatusResponse | null;
  onStatusUpdated: (updated: RepositoryStatusResponse) => void;
}

export function RepoStatus({ repo, onStatusUpdated }: RepoStatusProps) {
  const [refreshing, setRefreshing] = useState(false);
  const [pollError, setPollError] = useState<string | null>(null);

  const isTerminal = repo ? TERMINAL_STATUSES.has(repo.status) : true;
  const repoId = repo?.repo_id ?? null;

  const fetchLatest = useCallback(
    async (id: string, manual = false) => {
      if (manual) setRefreshing(true);
      try {
        const latest = await apiClient.getStatus(id);
        setPollError(null);
        onStatusUpdated(latest);
      } catch (err) {
        if (err instanceof ApiError && err.status === 401) return;
        setPollError(err instanceof Error ? err.message : 'Failed to fetch repository status.');
      } finally {
        if (manual) setRefreshing(false);
      }
    },
    [onStatusUpdated],
  );

  // Poll GET /api/repository/{id}/status every 2.5s until READY / PARTIAL_READY / FAILED
  useEffect(() => {
    if (!repoId || isTerminal) return;

    const timer = window.setInterval(() => {
      void fetchLatest(repoId, false);
    }, POLL_INTERVAL_MS);

    return () => window.clearInterval(timer);
  }, [repoId, isTerminal, fetchLatest]);

  if (!repo) {
    return (
      <div className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-xl text-center">
        <p className="font-title text-title-md text-on-surface">No repository selected</p>
        <p className="font-body text-body-sm text-on-surface-muted mt-1">
          Ingest a GitHub URL or ZIP archive above to monitor preprocessing, indexing, and health
          readiness.
        </p>
      </div>
    );
  }

  const health = repo.health;
  const categoryEntries = Object.entries(repo.category_counts).sort((a, b) => b[1] - a[1]);
  const failedFiles = health?.failed_files ?? [];
  const visibleFailedFiles = failedFiles.slice(0, MAX_FAILED_FILES_SHOWN);

  const modalityFlags = health
    ? [
        { label: 'Code', ready: health.modalities.code },
        { label: 'Docs', ready: health.modalities.docs },
        { label: 'PDFs', ready: health.modalities.pdfs },
        { label: 'Images', ready: health.modalities.images },
        { label: 'Logs & Tests', ready: health.modalities.logs_and_tests },
        { label: 'API & SQL', ready: health.modalities.api_and_sql },
      ]
    : [];

  const indexFlags = health
    ? [
        { label: 'Vector Index', ready: health.indexes.vector_index },
        { label: 'BM25 Index', ready: health.indexes.bm25_index },
        { label: 'Code Graph', ready: health.indexes.code_graph },
        { label: 'Cross-Modal Links', ready: health.indexes.cross_modal_links },
        { label: 'Evidence Store', ready: health.indexes.evidence_store },
      ]
    : [];

  return (
    <section className="flex flex-col gap-gutter-lg">
      {/* Repository Metadata Header Card */}
      <article className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-lg flex flex-col gap-gutter-md">
        <div className="flex flex-wrap items-start justify-between gap-gutter-md">
          <div className="flex flex-col gap-1 min-w-0">
            <div className="flex flex-wrap items-center gap-gutter-sm">
              <h2 className="font-headline text-headline-md text-on-surface truncate">
                {repo.name}
              </h2>
              <IngestionStatusBadge status={repo.status} />
              {!isTerminal && (
                <span className="inline-flex items-center gap-1 font-mono text-mono-sm text-on-surface-muted">
                  <Loader2 className="w-3.5 h-3.5 animate-spin text-primary" aria-hidden="true" />
                  Polling every 2.5s
                </span>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-gutter-md font-mono text-mono-sm text-on-surface-muted">
              <span>id: {repo.repo_id}</span>
              <span>type: {repo.input_type}</span>
              {repo.branch && (
                <span className="inline-flex items-center gap-1">
                  <GitBranch className="w-3.5 h-3.5" aria-hidden="true" />
                  {repo.branch}
                </span>
              )}
              {repo.commit_sha && (
                <span
                  className="inline-flex items-center gap-1"
                  title={`Commit SHA: ${repo.commit_sha}`}
                >
                  <GitCommitHorizontal className="w-3.5 h-3.5" aria-hidden="true" />
                  {repo.commit_sha.slice(0, 10)}
                </span>
              )}
              {repo.license_name && (
                <span className="inline-flex items-center gap-1">
                  <Scale className="w-3.5 h-3.5" aria-hidden="true" />
                  {repo.license_name}
                </span>
              )}
            </div>
            {repo.source_url && (
              <p className="font-mono text-mono-sm text-tertiary truncate">{repo.source_url}</p>
            )}
          </div>

          <button
            type="button"
            onClick={() => void fetchLatest(repo.repo_id, true)}
            disabled={refreshing}
            className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded bg-surface-container-low border border-outline-variant font-label text-label-sm text-on-surface hover:bg-surface-container transition-colors"
          >
            <RefreshCw
              className={`w-3.5 h-3.5 ${refreshing ? 'animate-spin' : ''}`}
              aria-hidden="true"
            />
            <span>Refresh</span>
          </button>
        </div>

        {(pollError || repo.error_message || health?.error_message) && (
          <div
            role="alert"
            className="flex items-start gap-2 px-gutter-md py-gutter-sm rounded bg-error-container text-on-error-container border border-error/30 font-body text-body-sm"
          >
            <XCircle className="w-4 h-4 shrink-0 mt-0.5 text-error" aria-hidden="true" />
            <span>{pollError || repo.error_message || health?.error_message}</span>
          </div>
        )}

        {/* KPI Cards matching Stitch Quality Stats */}
        <div className="grid grid-cols-2 sm:grid-cols-4 gap-gutter-md">
          <div className="bg-surface-container-low border border-outline-variant rounded-md p-gutter-md flex flex-col gap-0.5">
            <span className="font-label text-label-sm text-on-surface-muted">Parser Coverage</span>
            <span className="font-headline text-headline-lg text-secondary tabular-nums">
              {health ? `${(health.parser_coverage_ratio * 100).toFixed(1)}%` : '—'}
            </span>
            <span className="font-body text-body-sm text-on-surface-muted">
              {repo.total_files} discovered files
            </span>
          </div>
          <div className="bg-surface-container-low border border-outline-variant rounded-md p-gutter-md flex flex-col gap-0.5">
            <span className="font-label text-label-sm text-on-surface-muted">
              Evidence Objects
            </span>
            <span className="font-headline text-headline-lg text-on-surface tabular-nums">
              {health ? health.total_evidence_objects : '—'}
            </span>
            <span className="font-body text-body-sm text-on-surface-muted">Indexed chunks</span>
          </div>
          <div className="bg-surface-container-low border border-outline-variant rounded-md p-gutter-md flex flex-col gap-0.5">
            <span className="font-label text-label-sm text-on-surface-muted">Symbols</span>
            <span className="font-headline text-headline-lg text-on-surface tabular-nums">
              {health ? health.total_symbols : '—'}
            </span>
            <span className="font-body text-body-sm text-on-surface-muted">
              {health ? `${health.total_graph_edges} graph edges` : 'Pending graph'}
            </span>
          </div>
          <div className="bg-surface-container-low border border-outline-variant rounded-md p-gutter-md flex flex-col gap-0.5">
            <span className="font-label text-label-sm text-on-surface-muted">
              Cross-Modal Links
            </span>
            <span className="font-headline text-headline-lg text-primary tabular-nums">
              {health ? health.total_cross_modal_links : '—'}
            </span>
            <span className="font-body text-body-sm text-on-surface-muted">
              Visual/doc to code
            </span>
          </div>
        </div>
      </article>

      {/* Modality & Index Readiness Flags */}
      {health && (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-gutter-md">
          <article className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-lg flex flex-col gap-gutter-sm">
            <h3 className="font-title text-title-md text-on-surface">Modality Availability</h3>
            <div className="flex flex-wrap gap-gutter-sm">
              {modalityFlags.map((flag) => (
                <span
                  key={flag.label}
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border font-label text-label-sm ${
                    flag.ready
                      ? 'bg-secondary-tint text-on-secondary-tint border-secondary/25'
                      : 'bg-surface-container text-on-surface-muted border-outline-variant'
                  }`}
                >
                  {flag.ready ? (
                    <CheckCircle2 className="w-3.5 h-3.5 text-secondary" aria-hidden="true" />
                  ) : (
                    <MinusCircle className="w-3.5 h-3.5 text-outline" aria-hidden="true" />
                  )}
                  <span>{flag.label}</span>
                </span>
              ))}
            </div>
          </article>

          <article className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-lg flex flex-col gap-gutter-sm">
            <h3 className="font-title text-title-md text-on-surface">Index Readiness</h3>
            <div className="flex flex-wrap gap-gutter-sm">
              {indexFlags.map((flag) => (
                <span
                  key={flag.label}
                  className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full border font-label text-label-sm ${
                    flag.ready
                      ? 'bg-secondary-tint text-on-secondary-tint border-secondary/25'
                      : 'bg-surface-container text-on-surface-muted border-outline-variant'
                  }`}
                >
                  {flag.ready ? (
                    <CheckCircle2 className="w-3.5 h-3.5 text-secondary" aria-hidden="true" />
                  ) : (
                    <MinusCircle className="w-3.5 h-3.5 text-outline" aria-hidden="true" />
                  )}
                  <span>{flag.label}</span>
                </span>
              ))}
            </div>
          </article>
        </div>
      )}

      {/* Category Counts */}
      {categoryEntries.length > 0 && (
        <article className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-lg flex flex-col gap-gutter-sm">
          <h3 className="font-title text-title-md text-on-surface">File Category Breakdown</h3>
          <div className="flex flex-wrap gap-gutter-sm">
            {categoryEntries.map(([category, count]) => (
              <div
                key={category}
                className="inline-flex items-center gap-2 px-3 py-1.5 rounded bg-surface-container-low border border-outline-variant font-mono text-mono-sm"
              >
                <span className="text-on-surface">{category.replace(/_/g, ' ')}</span>
                <span className="px-1.5 py-0.5 rounded bg-surface-container text-primary font-semibold tabular-nums">
                  {count}
                </span>
              </div>
            ))}
          </div>
        </article>
      )}

      {/* Limitations */}
      {health && health.limitations.length > 0 && (
        <article className="bg-primary-tint/50 border border-primary/25 rounded-md p-gutter-lg flex flex-col gap-gutter-sm">
          <div className="flex items-center gap-2 text-on-primary-tint">
            <AlertTriangle className="w-4 h-4 text-primary shrink-0" aria-hidden="true" />
            <h3 className="font-title text-title-md">Ingestion Limitations</h3>
          </div>
          <ul className="list-disc pl-5 flex flex-col gap-1 font-body text-body-sm text-on-primary-tint">
            {health.limitations.map((item, idx) => (
              <li key={idx}>{item}</li>
            ))}
          </ul>
        </article>
      )}

      {/* Failed Files Table (first 50) */}
      {health && failedFiles.length > 0 && (
        <article className="bg-surface-container-lowest border border-outline-variant rounded-md overflow-hidden">
          <div className="px-gutter-lg py-gutter-md bg-surface-container-low border-b border-outline-variant flex items-center justify-between">
            <div>
              <h3 className="font-title text-title-md text-on-surface">
                Failed / Fallback Files ({failedFiles.length})
              </h3>
              {failedFiles.length > MAX_FAILED_FILES_SHOWN && (
                <p className="font-body text-body-sm text-on-surface-muted">
                  Showing first {MAX_FAILED_FILES_SHOWN} of {failedFiles.length} entries.
                </p>
              )}
            </div>
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="bg-surface-container text-on-surface-muted font-label text-label-sm uppercase border-b border-outline-variant">
                  <th className="px-gutter-md py-gutter-sm">File Path</th>
                  <th className="px-gutter-md py-gutter-sm">Category</th>
                  <th className="px-gutter-md py-gutter-sm">Stage</th>
                  <th className="px-gutter-md py-gutter-sm">Fallback</th>
                  <th className="px-gutter-md py-gutter-sm">Reason</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-outline-variant font-body text-body-sm">
                {visibleFailedFiles.map((file, idx) => (
                  <tr key={`${file.relative_path}-${idx}`} className="hover:bg-surface-container-low">
                    <td className="px-gutter-md py-gutter-sm font-mono text-mono-sm text-on-surface break-all">
                      {file.relative_path}
                    </td>
                    <td className="px-gutter-md py-gutter-sm font-mono text-mono-sm text-on-surface-muted whitespace-nowrap">
                      {file.category}
                    </td>
                    <td className="px-gutter-md py-gutter-sm font-mono text-mono-sm text-on-surface-muted whitespace-nowrap">
                      {file.stage}
                    </td>
                    <td className="px-gutter-md py-gutter-sm whitespace-nowrap">
                      <span
                        className={`inline-flex px-2 py-0.5 rounded-full font-label text-label-sm ${
                          file.fallback_applied
                            ? 'bg-secondary-tint text-on-secondary-tint'
                            : 'bg-error-container text-on-error-container'
                        }`}
                      >
                        {file.fallback_applied ? 'Fallback' : 'Skipped'}
                      </span>
                    </td>
                    <td className="px-gutter-md py-gutter-sm text-on-surface-muted">
                      {file.reason}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </article>
      )}
    </section>
  );
}
