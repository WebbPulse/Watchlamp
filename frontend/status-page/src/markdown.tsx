import type { ReactNode } from 'react';
import { decodeEntities, safeHref } from './text';

const INLINE =
  /`([^`]+)`|\*\*(.+?)\*\*|\[([^\]]+)\]\(([^)\s]+)\)|\*([^*\s][^*]*)\*|_([^_\s][^_]*)_/g;
const BULLET = /^\s*[-*]\s+/;
const NUMBERED = /^\s*\d+[.)]\s+/;
/**
 * Renders inline Markdown (code, bold, italic and links) as React elements.
 *
 * @param text - One line or paragraph of decoded Markdown.
 * @param key - A prefix that keeps the produced keys unique.
 * @returns The rendered nodes.
 */
function inline(text: string, key: string): ReactNode[] {
  const nodes: ReactNode[] = [];
  let last = 0;
  for (const match of text.matchAll(INLINE)) {
    const [whole, code, bold, linkText, linkTarget, star, underscore] = match;
    const at = match.index;
    const id = `${key}-${at}`;
    if (at > last) {
      nodes.push(text.slice(last, at));
    }
    if (code !== undefined) {
      nodes.push(<code key={id}>{code}</code>);
    } else if (bold !== undefined) {
      nodes.push(<strong key={id}>{inline(bold, id)}</strong>);
    } else if (linkText !== undefined && linkTarget !== undefined) {
      const href = safeHref(linkTarget);
      nodes.push(
        href === null ? (
          <span key={id}>{inline(linkText, id)}</span>
        ) : (
          <a key={id} href={href} rel="noopener noreferrer nofollow">
            {inline(linkText, id)}
          </a>
        )
      );
    } else {
      nodes.push(<em key={id}>{inline(star ?? underscore ?? '', id)}</em>);
    }
    last = at + whole.length;
  }
  if (last < text.length) {
    nodes.push(text.slice(last));
  }
  return nodes;
}

/**
 * Renders the lines of a paragraph, keeping single line breaks.
 *
 * @param lines - The paragraph's lines.
 * @param key - A prefix that keeps the produced keys unique.
 * @returns The rendered nodes.
 */
function lines(lines: string[], key: string): ReactNode[] {
  return lines.flatMap((line, index) => {
    const rendered = inline(line, `${key}-${index}`);
    return index === 0
      ? rendered
      : [<br key={`${key}-br-${index}`} />, ...rendered];
  });
}

/**
 * Renders one blank-line-separated block as a list or a paragraph.
 *
 * @param block - The block's text.
 * @param key - The block's key.
 * @returns The rendered element.
 */
function block(block: string, key: string): ReactNode {
  const rows = block.split('\n');
  if (rows.every((row) => BULLET.test(row))) {
    return (
      <ul key={key}>
        {rows.map((row, index) => (
          <li key={index}>
            {inline(row.replace(BULLET, ''), `${key}-${index}`)}
          </li>
        ))}
      </ul>
    );
  }
  if (rows.every((row) => NUMBERED.test(row))) {
    return (
      <ol key={key}>
        {rows.map((row, index) => (
          <li key={index}>
            {inline(row.replace(NUMBERED, ''), `${key}-${index}`)}
          </li>
        ))}
      </ol>
    );
  }
  return <p key={key}>{lines(rows, key)}</p>;
}

/**
 * Renders a small, safe subset of Markdown without ever producing raw HTML.
 *
 * Paragraphs, bullet and numbered lists, bold, italic, inline code and links are supported.
 * Everything is emitted as React elements and text, so markup in the source is shown literally,
 * and only absolute http, https and mailto links become anchors.
 *
 * @param props - The component's props.
 * @param props.source - The sanitized Markdown.
 * @returns The rendered Markdown.
 */
export function Markdown({ source }: { source: string }) {
  const blocks = decodeEntities(source)
    .replace(/\r\n?/g, '\n')
    .split(/\n\s*\n/)
    .map((text) => text.trim())
    .filter((text) => text.length > 0);
  return (
    <div className="markdown">
      {blocks.map((text, index) => block(text, `b${index}`))}
    </div>
  );
}
