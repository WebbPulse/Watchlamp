import { describe, expect, it } from 'vitest';

import { textAsWritten } from './storedText';

describe('textAsWritten', () => {
  it('undoes one round of escaping and no more', () => {
    expect(textAsWritten('a &amp; &lt;b&gt; &quot;c&quot; &#x27;d&#x27;')).toBe(
      `a & <b> "c" 'd'`
    );
    expect(textAsWritten('&amp;lt;')).toBe('&lt;');
    expect(textAsWritten('&copy;')).toBe('&copy;');
  });
});
