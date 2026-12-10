import { useState, type FormEvent } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  FileCode2,
  Loader2,
  MapPin,
  SearchCode,
  Sparkles,
} from 'lucide-react';
import { ApiError, apiClient } from '../api/client';
import type {
  AnalysisInvestigationType,
  AnalyzeResponse,
  FindingSeverity,
  RepositoryStatusResponse,
} from '../types/api';
import type { EvidenceSelectionPayload } from './ChatView';
import { MarkdownWithCitations } from './MarkdownWithCitations';
import {
  InvestigationTypeBadge,
  ResponseStatusBadge,
  SeverityBadge,
} from './StatusBadge';

interface AnalysisViewProps {
  repo: RepositoryStatusResponse | null;
  onInspectEvidence: (payload: EvidenceSelectionPayload) => void;
  onGoToRepoTab: () => void;
}

const ANALYSIS_OPTIONS: {
  value: AnalysisInvestigationType;
  label: string;
  description: string;
  targetPlaceholder: string;
}[] = [
  {
    value: 'multimodal_analysis',
    label: 'Architecture / Diagram-to-Code Consistency',
    description: 'Verify architecture diagrams, screenshots, and PDFs against actual code.',
    targetPlaceholder: 'e.g. docs/architecture-pipeline.svg or core pipeline consistency',
  },
  {
    value: 'impact_analysis',
    label: 'Impact Analysis',
    description: 'Trace callers, dependents, and downstream blast radius of changing a file or symbol.',
    targetPlaceholder: 'e.g. src/parser/yaml-ast.ts::resolveTokenRefs',
  },
  {
    value: 'root_cause_analysis',
    label: 'Root Cause Analysis',
    description: 'Diagnose failures by grounding error messages and pasted logs in source code.',
    targetPlaceholder: 'e.g. ContrastError / CyclicTokenError in emission pipeline',
  },
  {
    value: 'security_analysis',
    label: 'Security Analysis',
    description: 'Run static scans and evidence-grounded security review on sensitive modules.',
    targetPlaceholder: 'e.g. auth, file upload, or target directory prefix',
  },
  {
    value: 'code_understanding',
    label: 'Feature / API Flow Understanding',
    description: 'Explain end-to-end execution flow across modules, routes, and schemas.',
    targetPlaceholder: 'e.g. token compilation pipeline from CLI entry to config output',
  },
];

const SEVERITY_CARD_ACCENT: Record<FindingSeverity, string> = {
  critical: 'border-l-4 border-l-error bg-error-container/20',
  high: 'border-l-4 border-l-error bg-error-container/10',
  medium: 'border-l-4 border-l-primary bg-primary-tint/25',
  low: 'border-l-4 border-l-tertiary bg-tertiary-container/20',
  info: 'border-l-4 border-l-outline bg-surface-container-low/60',
};

export function AnalysisView({ repo, onInspectEvidence, onGoToRepoTab }: AnalysisViewProps) {
  const [analysisType, setAnalysisType] =
    useState<AnalysisInvestigationType>('multimodal_analysis');
  const [target, setTarget] = useState('');
  const [additionalContext, setAdditionalContext] = useState('');

  const [running, setRunning] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<AnalyzeResponse | null>(null);

  const activeOption =
    ANALYSIS_OPTIONS.find((opt) => opt.value === analysisType) ?? ANALYSIS_OPTIONS[0];
  const isRepoQueryable =
    repo?.status === 'READY' || repo?.status === 'PARTIAL_READY';

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!repo) return;
    setError(null);

    if (!target.trim()) {
      setError('Please enter a target file, symbol, diagram path, or error summary.');
      return;
    }

    setRunning(true);
    try {
      const response = await apiClient.analyze({
        repo_id: repo.repo_id,
        analysis_type: analysisType,
        target: target.trim(),
        additional_context: additionalContext.trim() || null,
      });
      setResult(response);
      onInspectEvidence({
        citations: response.citations,
        toolTrace: response.tool_trace,
        budgetUsage: response.budget_usage,
        selectedCitationId: response.citations[0]?.citation_id ?? null,
      });
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.detail);
      } else {
        setError('Analysis request failed.');
      }
    } finally {
      setRunning(false);
    }
  }

  if (!repo) {
    return (
      <div className="p-gutter-xl max-w-3xl mx-auto w-full">
        <div className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-xl text-center flex flex-col items-center gap-gutter-md">
          <h2 className="font-headline text-headline-md text-on-surface">
            Select or ingest a repository first
          </h2>
          <button
            type="button"
            onClick={onGoToRepoTab}
            className="px-gutter-lg py-2 rounded bg-primary text-on-primary font-label text-label-lg hover:bg-primary-container transition-colors"
          >
            Go to Repo Status &amp; Ingest
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="flex-1 overflow-y-auto px-gutter-xl py-gutter-xl">
      <div className="max-w-3xl mx-auto flex flex-col gap-gutter-lg">
        {/* Form Card */}
        <section className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-lg flex flex-col gap-gutter-md">
          <div className="flex items-center gap-2">
            <SearchCode className="w-5 h-5 text-primary shrink-0" aria-hidden="true" />
            <div>
              <h2 className="font-headline text-headline-md text-on-surface">
                Structured Repository Analysis
              </h2>
              <p className="font-body text-body-sm text-on-surface-muted">
                {activeOption.description}
              </p>
            </div>
          </div>

          {!isRepoQueryable && (
            <div className="flex items-center justify-between gap-2 px-gutter-md py-gutter-sm rounded bg-primary-tint/60 border border-primary/25 text-on-primary-tint font-body text-body-sm">
              <span>
                Repository is currently <code className="font-mono">{repo.status}</code>. Wait for{' '}
                <code>READY</code> or <code>PARTIAL_READY</code> before running analysis.
              </span>
              <button
                type="button"
                onClick={onGoToRepoTab}
                className="font-label text-label-sm text-primary underline shrink-0"
              >
                View Status
              </button>
            </div>
          )}

          {error && (
            <div
              role="alert"
              className="flex items-start gap-2 px-gutter-md py-gutter-sm rounded bg-error-container text-on-error-container border border-error/30 font-body text-body-sm"
            >
              <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-error" aria-hidden="true" />
              <span>{error}</span>
            </div>
          )}

          <form onSubmit={handleSubmit} className="flex flex-col gap-gutter-md">
            <div className="flex flex-col gap-1">
              <label
                htmlFor="analysis-type-select"
                className="font-label text-label-sm text-on-surface"
              >
                Analysis Type
              </label>
              <select
                id="analysis-type-select"
                value={analysisType}
                onChange={(e) => setAnalysisType(e.target.value as AnalysisInvestigationType)}
                className="px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus:border-primary focus:bg-surface-container-lowest font-body text-body-md text-on-surface focus:outline-none"
              >
                {ANALYSIS_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>
                    {opt.label} ({opt.value})
                  </option>
                ))}
              </select>
            </div>

            <div className="flex flex-col gap-1">
              <label htmlFor="analysis-target" className="font-label text-label-sm text-on-surface">
                Target <span className="text-error">*</span>
              </label>
              <input
                id="analysis-target"
                type="text"
                value={target}
                onChange={(e) => setTarget(e.target.value)}
                placeholder={activeOption.targetPlaceholder}
                className="px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus:border-primary focus:bg-surface-container-lowest font-mono text-mono-sm text-on-surface placeholder:text-on-surface-muted focus:outline-none"
              />
            </div>

            <div className="flex flex-col gap-1">
              <label
                htmlFor="analysis-context"
                className="font-label text-label-sm text-on-surface"
              >
                {analysisType === 'root_cause_analysis'
                  ? 'Pasted Logs / Stack Trace'
                  : 'Additional Context'}{' '}
                <span className="text-on-surface-muted font-normal">(optional)</span>
              </label>
              <textarea
                id="analysis-context"
                rows={analysisType === 'root_cause_analysis' ? 6 : 3}
                value={additionalContext}
                onChange={(e) => setAdditionalContext(e.target.value)}
                placeholder={
                  analysisType === 'root_cause_analysis'
                    ? 'Paste stack trace, CI failure log, or error excerpt here...'
                    : 'Optional constraints, diagram paths, or specific questions...'
                }
                className="px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus:border-primary focus:bg-surface-container-lowest font-mono text-mono-sm text-on-surface placeholder:text-on-surface-muted focus:outline-none resize-y"
              />
            </div>

            <div className="flex justify-end">
              <button
                type="submit"
                disabled={!isRepoQueryable || running}
                className="inline-flex items-center gap-2 px-gutter-lg py-2 rounded bg-primary text-on-primary font-label text-label-lg hover:bg-primary-container disabled:opacity-50 transition-colors"
              >
                {running ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />
                    <span>Running Analysis...</span>
                  </>
                ) : (
                  <span>Run Analysis</span>
                )}
              </button>
            </div>
          </form>
        </section>

        {/* Analysis Result */}
        {result && (
          <section className="flex flex-col gap-gutter-md">
            {/* Summary Card */}
            <article className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-xl flex flex-col gap-gutter-md">
              <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="inline-flex items-center justify-center w-7 h-7 rounded bg-secondary text-on-secondary">
                    <Sparkles className="w-4 h-4" aria-hidden="true" />
                  </span>
                  <h3 className="font-title text-title-md text-on-surface">Analysis Summary</h3>
                  <ResponseStatusBadge status={result.status} />
                  <InvestigationTypeBadge type={result.analysis_type} />
                </div>

                <button
                  type="button"
                  onClick={() =>
                    onInspectEvidence({
                      citations: result.citations,
                      toolTrace: result.tool_trace,
                      budgetUsage: result.budget_usage,
                      selectedCitationId: result.citations[0]?.citation_id ?? null,
                    })
                  }
                  className="font-label text-label-sm text-primary hover:underline"
                >
                  Inspect {result.citations.length} Citations &amp; Trace
                </button>
              </div>

              <MarkdownWithCitations
                content={result.summary}
                onSelectCitationId={(citeId) =>
                  onInspectEvidence({
                    citations: result.citations,
                    toolTrace: result.tool_trace,
                    budgetUsage: result.budget_usage,
                    selectedCitationId: citeId,
                  })
                }
              />

              {result.limitations.length > 0 && (
                <div className="rounded bg-primary-tint/50 border border-primary/25 p-gutter-md flex flex-col gap-1">
                  <div className="flex items-center gap-1.5 font-label text-label-sm text-on-primary-tint uppercase">
                    <AlertTriangle className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
                    <span>Limitations</span>
                  </div>
                  <ul className="list-disc pl-5 font-body text-body-sm text-on-primary-tint">
                    {result.limitations.map((lim, idx) => (
                      <li key={idx}>{lim}</li>
                    ))}
                  </ul>
                </div>
              )}
            </article>

            {/* Severity-Coloured Finding Cards */}
            <div className="flex flex-col gap-gutter-md">
              <div className="flex items-center justify-between">
                <h3 className="font-title text-title-md text-on-surface">
                  Findings ({result.findings.length})
                </h3>
                <span className="font-mono text-mono-sm text-on-surface-muted">
                  Click any citation pill to inspect source evidence
                </span>
              </div>

              {result.findings.length === 0 ? (
                <div className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-lg font-body text-body-sm text-on-surface-muted">
                  No discrete findings reported for this target.
                </div>
              ) : (
                result.findings.map((finding, idx) => (
                  <article
                    key={`${finding.title}-${idx}`}
                    className={`bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-lg flex flex-col gap-gutter-sm ${SEVERITY_CARD_ACCENT[finding.severity]}`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <div className="flex flex-wrap items-center gap-2">
                        <SeverityBadge severity={finding.severity} />
                        <h4 className="font-title text-title-md text-on-surface">
                          {finding.title}
                        </h4>
                      </div>
                      <span className="px-2 py-0.5 rounded bg-surface-container font-mono text-[11px] text-on-surface-muted">
                        {finding.category}
                      </span>
                    </div>

                    {finding.file_path && (
                      <div className="inline-flex items-center gap-1.5 font-mono text-mono-sm text-on-surface-muted">
                        <FileCode2 className="w-3.5 h-3.5 text-secondary shrink-0" aria-hidden="true" />
                        <span>
                          {finding.file_path}
                          {finding.start_line !== null
                            ? `:${finding.start_line}${
                                finding.end_line && finding.end_line !== finding.start_line
                                  ? `–${finding.end_line}`
                                  : ''
                              }`
                            : ''}
                        </span>
                      </div>
                    )}

                    <MarkdownWithCitations
                      content={finding.description}
                      onSelectCitationId={(citeId) =>
                        onInspectEvidence({
                          citations: result.citations,
                          toolTrace: result.tool_trace,
                          budgetUsage: result.budget_usage,
                          selectedCitationId: citeId,
                        })
                      }
                    />

                    {finding.recommendation && (
                      <div className="rounded bg-surface-container-low border border-outline-variant px-gutter-md py-gutter-sm">
                        <span className="font-label text-label-sm uppercase text-secondary block mb-0.5">
                          Recommendation
                        </span>
                        <p className="font-body text-body-sm text-on-surface">
                          {finding.recommendation}
                        </p>
                      </div>
                    )}

                    {finding.citation_ids.length > 0 && (
                      <div className="flex flex-wrap items-center gap-1.5 pt-1">
                        {finding.citation_ids.map((cid) => (
                          <button
                            key={cid}
                            type="button"
                            onClick={() =>
                              onInspectEvidence({
                                citations: result.citations,
                                toolTrace: result.tool_trace,
                                budgetUsage: result.budget_usage,
                                selectedCitationId: cid,
                              })
                            }
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-secondary-tint text-on-secondary-tint border border-secondary/25 font-mono text-[11px] hover:bg-secondary-container transition-colors"
                          >
                            <MapPin className="w-3 h-3" aria-hidden="true" />
                            <span>{cid}</span>
                          </button>
                        ))}
                      </div>
                    )}
                  </article>
                ))
              )}
            </div>
          </section>
        )}
      </div>
    </div>
  );
}
