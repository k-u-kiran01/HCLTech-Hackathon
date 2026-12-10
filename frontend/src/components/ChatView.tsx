import { useCallback, useEffect, useState, type FormEvent } from 'react';
import {
  AlertCircle,
  AlertTriangle,
  ArrowUp,
  HelpCircle,
  Loader2,
  MapPin,
  MessageSquarePlus,
  ShieldAlert,
  Sparkles,
  Terminal,
} from 'lucide-react';
import { ApiError, apiClient } from '../api/client';
import type {
  AnalysisFinding,
  BudgetUsage,
  Citation,
  ConversationSummary,
  InvestigationType,
  RepositoryStatusResponse,
  ResponseStatus,
  ToolCallTrace,
} from '../types/api';
import { MarkdownWithCitations } from './MarkdownWithCitations';
import {
  InvestigationTypeBadge,
  ResponseStatusBadge,
  SeverityBadge,
} from './StatusBadge';

export interface EvidenceSelectionPayload {
  citations: Citation[];
  toolTrace: ToolCallTrace[];
  budgetUsage: BudgetUsage | null;
  selectedCitationId?: string | null;
}

interface UiChatMessage {
  id: string;
  role: 'user' | 'assistant';
  content: string;
  status: ResponseStatus | null;
  investigationType?: InvestigationType;
  citations: Citation[];
  findings: AnalysisFinding[];
  limitations: string[];
  unsupportedClaimsRemoved: string[];
  clarificationQuestion: string | null;
  originalQueryForClarification?: string;
  toolTrace: ToolCallTrace[];
  budgetUsage: BudgetUsage | null;
  createdAt: string;
}

interface ChatViewProps {
  repo: RepositoryStatusResponse | null;
  onInspectEvidence: (payload: EvidenceSelectionPayload) => void;
  onGoToRepoTab: () => void;
}

const SUGGESTED_PROMPTS = [
  'How does the architecture diagram compare to the actual code implementation?',
  'Trace the main request lifecycle and cite exact file paths and line ranges',
  'Identify any security risks or unhandled error paths in the core modules',
];

export function ChatView({ repo, onInspectEvidence, onGoToRepoTab }: ChatViewProps) {
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [activeConversationId, setActiveConversationId] = useState<string | null>(null);
  const [messages, setMessages] = useState<UiChatMessage[]>([]);
  const [loadingHistory, setLoadingHistory] = useState(false);

  const [query, setQuery] = useState('');
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const [clarificationText, setClarificationText] = useState('');

  const repoId = repo?.repo_id ?? null;
  const isRepoQueryable =
    repo?.status === 'READY' || repo?.status === 'PARTIAL_READY';

  const mapConversationToMessages = useCallback(
    (conv: ConversationSummary): UiChatMessage[] =>
      conv.messages.map((m) => ({
        id: m.message_id,
        role: m.role === 'user' ? 'user' : 'assistant',
        content: m.content,
        status: m.status,
        citations: m.citations,
        findings: m.findings,
        limitations: [],
        unsupportedClaimsRemoved: [],
        clarificationQuestion: null,
        toolTrace: m.tool_trace,
        budgetUsage: null,
        createdAt: m.created_at,
      })),
    [],
  );

  // Load conversations whenever active repo changes
  useEffect(() => {
    let active = true;
    setError(null);
    setConversations([]);
    setActiveConversationId(null);
    setMessages([]);
    setClarificationText('');

    if (!repoId) return;

    async function loadConversations() {
      setLoadingHistory(true);
      try {
        const res = await apiClient.getConversations(repoId!);
        if (!active) return;
        setConversations(res.conversations);
        if (res.conversations.length > 0) {
          const latest = res.conversations[0];
          setActiveConversationId(latest.conversation_id);
          const mapped = mapConversationToMessages(latest);
          setMessages(mapped);

          // Automatically surface the latest assistant message's citations in EvidencePanel
          const lastAsst = [...mapped].reverse().find((m) => m.role === 'assistant');
          if (lastAsst && (lastAsst.citations.length > 0 || lastAsst.toolTrace.length > 0)) {
            onInspectEvidence({
              citations: lastAsst.citations,
              toolTrace: lastAsst.toolTrace,
              budgetUsage: lastAsst.budgetUsage,
              selectedCitationId: lastAsst.citations[0]?.citation_id ?? null,
            });
          }
        }
      } catch (err) {
        if (!active) return;
        if (err instanceof ApiError && err.status === 401) return;
        setError(err instanceof Error ? err.message : 'Failed to load conversation history.');
      } finally {
        if (active) setLoadingHistory(false);
      }
    }

    void loadConversations();
    return () => {
      active = false;
    };
  }, [repoId, mapConversationToMessages, onInspectEvidence]);

  function handleSelectConversation(convId: string) {
    setError(null);
    setClarificationText('');
    if (!convId) {
      setActiveConversationId(null);
      setMessages([]);
      return;
    }
    const found = conversations.find((c) => c.conversation_id === convId);
    if (!found) return;
    setActiveConversationId(found.conversation_id);
    const mapped = mapConversationToMessages(found);
    setMessages(mapped);
    const lastAsst = [...mapped].reverse().find((m) => m.role === 'assistant');
    if (lastAsst) {
      onInspectEvidence({
        citations: lastAsst.citations,
        toolTrace: lastAsst.toolTrace,
        budgetUsage: lastAsst.budgetUsage,
        selectedCitationId: lastAsst.citations[0]?.citation_id ?? null,
      });
    }
  }

  async function sendChatQuery(
    queryText: string,
    options?: { clarificationResponse?: string; conversationId?: string | null },
  ) {
    if (!repoId || !queryText.trim()) return;
    setError(null);
    setSending(true);

    const trimmedQuery = queryText.trim();
    const trimmedClarification = options?.clarificationResponse?.trim() || null;
    const convIdToUse =
      options?.conversationId !== undefined ? options.conversationId : activeConversationId;

    const optimisticUserMsg: UiChatMessage = {
      id: `local-user-${Date.now()}`,
      role: 'user',
      content: trimmedClarification
        ? `Clarification: ${trimmedClarification}`
        : trimmedQuery,
      status: null,
      citations: [],
      findings: [],
      limitations: [],
      unsupportedClaimsRemoved: [],
      clarificationQuestion: null,
      toolTrace: [],
      budgetUsage: null,
      createdAt: new Date().toISOString(),
    };

    setMessages((prev) => [...prev, optimisticUserMsg]);
    if (!trimmedClarification) {
      setQuery('');
    } else {
      setClarificationText('');
    }

    try {
      const response = await apiClient.chat({
        repo_id: repoId,
        query: trimmedQuery,
        conversation_id: convIdToUse,
        clarification_response: trimmedClarification,
      });

      setActiveConversationId(response.conversation_id);

      const assistantMsg: UiChatMessage = {
        id: `asst-${Date.now()}`,
        role: 'assistant',
        content: response.answer,
        status: response.status,
        investigationType: response.investigation_type,
        citations: response.citations,
        findings: response.findings,
        limitations: response.limitations,
        unsupportedClaimsRemoved: response.unsupported_claims_removed,
        clarificationQuestion: response.clarification_question,
        originalQueryForClarification:
          response.status === 'NEEDS_CLARIFICATION' ? trimmedQuery : undefined,
        toolTrace: response.tool_trace,
        budgetUsage: response.budget_usage,
        createdAt: response.created_at,
      };

      setMessages((prev) => [...prev, assistantMsg]);

      onInspectEvidence({
        citations: response.citations,
        toolTrace: response.tool_trace,
        budgetUsage: response.budget_usage,
        selectedCitationId: response.citations[0]?.citation_id ?? null,
      });

      // Refresh conversation list metadata quietly
      try {
        const listRes = await apiClient.getConversations(repoId);
        setConversations(listRes.conversations);
      } catch {
        // Non-fatal
      }
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.detail);
      } else {
        setError('Failed to send chat query.');
      }
    } finally {
      setSending(false);
    }
  }

  function handleFormSubmit(e: FormEvent) {
    e.preventDefault();
    void sendChatQuery(query);
  }

  if (!repo) {
    return (
      <div className="p-gutter-xl max-w-3xl mx-auto w-full">
        <div className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-xl text-center flex flex-col items-center gap-gutter-md">
          <h2 className="font-headline text-headline-md text-on-surface">
            Ingest a repository to start chatting
          </h2>
          <p className="font-body text-body-md text-on-surface-muted max-w-md">
            Add a GitHub URL or ZIP archive first so codeSense can build its code graph, vector
            index, and cross-modal evidence store.
          </p>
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
    <div className="flex-1 flex flex-col justify-between min-h-0">
      {/* Conversation Toolbar */}
      <div className="px-gutter-xl py-gutter-sm bg-surface-container-lowest border-b border-outline-variant flex flex-wrap items-center justify-between gap-gutter-sm">
        <div className="flex items-center gap-gutter-sm min-w-0">
          <label
            htmlFor="conversation-select"
            className="font-label text-label-sm text-on-surface-muted uppercase"
          >
            Thread:
          </label>
          <select
            id="conversation-select"
            value={activeConversationId ?? ''}
            onChange={(e) => handleSelectConversation(e.target.value)}
            className="px-2.5 py-1 rounded bg-surface-container-low border border-outline-variant font-body text-body-sm text-on-surface max-w-[260px] truncate focus:outline-none focus:border-primary"
          >
            <option value="">New conversation</option>
            {conversations.map((conv) => (
              <option key={conv.conversation_id} value={conv.conversation_id}>
                {conv.title || conv.conversation_id.slice(0, 12)}
              </option>
            ))}
          </select>
          {loadingHistory && (
            <Loader2 className="w-3.5 h-3.5 animate-spin text-on-surface-muted" />
          )}
        </div>

        <button
          type="button"
          onClick={() => handleSelectConversation('')}
          className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded bg-surface-container-low border border-outline-variant font-label text-label-sm text-on-surface hover:bg-surface-container transition-colors"
        >
          <MessageSquarePlus className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
          <span>New Thread</span>
        </button>
      </div>

      {/* Scrollable Conversation Stream */}
      <div className="flex-1 overflow-y-auto px-gutter-xl py-gutter-xl">
        <div className="max-w-3xl mx-auto flex flex-col gap-gutter-xl">
          {!isRepoQueryable && (
            <div className="flex flex-wrap items-center justify-between gap-gutter-sm px-gutter-md py-gutter-sm rounded bg-primary-tint/60 border border-primary/25 text-on-primary-tint font-body text-body-sm">
              <div className="flex items-center gap-2">
                <AlertTriangle className="w-4 h-4 text-primary shrink-0" aria-hidden="true" />
                <span>
                  Repository <strong>{repo.name}</strong> is currently{' '}
                  <code className="font-mono">{repo.status}</code>. Chat becomes available once
                  status reaches <code>READY</code> or <code>PARTIAL_READY</code>.
                </span>
              </div>
              <button
                type="button"
                onClick={onGoToRepoTab}
                className="font-label text-label-sm text-primary underline"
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

          {messages.length === 0 ? (
            <div className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-xl flex flex-col gap-gutter-md">
              <div className="flex items-center gap-2">
                <span className="inline-flex items-center justify-center w-7 h-7 rounded bg-secondary text-on-secondary">
                  <Sparkles className="w-4 h-4" aria-hidden="true" />
                </span>
                <h2 className="font-title text-title-md text-on-surface">
                  Ask codeSense about {repo.name}
                </h2>
              </div>
              <p className="font-body text-body-md text-on-surface-muted">
                Every claim is verified against indexed code, documentation, diagrams, PDFs, and
                logs. Click any inline <span className="font-mono text-secondary">[E#]</span> tag to
                inspect the original file lines or image.
              </p>
            </div>
          ) : (
            messages.map((msg, msgIdx) => {
              if (msg.role === 'user') {
                return (
                  <div key={msg.id} className="flex justify-end">
                    <div className="max-w-xl bg-surface-container-lowest border border-outline-variant rounded-md px-gutter-lg py-gutter-md">
                      <p className="font-body text-body-lg text-on-surface whitespace-pre-wrap">
                        {msg.content}
                      </p>
                    </div>
                  </div>
                );
              }

              const isLatestMsg = msgIdx === messages.length - 1;
              const showClarificationPrompt =
                msg.status === 'NEEDS_CLARIFICATION' &&
                Boolean(msg.clarificationQuestion) &&
                isLatestMsg;

              return (
                <article key={msg.id} className="flex flex-col gap-gutter-md">
                  {/* AI Response Header */}
                  <div className="flex flex-wrap items-center justify-between gap-gutter-sm">
                    <div className="flex flex-wrap items-center gap-2">
                      <span className="inline-flex items-center justify-center w-7 h-7 rounded bg-secondary text-on-secondary">
                        <Sparkles className="w-4 h-4" aria-hidden="true" />
                      </span>
                      <span className="font-title text-title-md text-on-surface">
                        codeSense Analysis
                      </span>
                      {msg.status && <ResponseStatusBadge status={msg.status} />}
                      {msg.investigationType && (
                        <InvestigationTypeBadge type={msg.investigationType} />
                      )}
                      <span className="font-mono text-mono-sm text-on-surface-muted tabular-nums">
                        • {msg.citations.length} citations
                      </span>
                    </div>

                    {(msg.citations.length > 0 || msg.toolTrace.length > 0) && (
                      <button
                        type="button"
                        onClick={() =>
                          onInspectEvidence({
                            citations: msg.citations,
                            toolTrace: msg.toolTrace,
                            budgetUsage: msg.budgetUsage,
                            selectedCitationId: msg.citations[0]?.citation_id ?? null,
                          })
                        }
                        className="font-label text-label-sm text-primary hover:underline"
                      >
                        Inspect Evidence &amp; Trace
                      </button>
                    )}
                  </div>

                  {/* Answer Card */}
                  <div className="bg-surface-container-lowest border border-outline-variant rounded-md p-gutter-xl flex flex-col gap-gutter-md">
                    <MarkdownWithCitations
                      content={msg.content}
                      onSelectCitationId={(citeId) =>
                        onInspectEvidence({
                          citations: msg.citations,
                          toolTrace: msg.toolTrace,
                          budgetUsage: msg.budgetUsage,
                          selectedCitationId: citeId,
                        })
                      }
                    />

                    {/* Inline Quick Citation Pills */}
                    {msg.citations.length > 0 && (
                      <div className="pt-gutter-sm border-t border-outline-variant flex flex-wrap items-center gap-1.5">
                        <span className="font-label text-label-sm text-on-surface-muted mr-1">
                          Sources:
                        </span>
                        {msg.citations.map((c) => (
                          <button
                            key={`${msg.id}-${c.citation_id}`}
                            type="button"
                            onClick={() =>
                              onInspectEvidence({
                                citations: msg.citations,
                                toolTrace: msg.toolTrace,
                                budgetUsage: msg.budgetUsage,
                                selectedCitationId: c.citation_id,
                              })
                            }
                            className="inline-flex items-center gap-1 px-2 py-0.5 rounded-full bg-secondary-tint text-on-secondary-tint font-mono text-[11px] hover:bg-secondary-container transition-colors"
                          >
                            <MapPin className="w-3 h-3" aria-hidden="true" />
                            <span>
                              {c.citation_id}: {c.file_path}
                              {c.start_line !== null ? `:${c.start_line}` : ''}
                              {c.page_number !== null ? ` p.${c.page_number}` : ''}
                            </span>
                          </button>
                        ))}
                      </div>
                    )}

                    {/* Optional Structured Findings inside Chat */}
                    {msg.findings.length > 0 && (
                      <div className="pt-gutter-sm border-t border-outline-variant flex flex-col gap-gutter-sm">
                        <span className="font-label text-label-sm uppercase text-on-surface-muted">
                          Findings ({msg.findings.length})
                        </span>
                        {msg.findings.map((finding, fIdx) => (
                          <div
                            key={fIdx}
                            className="p-gutter-sm rounded bg-surface-container-low border border-outline-variant flex flex-col gap-1"
                          >
                            <div className="flex flex-wrap items-center gap-2">
                              <SeverityBadge severity={finding.severity} />
                              <span className="font-title text-title-md text-on-surface">
                                {finding.title}
                              </span>
                            </div>
                            <p className="font-body text-body-sm text-on-surface-muted">
                              {finding.description}
                            </p>
                          </div>
                        ))}
                      </div>
                    )}

                    {/* Limitations Callout */}
                    {msg.limitations.length > 0 && (
                      <div className="rounded bg-primary-tint/50 border border-primary/25 p-gutter-md flex flex-col gap-1">
                        <div className="flex items-center gap-1.5 font-label text-label-sm text-on-primary-tint uppercase">
                          <AlertTriangle className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
                          <span>Limitations</span>
                        </div>
                        <ul className="list-disc pl-5 font-body text-body-sm text-on-primary-tint">
                          {msg.limitations.map((lim, i) => (
                            <li key={i}>{lim}</li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {/* Unsupported Claims Removed Callout */}
                    {msg.unsupportedClaimsRemoved.length > 0 && (
                      <div className="rounded bg-surface-container-low border border-outline-variant p-gutter-md flex flex-col gap-1">
                        <div className="flex items-center gap-1.5 font-label text-label-sm text-on-surface-muted uppercase">
                          <ShieldAlert className="w-3.5 h-3.5 text-primary" aria-hidden="true" />
                          <span>Unsupported Claims Removed by Verifier</span>
                        </div>
                        <ul className="list-disc pl-5 font-body text-body-sm text-on-surface-muted">
                          {msg.unsupportedClaimsRemoved.map((claim, i) => (
                            <li key={i}>{claim}</li>
                          ))}
                        </ul>
                      </div>
                    )}

                    {/* Clarification Banner for NEEDS_CLARIFICATION */}
                    {showClarificationPrompt && (
                      <div className="rounded bg-tertiary-container/60 border border-tertiary/30 p-gutter-md flex flex-col gap-gutter-sm">
                        <div className="flex items-start gap-2 text-on-tertiary-container">
                          <HelpCircle
                            className="w-4 h-4 text-tertiary shrink-0 mt-0.5"
                            aria-hidden="true"
                          />
                          <div className="flex flex-col gap-0.5">
                            <span className="font-label text-label-sm uppercase">
                              Clarification Needed
                            </span>
                            <p className="font-body text-body-md">
                              {msg.clarificationQuestion}
                            </p>
                          </div>
                        </div>

                        <div className="flex flex-wrap items-center gap-gutter-sm">
                          <input
                            type="text"
                            value={clarificationText}
                            onChange={(e) => setClarificationText(e.target.value)}
                            placeholder="Provide clarification to resume the original query..."
                            className="flex-1 min-w-[200px] px-gutter-md py-1.5 rounded bg-surface-container-lowest border border-outline-variant focus:border-tertiary font-body text-body-sm text-on-surface focus:outline-none"
                          />
                          <button
                            type="button"
                            disabled={sending || !clarificationText.trim()}
                            onClick={() =>
                              void sendChatQuery(
                                msg.originalQueryForClarification || query || msg.content,
                                {
                                  clarificationResponse: clarificationText,
                                  conversationId: activeConversationId,
                                },
                              )
                            }
                            className="px-gutter-md py-1.5 rounded bg-tertiary text-on-tertiary font-label text-label-sm hover:opacity-90 disabled:opacity-50 transition-opacity"
                          >
                            Send Clarification
                          </button>
                        </div>
                      </div>
                    )}
                  </div>
                </article>
              );
            })
          )}

          {sending && (
            <div className="flex items-center gap-2 text-on-surface-muted font-body text-body-sm">
              <Loader2 className="w-4 h-4 animate-spin text-primary" />
              <span>Investigating repository evidence and verifying citations...</span>
            </div>
          )}
        </div>
      </div>

      {/* Bottom Docked Query Composer (matching Stitch code.html) */}
      <div className="sticky bottom-0 z-10 bg-surface border-t border-outline-variant px-gutter-xl py-gutter-md">
        <div className="max-w-3xl mx-auto flex flex-col gap-gutter-sm">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="font-label text-label-sm text-on-surface-muted mr-1">Suggested:</span>
            {SUGGESTED_PROMPTS.map((prompt) => (
              <button
                key={prompt}
                type="button"
                disabled={!isRepoQueryable || sending}
                onClick={() => setQuery(prompt)}
                className="px-2.5 py-0.5 rounded-full bg-surface-container-lowest border border-outline-variant font-body text-body-sm text-on-surface hover:border-primary disabled:opacity-50 transition-colors"
              >
                {prompt.length > 52 ? `${prompt.slice(0, 52)}...` : prompt}
              </button>
            ))}
          </div>

          <form
            onSubmit={handleFormSubmit}
            className="flex items-center gap-gutter-sm p-gutter-sm rounded-md bg-surface-container-lowest border border-outline-variant focus-within:border-primary"
          >
            <Terminal
              className="w-5 h-5 text-on-surface-muted ml-1 shrink-0"
              aria-hidden="true"
            />
            <input
              type="text"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
              disabled={!isRepoQueryable || sending}
              placeholder={
                isRepoQueryable
                  ? 'Ask about architecture, cross-modal diagrams, line references, or security...'
                  : 'Waiting for repository indexing to finish...'
              }
              aria-label="Ask a question about the repository"
              className="flex-1 bg-transparent border-0 p-1 font-body text-body-md text-on-surface placeholder:text-on-surface-muted focus:outline-none disabled:opacity-60"
            />
            <button
              type="submit"
              disabled={!isRepoQueryable || sending || !query.trim()}
              className="inline-flex items-center justify-center gap-1.5 px-gutter-lg py-2 rounded bg-primary text-on-primary font-label text-label-lg hover:bg-primary-container disabled:opacity-50 transition-colors whitespace-nowrap"
            >
              <span>Send Query</span>
              <ArrowUp className="w-4 h-4" aria-hidden="true" />
            </button>
          </form>
        </div>
      </div>
    </div>
  );
}
