import { useRef, useState, type FormEvent } from 'react';
import {
  AlertCircle,
  CheckCircle2,
  FolderArchive,
  GitBranch,
  Link2,
  Loader2,
  Upload,
} from 'lucide-react';
import { ApiError, apiClient } from '../api/client';
import type { RepositoryIngestResponse } from '../types/api';

interface IngestPanelProps {
  onIngested: (response: RepositoryIngestResponse) => void;
}

export function IngestPanel({ onIngested }: IngestPanelProps) {
  const [mode, setMode] = useState<'github' | 'zip'>('github');

  // GitHub mode
  const [githubUrl, setGithubUrl] = useState('');
  const [branch, setBranch] = useState('');

  // ZIP mode
  const [zipFile, setZipFile] = useState<File | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  // Shared optional fields
  const [name, setName] = useState('');
  const [includePaths, setIncludePaths] = useState('');

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successNotice, setSuccessNotice] = useState<string | null>(null);

  async function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setError(null);
    setSuccessNotice(null);

    if (mode === 'github') {
      const trimmed = githubUrl.trim();
      if (!trimmed) {
        setError('Please enter a GitHub repository URL (e.g. https://github.com/owner/repo).');
        return;
      }
      if (!/^https:\/\/github\.com\/[^/\s]+\/[^/\s]+/i.test(trimmed)) {
        setError('GitHub URL must use HTTPS format: https://github.com/<owner>/<repo>');
        return;
      }
    } else if (!zipFile) {
      setError('Please choose a .zip archive to upload.');
      return;
    }

    setSubmitting(true);
    try {
      const response =
        mode === 'github'
          ? await apiClient.ingestGithub(githubUrl, branch, name, includePaths)
          : await apiClient.ingestZip(zipFile!, name, includePaths);

      setSuccessNotice(`${response.name}: ${response.message}`);
      setGithubUrl('');
      setBranch('');
      setName('');
      setIncludePaths('');
      setZipFile(null);
      if (fileInputRef.current) {
        fileInputRef.current.value = '';
      }
      onIngested(response);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.detail);
      } else {
        setError('Repository ingestion failed.');
      }
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-lg flex flex-col gap-gutter-md">
      <div className="flex flex-wrap items-center justify-between gap-gutter-md">
        <div>
          <h2 className="font-headline text-headline-md text-on-surface">Ingest Repository</h2>
          <p className="font-body text-body-sm text-on-surface-muted">
            Acquire a public GitHub repository or upload a snapshot .zip archive for multimodal
            indexing.
          </p>
        </div>

        {/* Mode Tabs */}
        <div
          role="tablist"
          aria-label="Ingestion source"
          className="inline-flex items-center p-1 rounded bg-surface-container border border-outline-variant gap-1"
        >
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'github'}
            onClick={() => {
              setMode('github');
              setError(null);
            }}
            className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-xs font-label text-label-lg transition-colors ${
              mode === 'github'
                ? 'bg-surface-container-lowest text-primary border border-outline-variant'
                : 'text-on-surface-muted hover:text-on-surface'
            }`}
          >
            <Link2 className="w-3.5 h-3.5" aria-hidden="true" />
            <span>GitHub URL</span>
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={mode === 'zip'}
            onClick={() => {
              setMode('zip');
              setError(null);
            }}
            className={`inline-flex items-center gap-1.5 px-3 py-1 rounded-xs font-label text-label-lg transition-colors ${
              mode === 'zip'
                ? 'bg-surface-container-lowest text-primary border border-outline-variant'
                : 'text-on-surface-muted hover:text-on-surface'
            }`}
          >
            <FolderArchive className="w-3.5 h-3.5 text-secondary" aria-hidden="true" />
            <span>Upload .zip</span>
          </button>
        </div>
      </div>

      {error && (
        <div
          role="alert"
          className="flex items-start gap-2 px-gutter-md py-gutter-sm rounded bg-error-container text-on-error-container border border-error/30 font-body text-body-sm"
        >
          <AlertCircle className="w-4 h-4 shrink-0 mt-0.5 text-error" aria-hidden="true" />
          <span>{error}</span>
        </div>
      )}

      {successNotice && (
        <div
          role="status"
          className="flex items-start gap-2 px-gutter-md py-gutter-sm rounded bg-secondary-tint text-on-secondary-tint border border-secondary/25 font-body text-body-sm"
        >
          <CheckCircle2 className="w-4 h-4 shrink-0 mt-0.5 text-secondary" aria-hidden="true" />
          <span>{successNotice}</span>
        </div>
      )}

      <form onSubmit={handleSubmit} className="flex flex-col gap-gutter-md">
        {mode === 'github' ? (
          <div className="grid grid-cols-1 md:grid-cols-12 gap-gutter-md">
            <div className="md:col-span-8 flex flex-col gap-1">
              <label htmlFor="ingest-github-url" className="font-label text-label-sm text-on-surface">
                GitHub Repository URL <span className="text-error">*</span>
              </label>
              <div className="flex items-center gap-2 px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus-within:border-primary focus-within:bg-surface-container-lowest">
                <Link2 className="w-4 h-4 text-on-surface-muted shrink-0" aria-hidden="true" />
                <input
                  id="ingest-github-url"
                  type="url"
                  value={githubUrl}
                  onChange={(e) => setGithubUrl(e.target.value)}
                  placeholder="https://github.com/owner/repository"
                  className="w-full bg-transparent border-0 p-0 font-mono text-mono-sm text-on-surface placeholder:text-on-surface-muted focus:outline-none"
                />
              </div>
            </div>

            <div className="md:col-span-4 flex flex-col gap-1">
              <label htmlFor="ingest-branch" className="font-label text-label-sm text-on-surface">
                Branch <span className="text-on-surface-muted font-normal">(optional)</span>
              </label>
              <div className="flex items-center gap-2 px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus-within:border-primary focus-within:bg-surface-container-lowest">
                <GitBranch className="w-4 h-4 text-on-surface-muted shrink-0" aria-hidden="true" />
                <input
                  id="ingest-branch"
                  type="text"
                  value={branch}
                  onChange={(e) => setBranch(e.target.value)}
                  placeholder="main"
                  className="w-full bg-transparent border-0 p-0 font-mono text-mono-sm text-on-surface placeholder:text-on-surface-muted focus:outline-none"
                />
              </div>
            </div>
          </div>
        ) : (
          <div className="flex flex-col gap-1.5">
            <span className="font-label text-label-sm text-on-surface">
              Repository Archive (.zip) <span className="text-error">*</span>
            </span>
            <label className="cursor-pointer flex flex-wrap items-center justify-between gap-gutter-md px-gutter-lg py-gutter-md rounded bg-surface-container-low border border-dashed border-outline hover:border-primary transition-colors">
              <div className="flex items-center gap-gutter-md min-w-0">
                <span className="inline-flex items-center justify-center w-9 h-9 rounded bg-secondary-tint text-secondary shrink-0">
                  <Upload className="w-4 h-4" aria-hidden="true" />
                </span>
                <div className="min-w-0">
                  <div className="font-label text-label-lg text-on-surface truncate">
                    {zipFile ? zipFile.name : 'Choose a .zip repository snapshot'}
                  </div>
                  <div className="font-body text-body-sm text-on-surface-muted">
                    {zipFile
                      ? `${(zipFile.size / (1024 * 1024)).toFixed(2)} MB selected`
                      : 'Validated for size, file count, symlinks, and path traversal before extraction'}
                  </div>
                </div>
              </div>
              <span className="px-3 py-1.5 rounded bg-surface-container-lowest border border-outline-variant font-label text-label-sm text-on-surface">
                Browse .zip
              </span>
              <input
                ref={fileInputRef}
                type="file"
                accept=".zip,application/zip"
                className="sr-only"
                onChange={(e) => {
                  setZipFile(e.target.files?.[0] ?? null);
                  setError(null);
                }}
              />
            </label>
          </div>
        )}

        {/* Shared optional inputs */}
        <div className="grid grid-cols-1 md:grid-cols-12 gap-gutter-md items-end">
          <div className="md:col-span-4 flex flex-col gap-1">
            <label htmlFor="ingest-name" className="font-label text-label-sm text-on-surface">
              Display Name <span className="text-on-surface-muted font-normal">(optional)</span>
            </label>
            <input
              id="ingest-name"
              type="text"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g. paperless-ngx-eval"
              className="px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus:border-primary focus:bg-surface-container-lowest font-mono text-mono-sm text-on-surface placeholder:text-on-surface-muted focus:outline-none"
            />
          </div>

          <div className="md:col-span-5 flex flex-col gap-1">
            <label
              htmlFor="ingest-include-paths"
              className="font-label text-label-sm text-on-surface"
            >
              Include Paths{' '}
              <span className="text-on-surface-muted font-normal">(comma-separated prefixes)</span>
            </label>
            <input
              id="ingest-include-paths"
              type="text"
              value={includePaths}
              onChange={(e) => setIncludePaths(e.target.value)}
              placeholder="src/, docs/, tests/"
              className="px-gutter-md py-2 rounded bg-surface-container-low border border-outline-variant focus:border-primary focus:bg-surface-container-lowest font-mono text-mono-sm text-on-surface placeholder:text-on-surface-muted focus:outline-none"
            />
          </div>

          <div className="md:col-span-3 flex justify-end">
            <button
              type="submit"
              disabled={submitting}
              className="w-full inline-flex items-center justify-center gap-2 px-gutter-lg py-2 rounded bg-primary text-on-primary font-label text-label-lg hover:bg-primary-container disabled:opacity-60 transition-colors whitespace-nowrap"
            >
              {submitting ? (
                <>
                  <Loader2 className="w-4 h-4 animate-spin" aria-hidden="true" />
                  <span>Queueing...</span>
                </>
              ) : (
                <span>Analyze Repo</span>
              )}
            </button>
          </div>
        </div>
      </form>
    </section>
  );
}
