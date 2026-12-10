import type {
  FindingSeverity,
  IngestionStatus,
  InvestigationType,
  Modality,
  ResponseStatus,
} from '../types/api';

const INGESTION_STYLES: Record<IngestionStatus, { bg: string; dot: string; label: string }> = {
  QUEUED: {
    bg: 'bg-surface-container text-on-surface border-outline-variant',
    dot: 'bg-outline',
    label: 'Waiting',
  },
  ACQUIRING: {
    bg: 'bg-tertiary-container text-on-tertiary-container border-tertiary/20',
    dot: 'bg-tertiary',
    label: 'Downloading',
  },
  PREPROCESSING: {
    bg: 'bg-tertiary-container text-on-tertiary-container border-tertiary/20',
    dot: 'bg-tertiary',
    label: 'Reading files',
  },
  INDEXING: {
    bg: 'bg-primary-tint text-on-primary-tint border-primary/20',
    dot: 'bg-primary',
    label: 'Indexing',
  },
  READY: {
    bg: 'bg-secondary-tint text-on-secondary-tint border-secondary/20',
    dot: 'bg-secondary',
    label: 'Ready',
  },
  PARTIAL_READY: {
    bg: 'bg-primary-tint text-on-primary-tint border-primary/20',
    dot: 'bg-primary',
    label: 'Partially Ready',
  },
  FAILED: {
    bg: 'bg-error-container text-on-error-container border-error/25',
    dot: 'bg-error',
    label: 'Failed',
  },
};

export function IngestionStatusBadge({ status }: { status: IngestionStatus }) {
  const style = INGESTION_STYLES[status];
  const isAnimated =
    status === 'QUEUED' ||
    status === 'ACQUIRING' ||
    status === 'PREPROCESSING' ||
    status === 'INDEXING';

  return (
    <span
      role="status"
      className={`inline-flex items-center gap-1.5 px-2.5 py-0.5 rounded-full border font-label text-label-sm whitespace-nowrap ${style.bg}`}
    >
      <span
        className={`inline-block w-2 h-2 rounded-full ${style.dot} ${isAnimated ? 'animate-pulse' : ''}`}
      />
      <span>{style.label}</span>
    </span>
  );
}

const RESPONSE_STATUS_STYLES: Record<ResponseStatus, string> = {
  COMPLETE: 'bg-secondary-tint text-on-secondary-tint border-secondary/20',
  PARTIAL: 'bg-primary-tint text-on-primary-tint border-primary/25',
  ABSTAINED: 'bg-error-container text-on-error-container border-error/25',
  NEEDS_CLARIFICATION: 'bg-tertiary-container text-on-tertiary-container border-tertiary/25',
};

const RESPONSE_STATUS_LABELS: Record<ResponseStatus, string> = {
  COMPLETE: 'Complete',
  PARTIAL: 'Partial Answer',
  ABSTAINED: 'Not Enough Info',
  NEEDS_CLARIFICATION: 'Needs Clarification',
};

export function ResponseStatusBadge({ status }: { status: ResponseStatus }) {
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full border font-label text-label-sm ${RESPONSE_STATUS_STYLES[status]}`}
    >
      {RESPONSE_STATUS_LABELS[status]}
    </span>
  );
}

const INVESTIGATION_LABELS: Record<InvestigationType, string> = {
  code_understanding: 'Code Walkthrough',
  impact_analysis: 'Change Impact',
  root_cause_analysis: 'Bug Diagnosis',
  security_analysis: 'Security Check',
  test_generation: 'Test Ideas',
  multimodal_analysis: 'Diagram & Code Check',
};

export function InvestigationTypeBadge({ type }: { type: InvestigationType }) {
  return (
    <span className="inline-flex items-center px-2 py-0.5 rounded-full border border-outline-variant bg-surface-container text-on-surface-muted font-label text-label-sm">
      {INVESTIGATION_LABELS[type]}
    </span>
  );
}

const MODALITY_STYLES: Record<Modality, string> = {
  code: 'bg-surface-container text-on-surface border-outline-variant',
  documentation: 'bg-tertiary-container/60 text-on-tertiary-container border-tertiary/20',
  pdf: 'bg-primary-tint text-on-primary-tint border-primary/20',
  image: 'bg-secondary-tint text-on-secondary-tint border-secondary/25',
  log: 'bg-error-container/60 text-on-error-container border-error/20',
  test_report: 'bg-secondary-tint/60 text-on-secondary-tint border-secondary/20',
  api_spec: 'bg-tertiary-container/60 text-on-tertiary-container border-tertiary/20',
  sql_schema: 'bg-tertiary-container/60 text-on-tertiary-container border-tertiary/20',
  config: 'bg-surface-container text-on-surface-muted border-outline-variant',
  finding: 'bg-primary-tint text-on-primary-tint border-primary/25',
};

export function ModalityBadge({ modality }: { modality: Modality }) {
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full border font-mono text-[11px] uppercase tracking-wide ${MODALITY_STYLES[modality]}`}
    >
      {modality.replace(/_/g, ' ')}
    </span>
  );
}

const SEVERITY_STYLES: Record<FindingSeverity, string> = {
  critical: 'bg-error text-on-error border-error',
  high: 'bg-error-container text-on-error-container border-error/30',
  medium: 'bg-primary-tint text-on-primary-tint border-primary/30',
  low: 'bg-tertiary-container text-on-tertiary-container border-tertiary/25',
  info: 'bg-surface-container text-on-surface-muted border-outline-variant',
};

export function SeverityBadge({ severity }: { severity: FindingSeverity }) {
  return (
    <span
      className={`inline-flex items-center px-2 py-0.5 rounded-full border font-label text-label-sm uppercase ${SEVERITY_STYLES[severity]}`}
    >
      {severity}
    </span>
  );
}
