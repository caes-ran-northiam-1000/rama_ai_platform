import { describe, expect, it } from 'vitest';
import { toLocalISODate } from './dates';

describe('toLocalISODate', () => {
  it('pads month and day', () => {
    expect(toLocalISODate(new Date(2026, 0, 5, 12))).toBe('2026-01-05');
  });

  it('uses the local calendar day at the end of the year', () => {
    expect(toLocalISODate(new Date(2026, 11, 31, 23, 59))).toBe('2026-12-31');
  });
});
