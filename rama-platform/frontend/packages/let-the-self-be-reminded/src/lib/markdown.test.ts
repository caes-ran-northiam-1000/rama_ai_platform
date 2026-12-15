import { describe, expect, it } from 'vitest';
import { listToMarkdown, parseListMarkdown } from './markdown';
import { makeList, makeReminder } from '../test/fixtures';

describe('Markdown export and import', () => {
  const today = '2026-03-10';

  it('writes acknowledged and open reminders as checkboxes', () => {
    const md = listToMarkdown(
      makeList({ name: 'Daily' }),
      [
        makeReminder({ text: 'Done today', acknowledgedOn: today }),
        makeReminder({ text: 'Still open' }),
      ],
      today,
    );
    expect(md).toContain('# Daily');
    expect(md).toContain('- [x] Done today');
    expect(md).toContain('- [ ] Still open');
  });

  it('round-trips the list name, items and multi-line text', () => {
    const md = listToMarkdown(
      makeList({ name: 'Inquiry' }),
      [makeReminder({ text: 'Line one\nLine two' }), makeReminder({ text: 'Second' })],
      today,
    );
    const parsed = parseListMarkdown(md);
    expect(parsed.name).toBe('Inquiry');
    expect(parsed.items).toEqual(['Line one\nLine two', 'Second']);
  });

  it('accepts plain Markdown bullets without checkboxes', () => {
    const parsed = parseListMarkdown('# Notes\n\n- first\n* second\n\nnot an item\n');
    expect(parsed.name).toBe('Notes');
    expect(parsed.items).toEqual(['first', 'second']);
  });

  it('returns no name when there is no heading', () => {
    expect(parseListMarkdown('- only item').name).toBeNull();
  });
});
