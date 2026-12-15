import { describe, expect, it } from 'vitest';
import { parseHash, toHash } from './routes';

describe('hash routing', () => {
  it('parses the three view forms', () => {
    expect(parseHash('#/all')).toEqual({ type: 'all' });
    expect(parseHash('#/pinned')).toEqual({ type: 'pinned' });
    expect(parseHash('#/list/abc-123')).toEqual({ type: 'list', listId: 'abc-123' });
  });

  it('rejects unknown hashes', () => {
    expect(parseHash('')).toBeNull();
    expect(parseHash('#/settings')).toBeNull();
  });

  it('round-trips a list view', () => {
    expect(parseHash(toHash({ type: 'list', listId: 'x y' }))).toEqual({ type: 'list', listId: 'x y' });
  });
});
