import { useState, type FormEvent } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  Check,
  Copy,
  FlaskConical,
  Loader2,
  MapPin,
} from 'lucide-react';
import { ApiError, apiClient } from '../api/client';
import type { GenerateTestsResponse, RepositoryStatusResponse } from '../types/api';
import type { EvidenceSelectionPayload } from './ChatView';
import { MarkdownWithCitations } from './MarkdownWithCitations';
import { ResponseStatusBadge } from './StatusBadge';

interface TestsViewProps {
  repo: RepositoryStatusResponse | null;
  onInspectEvidence: (payload: EvidenceSelectionPayload) => void;
  onGoToRepoTab: () => void;
}

const FRAMEWORKS = [
  { value: '', label: 'Auto-detect from repository' },
  { value: 'pytest', label: 'pytest (Python)' },
  { value: 'unittest', label: 'unittest (Python)' },
  { value: 'vitest', label: 'Vitest (TypeScript / JS)' },
  { value: 'jest', label: 'Jest (TypeScript / JS)' },
  { value: 'mocha', label: 'Mocha (JS)' },
  { value: 'go test', label: 'go test (Go)' },
];

export function TestsView({ repo, onInspectEvidence, onGoToRepoTab }: TestsViewProps) {
  const [targetPath, setTargetPath] = useState('');
  const [symbolName, setSymbolName] = useState('');
  const [framework, setFramework] = useState('');
  const [focusNotes, setFocusNotes] = useState('');

  const [generating, setGenerating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<GenerateTestsResponse | null>(null);
  const [copied, setCopied] = useState(false);

  const isRepoQueryable =
    repo?.status === 'READY' || repo?.status === 'PARTIAL_READY';

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    if (!repo) return;
    setError(null);

    if (!targetPath.trim()) {
      setError('Please enter a repository-relative target file path (e.g. src/parser/yaml-ast.ts).');
      return;
    }

    setGenerating(true);
    try {
      const response = await apiClient.generateTests({
        repo_id: repo.repo_id,
        target_path: targetPath.trim(),
        symbol_name: symbolName.trim() || null,
        testing_framework: framework || null,
        focus_notes: focusNotes.trim() || null,
      });
      setResult(response);
      setCopied(false);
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
        setError('Test generation failed.');
      }
    } finally {
      setGenerating(false);
    }
  }

  async function handleCopyCode() {
    if (!result?.full_test_code) return;
    try {
      await navigator.clipboard.writeText(result.full_test_code);
      setCopied(true);
      window.setTimeout(() => setCopied(false), 2000);
    } catch {
      setError('Clipboard copy failed. Select the code block and copy manually.');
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
            <FlaskConical className="w-5 h-5 text-secondary shrink-0" aria-hidden="true" />
            <div>
              <h2 className="font-headline text-headline-md text-on-surface">
                Unit Test Suggestion Generator
              </h2>
              <p className="font-body text-body-sm text-on-surface-muted">
                Generate grounded unit test drafts for any indexed file or symbol. Drafts are never
                executed automatically.
              </p>
            </div>
          </div>

          {!isRepoQueryable && (
            <div className="flex items-center justify-between gap-2 px-gutter-md py-gutter-sm rounded bg-primary-tint/60 border border-primary/25 text-on-primary-tint font-body text-body-sm">
              <span>
                Repository is currently <code className="font-mono">{repo.status}</code>. Wait for{' '}
                <code>READY</code> or <code>PARTIAL_READY</code> first.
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
            <div className="grid grid-cols-1 md:grid-cols-12 gap-gutter-md">
              <div className="md:col-span-7 flex flex-col gap-1">
                <label htmlFor="tests-target-path" className="font-label text-label-sm text-on-surface">
                  Target File Path <span className="text-error">*</span>
                </label>
                <input
                  id="tests-target-path"
                  type="text"
                  value={targetPath}
                  onChange={(e) => setTargetPath(e.target.value)}
                  placeholder="e.g. src/parser/yaml-ast.ts"
                  className="px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus:border-primary focus:bg-surface-container-lowest font-mono text-mono-sm text-on-surface placeholder:text-on-surface-muted focus:outline-none"
                />
              </div>

              <div className="md:col-span-5 flex flex-col gap-1">
                <label htmlFor="tests-symbol" className="font-label text-label-sm text-on-surface">
                  Symbol Name <span className="text-on-surface-muted font-normal">(optional)</span>
                </label>
                <input
                  id="tests-symbol"
                  type="text"
                  value={symbolName}
                  onChange={(e) => setSymbolName(e.target.value)}
                  placeholder="e.g. resolveTokenRefs"
                  className="px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus:border-primary focus:bg-surface-container-lowest font-mono text-mono-sm text-on-surface placeholder:text-on-surface-muted focus:outline-none"
                />
              </div>
            </div>

            <div className="grid grid-cols-1 md:grid-cols-12 gap-gutter-md">
              <div className="md:col-span-5 flex flex-col gap-1">
                <label
                  htmlFor="tests-framework"
                  className="font-label text-label-sm text-on-surface"
                >
                  Testing Framework
                </label>
                <select
                  id="tests-framework"
                  value={framework}
                  onChange={(e) => setFramework(e.target.value)}
                  className="px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus:border-primary focus:bg-surface-container-lowest font-body text-body-md text-on-surface focus:outline-none"
                >
                  {FRAMEWORKS.map((fw) => (
                    <option key={fw.value} value={fw.value}>
                      {fw.label}
                    </option>
                  ))}
                </select>
              </div>

              <div className="md:col-span-7 flex flex-col gap-1">
                <label htmlFor="tests-notes" className="font-label text-label-sm text-on-surface">
                  Focus Notes <span className="text-on-surface-muted font-normal">(optional)</span>
                </label>
                <input
                  id="tests-notes"
                  type="text"
                  value={focusNotes}
                  onChange={(e) => setFocusNotes(e.target.value)}
                  placeholder="e.g. cyclic aliases, missing targets, invalid input"
                  className="px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus:border-primary focus:bg-surface-container-lowest font-body text-body-md text-on-surface placeholder:text-on-surface-muted focus:outline-none"
                />
              </div>
            </div>

            <div className="flex justify-end">
              <button
                type="submit"
                disabled={!isRepoQueryable || generating}
                className="inline-flex items-center gap-2 px-gutter-lg py-2 rounded bg-primary text-on-primary font-label text-label-lg hover:bg-primary-container disabled:opacity-50 transition-colors"
              >
                {generating ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />
                    <span>Generating Test Draft...</span>
                  </>
                ) : (
                  <span>Generate Tests</span>
                )}
              </button>
            </div>
          </form>
        </section>

        {/* Generated Tests Result */}
        {result && (
          <section className="flex flex-col gap-gutter-md">
            {/* Mandatory Amber Manual-Review Safety Banner */}
            <div
              role="note"
              className="flex items-start gap-2.5 px-gutter-lg py-gutter-md rounded-md bg-primary-tint border border-primary/35 text-on-primary-tint"
            >
              <AlertTriangle className="w-5 h-5 text-primary shrink-0 mt-0.5" aria-hidden="true" />
              <div className="flex flex-col gap-0.5">
                <span className="font-label text-label-lg">
                  Not executed — manual review only
                </span>
                <p className="font-body text-body-sm">{result.safety_notice}</p>
              </div>
            </div>

            {/* Behavior Explanation Card */}
            <article className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-xl flex flex-col gap-gutter-md">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex flex-wrap items-center gap-2">
                  <h3 className="font-title text-title-md text-on-surface">
                    Target Behavior Explanation
                  </h3>
                  <ResponseStatusBadge status={result.status} />
                  <span className="px-2 py-0.5 rounded-full bg-secondary-tint text-on-secondary-tint border border-secondary/20 font-mono text-[11px]">
                    {result.testing_framework}
                  </span>
                </div>

                {result.citations.length > 0 && (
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
                    className="inline-flex items-center gap-1 font-label text-label-sm text-primary hover:underline"
                  >
                    <MapPin className="w-3.5 h-3.5" aria-hidden="true" />
                    <span>Inspect {result.citations.length} Citations</span>
                  </button>
                )}
              </div>

              <MarkdownWithCitations
                content={result.target_behavior_explanation}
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
                <div className="rounded bg-surface-container-low border border-outline-variant p-gutter-md">
                  <span className="font-label text-label-sm uppercase text-on-surface-muted block mb-1">
                    Limitations
                  </span>
                  <ul className="list-disc pl-5 font-body text-body-sm text-on-surface-muted">
                    {result.limitations.map((lim, i) => (
                      <li key={i}>{lim}</li>
                    ))}
                  </ul>
                </div>
              )}
            </article>

            {/* Test-Case Cards */}
            {result.test_cases.length > 0 && (
              <div className="flex flex-col gap-gutter-sm">
                <h3 className="font-title text-title-md text-on-surface">
                  Suggested Test Cases ({result.test_cases.length})
                </h3>
                <div className="grid grid-cols-1 md:grid-cols-2 gap-gutter-md">
                  {result.test_cases.map((tc, idx) => (
                    <article
                      key={`${tc.name}-${idx}`}
                      className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-md flex flex-col gap-1.5"
                    >
                      <div className="flex items-start justify-between gap-2">
                        <h4 className="font-mono text-mono-sm font-medium text-on-surface break-words">
                          {tc.name}
                        </h4>
                        <span className="px-2 py-0.5 rounded-full bg-surface-container border border-outline-variant font-mono text-[10px] uppercase text-on-surface-muted shrink-0">
                          {tc.test_type}
                        </span>
                      </div>
                      <p className="font-body text-body-sm text-on-surface-muted">
                        {tc.description}
                      </p>
                      {tc.code && (
                        <pre className="mt-1 p-2 rounded bg-surface-container-low border border-outline-variant font-mono text-[11px] text-on-surface overflow-x-auto">
                          <code>{tc.code}</code>
                        </pre>
                      )}
                    </article>
                  ))}
                </div>
              </div>
            )}

            {/* Full Test Code Block with Copy Button */}
            <article className="bg-surface-container-lowest border border-outline-variant rounded-md overflow-hidden">
              <div className="px-gutter-lg py-gutter-sm bg-surface-container border-b border-outline-variant flex flex-wrap items-center justify-between gap-2">
                <span className="font-mono text-mono-sm text-on-surface">
                  {result.suggested_test_file_path}
                </span>
                <button
                  type="button"
                  onClick={() => void handleCopyCode()}
                  className="inline-flex items-center gap-1.5 px-3 py-1 rounded bg-surface-container-lowest border border-outline-variant font-label text-label-sm text-on-surface hover:border-primary transition-colors"
                >
                  {copied ? (
                    <>
                      <Check className="w-3.5 h-3.5 text-secondary" aria-hidden="true" />
                      <span className="text-secondary">Copied</span>
                    </>
                  ) : (
                    <>
                      <Copy className="w-3.5 h-3.5" aria-hidden="true" />
                      <span>Copy Code</span>
                    </>
                  )}
                </button>
              </div>
              <pre className="p-gutter-lg font-mono text-mono-sm text-on-surface overflow-x-auto leading-relaxed bg-surface-container-low/40">
                <code>{result.full_test_code}</code>
              </pre>
            </article>
          </section>
        )}
      </div>
    </div>
  );
}
