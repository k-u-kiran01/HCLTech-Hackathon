import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';

interface MarkdownWithCitationsProps {
  content: string;
  onSelectCitationId?: (citationId: string) => void;
}

/**
 * Converts prose citation tags like `[E1]` into safe markdown links `[E1](#cite-E1)`
 * while skipping fenced code blocks and inline code spans.
 * Never emits raw HTML; ReactMarkdown renders without rehype-raw.
 */
function linkifyCitations(markdown: string): string {
  const segments = markdown.split(/(```[\s\S]*?```|`[^`\n]+`)/g);
  return segments
    .map((segment, index) => {
      // Odd indexes are fenced or inline code blocks — keep verbatim
      if (index % 2 === 1) return segment;
      // Avoid double-linking if already formatted as [E1](...)
      return segment.replace(/\[(E\d+)\](?!\()/g, '[$1](#cite-$1)');
    })
    .join('');
}

export function MarkdownWithCitations({
  content,
  onSelectCitationId,
}: MarkdownWithCitationsProps) {
  const processed = linkifyCitations(content);

  return (
    <div className="codesense-markdown break-words">
      <ReactMarkdown
        remarkPlugins={[remarkGfm]}
        components={{
          a({ href, children }) {
            if (href && href.startsWith('#cite-')) {
              const citeId = href.slice('#cite-'.length);
              return (
                <button
                  type="button"
                  onClick={() => onSelectCitationId?.(citeId)}
                  className="inline-flex items-center px-1.5 py-0.5 mx-0.5 rounded-full bg-secondary-tint text-on-secondary-tint border border-secondary/25 font-mono text-[11px] font-medium hover:bg-secondary-container transition-colors align-baseline"
                  title={`Inspect citation ${citeId}`}
                >
                  {children}
                </button>
              );
            }

            if (href && /^https?:\/\//i.test(href)) {
              return (
                <a
                  href={href}
                  target="_blank"
                  rel="noopener noreferrer"
                  className="text-tertiary underline underline-offset-2 hover:text-primary"
                >
                  {children}
                </a>
              );
            }

            return <span className="font-mono text-mono-sm text-on-surface-muted">{children}</span>;
          },
        }}
      >
        {processed}
      </ReactMarkdown>
    </div>
  );
}
