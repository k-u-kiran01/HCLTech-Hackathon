import { useEffect, useState } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  Code,
  Cpu,
  FileSearch,
  FileText,
  Image as ImageIcon,
  Loader2,
  MapPin,
  XCircle,
} from 'lucide-react';
import { ApiError, apiClient } from '../api/client';
import type {
  ArtifactTextResponse,
  BudgetUsage,
  Citation,
  ToolCallTrace,
} from '../types/api';
import { ModalityBadge } from './StatusBadge';

const IMAGE_EXT_REGEX = /\.(png|jpe?g|webp|svg|gif)$/i;
const CONTEXT_LINES = 15;

interface EvidencePanelProps {
  repoId: string | null;
  citations: Citation[];
  toolTrace: ToolCallTrace[];
  budgetUsage: BudgetUsage | null;
  selectedCitationId: string | null;
  onSelectCitationId: (citationId: string) => void;
}

function isImageCitation(citation: Citation): boolean {
  if (citation.modality === 'image') return true;
  const ref = citation.artifact_ref || citation.file_path;
  return IMAGE_EXT_REGEX.test(ref);
}

function isPdfCitation(citation: Citation): boolean {
  if (citation.modality === 'pdf') return true;
  return /\.pdf$/i.test(citation.file_path);
}

export function EvidencePanel({
  repoId,
  citations,
  toolTrace,
  budgetUsage,
  selectedCitationId,
  onSelectCitationId,
}: EvidencePanelProps) {
  const [panelTab, setPanelTab] = useState<'citations' | 'trace'>('citations');

  const selectedCitation =
    citations.find((c) => c.citation_id === selectedCitationId) ?? citations[0] ?? null;

  const [artifactText, setArtifactText] = useState<ArtifactTextResponse | null>(null);
  const [imageBlobUrl, setImageBlobUrl] = useState<string | null>(null);
  const [loadingArtifact, setLoadingArtifact] = useState(false);
  const [artifactError, setArtifactError] = useState<string | null>(null);

  // Switch back to citations tab when a citation is explicitly clicked
  useEffect(() => {
    if (selectedCitationId) {
      setPanelTab('citations');
    }
  }, [selectedCitationId]);

  // Fetch backing artifact whenever repoId or selectedCitation changes
  useEffect(() => {
    let cancelled = false;
    let createdObjectUrl: string | null = null;

    setArtifactText(null);
    setImageBlobUrl(null);
    setArtifactError(null);

    if (!repoId || !selectedCitation) {
      setLoadingArtifact(false);
      return;
    }

    const citation = selectedCitation;
    const targetPath = citation.artifact_ref || citation.file_path;
    const sourceRoot = citation.artifact_root || 'source';

    async function loadArtifact() {
      setLoadingArtifact(true);
      try {
        // 1. Image citation OR PDF with a rasterized page image in artifact_ref
        const hasRasterImage =
          isImageCitation(citation) ||
          (isPdfCitation(citation) &&
            Boolean(citation.artifact_ref) &&
            IMAGE_EXT_REGEX.test(citation.artifact_ref!));

        if (hasRasterImage) {
          const { url } = await apiClient.getArtifactBlobUrl(repoId!, targetPath, sourceRoot);
          if (cancelled) {
            URL.revokeObjectURL(url);
            return;
          }
          createdObjectUrl = url;
          setImageBlobUrl(url);
          return;
        }

        // 2. Plain PDF without rasterized artifact image: display page number + verbatim snippet
        if (isPdfCitation(citation)) {
          return;
        }

        // 3. Text / code / doc / config / log / finding with line numbers: request ±15 lines context
        const baseStart = citation.start_line ?? 1;
        const baseEnd = citation.end_line ?? baseStart + 40;
        const reqStart = Math.max(1, baseStart - CONTEXT_LINES);
        const reqEnd = Math.min(reqStart + 399, baseEnd + CONTEXT_LINES);

        const data = await apiClient.getArtifactText(
          repoId!,
          targetPath,
          reqStart,
          reqEnd,
          sourceRoot,
        );
        if (!cancelled) {
          setArtifactText(data);
        }
      } catch (err) {
        if (cancelled) return;
        if (err instanceof ApiError && err.status === 401) return;
        setArtifactError(
          err instanceof Error ? err.message : 'Unable to load source artifact preview.',
        );
      } finally {
        if (!cancelled) {
          setLoadingArtifact(false);
        }
      }
    }

    void loadArtifact();

    return () => {
      cancelled = true;
      if (createdObjectUrl) {
        URL.revokeObjectURL(createdObjectUrl);
      }
    };
  }, [repoId, selectedCitation]);

  return (
    <div className="flex-1 flex flex-col min-h-0">
      {/* Header & Tabs matching Stitch left/evidence pane */}
      <div className="px-gutter-lg py-gutter-md bg-surface-container-lowest border-b border-outline-variant flex items-center justify-between gap-gutter-sm">
        <div className="flex items-center gap-2 min-w-0">
          <FileSearch className="w-4 h-4 text-secondary shrink-0" aria-hidden="true" />
          <span className="font-title text-title-md text-on-surface truncate">
            Evidence Inspector
          </span>
        </div>

        <div
          role="tablist"
          aria-label="Evidence inspector views"
          className="inline-flex items-center p-1 rounded bg-surface-container border border-outline-variant gap-1"
        >
          <button
            type="button"
            role="tab"
            aria-selected={panelTab === 'citations'}
            onClick={() => setPanelTab('citations')}
            className={`px-2.5 py-1 rounded-xs font-label text-label-sm transition-colors ${
              panelTab === 'citations'
                ? 'bg-surface-container-lowest text-on-surface border border-outline-variant'
                : 'text-on-surface-muted hover:text-on-surface'
            }`}
          >
            Citations ({citations.length})
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={panelTab === 'trace'}
            onClick={() => setPanelTab('trace')}
            className={`px-2.5 py-1 rounded-xs font-label text-label-sm transition-colors ${
              panelTab === 'trace'
                ? 'bg-surface-container-lowest text-on-surface border border-outline-variant'
                : 'text-on-surface-muted hover:text-on-surface'
            }`}
          >
            Trace ({toolTrace.length})
          </button>
        </div>
      </div>

      {/* Tab 1: Citations + Artifact Viewer */}
      {panelTab === 'citations' ? (
        <div className="flex-1 flex flex-col min-h-0 overflow-y-auto">
          {citations.length === 0 ? (
            <div className="p-gutter-xl flex flex-col items-center justify-center text-center gap-gutter-sm my-auto">
              <span className="inline-flex items-center justify-center w-10 h-10 rounded bg-surface-container text-on-surface-muted">
                <FileSearch className="w-5 h-5" aria-hidden="true" />
              </span>
              <p className="font-title text-title-md text-on-surface">No citations selected</p>
              <p className="font-body text-body-sm text-on-surface-muted max-w-xs">
                Ask a question, run an analysis, or generate tests — then click any{' '}
                <span className="font-mono text-secondary">[E#]</span> citation pill to inspect the
                exact source lines or visual diagram.
              </p>
            </div>
          ) : (
            <>
              {/* Citations List */}
              <div className="p-gutter-md border-b border-outline-variant bg-surface-container-low flex flex-col gap-gutter-xs max-h-64 overflow-y-auto">
                <div className="flex items-center justify-between px-1 mb-1">
                  <span className="font-label text-label-sm uppercase tracking-wider text-on-surface-muted">
                    Verified Evidence ({citations.length})
                  </span>
                  <span className="font-mono text-mono-sm text-on-surface-muted">
                    Click to inspect
                  </span>
                </div>

                {citations.map((cite) => {
                  const isActive = selectedCitation?.citation_id === cite.citation_id;
                  const locationLabel =
                    cite.start_line !== null
                      ? cite.end_line && cite.end_line !== cite.start_line
                        ? `L${cite.start_line}–L${cite.end_line}`
                        : `L${cite.start_line}`
                      : cite.page_number !== null
                        ? `Page ${cite.page_number}`
                        : cite.artifact_root;

                  return (
                    <button
                      key={`${cite.citation_id}-${cite.evidence_id}`}
                      type="button"
                      onClick={() => onSelectCitationId(cite.citation_id)}
                      className={`w-full text-left p-gutter-sm rounded border transition-colors flex flex-col gap-1 ${
                        isActive
                          ? 'bg-surface-container-lowest border-primary'
                          : 'bg-surface-container-lowest/70 border-outline-variant hover:border-outline'
                      }`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <div className="flex items-center gap-1.5 min-w-0">
                          <span
                            className={`inline-flex items-center gap-0.5 px-1.5 py-0.5 rounded-full font-mono text-[11px] font-semibold ${
                              isActive
                                ? 'bg-primary text-on-primary'
                                : 'bg-secondary-tint text-on-secondary-tint'
                            }`}
                          >
                            <MapPin className="w-3 h-3" aria-hidden="true" />
                            {cite.citation_id}
                          </span>
                          <ModalityBadge modality={cite.modality} />
                          {!cite.verified && (
                            <span className="px-1.5 py-0.5 rounded bg-primary-tint text-on-primary-tint font-label text-[10px]">
                              unverified
                            </span>
                          )}
                        </div>
                        <span className="font-mono text-[11px] text-on-surface-muted tabular-nums shrink-0">
                          {locationLabel}
                        </span>
                      </div>

                      <div className="font-mono text-mono-sm text-on-surface truncate">
                        {cite.file_path}
                      </div>

                      {cite.snippet && (
                        <p className="font-body text-body-sm text-on-surface-muted line-clamp-2">
                          {cite.snippet}
                        </p>
                      )}
                    </button>
                  );
                })}
              </div>

              {/* Active Artifact Viewer (GitHub-style line-numbered code OR image OR PDF) */}
              {selectedCitation && (
                <div className="flex-1 flex flex-col bg-surface-container-lowest min-h-[280px]">
                  <div className="px-gutter-md py-gutter-sm bg-surface-container border-b border-outline-variant flex flex-wrap items-center justify-between gap-2">
                    <div className="flex items-center gap-1.5 min-w-0">
                      {isImageCitation(selectedCitation) ? (
                        <ImageIcon className="w-4 h-4 text-secondary shrink-0" aria-hidden="true" />
                      ) : isPdfCitation(selectedCitation) ? (
                        <FileText className="w-4 h-4 text-primary shrink-0" aria-hidden="true" />
                      ) : (
                        <Code className="w-4 h-4 text-secondary shrink-0" aria-hidden="true" />
                      )}
                      <span className="font-mono text-mono-sm font-medium text-on-surface truncate">
                        {selectedCitation.artifact_ref || selectedCitation.file_path}
                      </span>
                    </div>

                    <div className="flex items-center gap-1.5">
                      <span className="px-2 py-0.5 rounded-full bg-secondary-tint text-on-secondary-tint font-mono text-[11px] tabular-nums">
                        {selectedCitation.start_line !== null
                          ? `L${selectedCitation.start_line}${
                              selectedCitation.end_line &&
                              selectedCitation.end_line !== selectedCitation.start_line
                                ? `–L${selectedCitation.end_line}`
                                : ''
                            } cited`
                          : selectedCitation.page_number !== null
                            ? `Page ${selectedCitation.page_number}`
                            : selectedCitation.artifact_root}
                      </span>
                    </div>
                  </div>

                  {selectedCitation.symbol_names.length > 0 && (
                    <div className="px-gutter-md py-1.5 bg-surface-container-low border-b border-outline-variant flex flex-wrap items-center gap-1">
                      <span className="font-label text-label-sm text-on-surface-muted mr-1">
                        Symbols:
                      </span>
                      {selectedCitation.symbol_names.map((sym) => (
                        <span
                          key={sym}
                          className="px-1.5 py-0.5 rounded bg-surface-container border border-outline-variant font-mono text-[11px] text-on-surface"
                        >
                          {sym}
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="flex-1 p-gutter-md overflow-auto">
                    {loadingArtifact ? (
                      <div className="flex items-center justify-center gap-2 py-10 text-on-surface-muted font-body text-body-sm">
                        <Loader2 className="w-4 h-4 animate-spin text-primary" />
                        <span>Loading evidence artifact...</span>
                      </div>
                    ) : imageBlobUrl ? (
                      <div className="flex flex-col gap-gutter-md">
                        <div className="rounded border border-outline-variant bg-surface-container-low p-gutter-sm overflow-auto">
                          <img
                            src={imageBlobUrl}
                            alt={`Evidence ${selectedCitation.citation_id}: ${selectedCitation.file_path}`}
                            className="max-w-full h-auto rounded mx-auto block"
                          />
                        </div>
                        {selectedCitation.snippet && (
                          <div className="rounded bg-surface-container-low border border-outline-variant p-gutter-md">
                            <div className="font-label text-label-sm text-on-surface-muted uppercase mb-1">
                              Extracted Visual / OCR Context
                            </div>
                            <p className="font-body text-body-sm text-on-surface whitespace-pre-wrap">
                              {selectedCitation.snippet}
                            </p>
                          </div>
                        )}
                      </div>
                    ) : isPdfCitation(selectedCitation) ? (
                      <div className="flex flex-col gap-gutter-md">
                        <div className="flex items-center gap-2 px-gutter-md py-gutter-sm rounded bg-primary-tint/50 border border-primary/25 text-on-primary-tint">
                          <FileText className="w-4 h-4 text-primary shrink-0" aria-hidden="true" />
                          <span className="font-label text-label-lg">
                            PDF Document —{' '}
                            {selectedCitation.page_number !== null
                              ? `Page ${selectedCitation.page_number}`
                              : 'Page excerpt'}
                          </span>
                        </div>
                        <div className="rounded bg-surface-container-low border border-outline-variant p-gutter-md">
                          <div className="font-label text-label-sm text-on-surface-muted uppercase mb-1.5">
                            Cited Verbatim Excerpt
                          </div>
                          <p className="font-body text-body-md text-on-surface whitespace-pre-wrap">
                            {selectedCitation.snippet || 'No excerpt text available.'}
                          </p>
                        </div>
                      </div>
                    ) : artifactText ? (
                      <div className="flex flex-col gap-1">
                        <div className="flex items-center justify-between text-on-surface-muted font-mono text-[11px] px-1 pb-1">
                          <span>
                            Showing L{artifactText.start_line}–L{artifactText.end_line} of{' '}
                            {artifactText.total_lines} lines
                          </span>
                          <span>±{CONTEXT_LINES} lines context</span>
                        </div>
                        <div className="font-mono text-mono-sm overflow-x-auto flex flex-col gap-0.5">
                          {artifactText.content.split('\n').map((line, idx) => {
                            const lineNum = artifactText.start_line + idx;
                            const isHighlighted =
                              selectedCitation.start_line !== null &&
                              lineNum >= selectedCitation.start_line &&
                              lineNum <= (selectedCitation.end_line ?? selectedCitation.start_line);

                            return (
                              <div
                                key={lineNum}
                                className={`flex items-baseline gap-gutter-md px-gutter-sm py-0.5 rounded-xs ${
                                  isHighlighted
                                    ? 'bg-secondary-tint/70 border-l-2 border-secondary'
                                    : ''
                                }`}
                              >
                                <span className="w-9 shrink-0 text-right text-on-surface-muted select-none tabular-nums">
                                  {lineNum}
                                </span>
                                <span className="text-on-surface whitespace-pre">{line}</span>
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    ) : (
                      <div className="flex flex-col gap-gutter-sm">
                        {artifactError && (
                          <div className="flex items-start gap-2 px-gutter-md py-gutter-sm rounded bg-primary-tint/50 border border-primary/25 text-on-primary-tint font-body text-body-sm">
                            <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-primary" />
                            <span>
                              {artifactError} — displaying verified citation snippet instead.
                            </span>
                          </div>
                        )}
                        <pre className="p-gutter-md rounded bg-surface-container-low border border-outline-variant font-mono text-mono-sm text-on-surface overflow-x-auto whitespace-pre-wrap">
                          {selectedCitation.snippet || 'No verbatim snippet recorded.'}
                        </pre>
                      </div>
                    )}
                  </div>
                </div>
              )}
            </>
          )}
        </div>
      ) : (
        /* Tab 2: Agent Tool Trace + Budget Usage */
        <div className="flex-1 overflow-y-auto p-gutter-md flex flex-col gap-gutter-md">
          {budgetUsage && (
            <div className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-md flex flex-col gap-gutter-sm">
              <div className="flex items-center gap-1.5 font-title text-title-md text-on-surface">
                <Cpu className="w-4 h-4 text-primary" aria-hidden="true" />
                <span>Budget Usage</span>
              </div>
              <div className="grid grid-cols-3 gap-gutter-sm font-mono text-mono-sm">
                <div className="p-2 rounded bg-surface-container-low border border-outline-variant">
                  <div className="font-label text-[10px] uppercase text-on-surface-muted">
                    Iterations
                  </div>
                  <div className="text-on-surface font-semibold tabular-nums">
                    {budgetUsage.iterations_used}
                  </div>
                </div>
                <div className="p-2 rounded bg-surface-container-low border border-outline-variant">
                  <div className="font-label text-[10px] uppercase text-on-surface-muted">
                    Tool Calls
                  </div>
                  <div className="text-on-surface font-semibold tabular-nums">
                    {budgetUsage.tool_calls_used}
                  </div>
                </div>
                <div className="p-2 rounded bg-surface-container-low border border-outline-variant">
                  <div className="font-label text-[10px] uppercase text-on-surface-muted">
                    Latency
                  </div>
                  <div className="text-on-surface font-semibold tabular-nums">
                    {Math.round(budgetUsage.latency_ms)} ms
                  </div>
                </div>
                <div className="p-2 rounded bg-surface-container-low border border-outline-variant">
                  <div className="font-label text-[10px] uppercase text-on-surface-muted">
                    Input Tok
                  </div>
                  <div className="text-on-surface tabular-nums">
                    {budgetUsage.input_tokens.toLocaleString()}
                  </div>
                </div>
                <div className="p-2 rounded bg-surface-container-low border border-outline-variant">
                  <div className="font-label text-[10px] uppercase text-on-surface-muted">
                    Output Tok
                  </div>
                  <div className="text-on-surface tabular-nums">
                    {budgetUsage.output_tokens.toLocaleString()}
                  </div>
                </div>
                <div className="p-2 rounded bg-surface-container-low border border-outline-variant">
                  <div className="font-label text-[10px] uppercase text-on-surface-muted">
                    Thinking
                  </div>
                  <div className="text-on-surface tabular-nums">
                    {budgetUsage.thinking_tokens.toLocaleString()}
                  </div>
                </div>
              </div>
            </div>
          )}

          {toolTrace.length === 0 ? (
            <div className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-xl text-center font-body text-body-sm text-on-surface-muted">
              No tool execution trace for the current response.
            </div>
          ) : (
            <div className="bg-surface-container-lowest border border-outline-variant rounded-md overflow-hidden">
              <div className="overflow-x-auto">
                <table className="w-full text-left border-collapse">
                  <thead>
                    <tr className="bg-surface-container text-on-surface-muted font-label text-[11px] uppercase border-b border-outline-variant">
                      <th className="px-2.5 py-2">Iter</th>
                      <th className="px-2.5 py-2">Tool</th>
                      <th className="px-2.5 py-2">Arguments</th>
                      <th className="px-2.5 py-2 text-right">Res</th>
                      <th className="px-2.5 py-2 text-right">ms</th>
                      <th className="px-2.5 py-2">Status</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-outline-variant font-mono text-[11px]">
                    {toolTrace.map((entry) => (
                      <tr key={`${entry.step}-${entry.tool_name}`} className="align-top">
                        <td className="px-2.5 py-2 text-on-surface-muted tabular-nums whitespace-nowrap">
                          #{entry.iteration}.{entry.step}
                        </td>
                        <td className="px-2.5 py-2 text-primary font-medium whitespace-nowrap">
                          {entry.tool_name}
                        </td>
                        <td className="px-2.5 py-2 text-on-surface max-w-[200px]">
                          <pre className="whitespace-pre-wrap break-all text-[11px] leading-4">
                            {JSON.stringify(entry.arguments)}
                          </pre>
                          {entry.error && (
                            <div className="mt-1 text-error font-body text-body-sm">
                              {entry.error}
                            </div>
                          )}
                        </td>
                        <td className="px-2.5 py-2 text-right tabular-nums text-on-surface">
                          {entry.results_count}
                        </td>
                        <td className="px-2.5 py-2 text-right tabular-nums text-on-surface-muted whitespace-nowrap">
                          {Math.round(entry.duration_ms)}
                        </td>
                        <td className="px-2.5 py-2 whitespace-nowrap">
                          {entry.success ? (
                            <span className="inline-flex items-center gap-1 text-secondary font-label">
                              <CheckCircle2 className="w-3.5 h-3.5" aria-hidden="true" />
                              ok
                            </span>
                          ) : (
                            <span className="inline-flex items-center gap-1 text-error font-label">
                              <XCircle className="w-3.5 h-3.5" aria-hidden="true" />
                              err
                            </span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
