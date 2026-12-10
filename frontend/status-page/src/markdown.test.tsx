import { render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { Markdown } from './markdown';
import { decodeEntities, safeHref } from './text';

/**
 * Renders Markdown and returns its container.
 *
 * @param source - The Markdown.
 * @returns The rendered container element.
 */
function renderMarkdown(source: string): HTMLElement {
  return render(<Markdown source={source} />).container;
}

describe('Markdown', () => {
  it('renders paragraphs, emphasis and code', () => {
    const container = renderMarkdown(
      'One **bold** and *italic* and _also_ with `code`.\nSecond line.\n\nNext paragraph.'
    );

    expect(container.querySelectorAll('p')).toHaveLength(2);
    expect(container.querySelector('strong')).toHaveTextContent('bold');
    expect(container.querySelectorAll('em')).toHaveLength(2);
    expect(container.querySelector('code')).toHaveTextContent('code');
    expect(container.querySelector('br')).not.toBeNull();
  });

  it('renders bullet and numbered lists', () => {
    const container = renderMarkdown('- one\n- **two**\n\n1. first\n2. second');

    expect(container.querySelectorAll('ul > li')).toHaveLength(2);
    expect(container.querySelectorAll('ol > li')).toHaveLength(2);
    expect(container.querySelector('ul strong')).toHaveTextContent('two');
  });

  it('shows escaped markup as text and never as elements', () => {
    const container = renderMarkdown(
      '&lt;script&gt;alert(1)&lt;/script&gt; <img src=x onerror=alert(1)> &amp;lt;'
    );

    expect(container.querySelector('script')).toBeNull();
    expect(container.querySelector('img')).toBeNull();
    expect(container).toHaveTextContent(
      '<script>alert(1)</script> <img src=x onerror=alert(1)> &lt;'
    );
  });

  it('links only http, https and mailto targets', () => {
    const container = renderMarkdown(
      '[web](https://example.com) [plain](http://example.com) [mail](mailto:ops@example.com) [js](javascript:alert(1)) [data](data:text/html,x) [rel](/admin) [hash](#)'
    );

    const anchors = Array.from(container.querySelectorAll('a'));
    expect(anchors.map((anchor) => anchor.getAttribute('href'))).toEqual([
      'https://example.com',
      'http://example.com',
      'mailto:ops@example.com',
    ]);
    expect(anchors[0]).toHaveAttribute('rel', 'noopener noreferrer nofollow');
    expect(container).toHaveTextContent('web plain mail js) data rel hash');
  });

  it('decodes only known entities', () => {
    expect(decodeEntities('&lt;&gt;&amp;&quot;&#x27;&#39;&nbsp;')).toBe(
      "<>&\"''&nbsp;"
    );
  });

  it('accepts only absolute safe URLs', () => {
    expect(safeHref('HTTPS://example.com')).toBe('HTTPS://example.com');
    expect(safeHref('javascript:alert(1)')).toBeNull();
    expect(safeHref('//evil.example')).toBeNull();
    expect(safeHref('#')).toBeNull();
  });
});
