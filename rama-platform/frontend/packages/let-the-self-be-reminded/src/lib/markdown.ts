import type { List } from '../features/lists/types';
import { isAcknowledged } from '../features/reminders/selectors';
import type { Reminder } from '../features/reminders/types';

/**
 * Writes a list as Markdown:
 *   # List name
 *   - [x] acknowledged reminder
 *   - [ ] open reminder
 *     continuation lines are indented by two spaces
 */
export function listToMarkdown(list: Pick<List, 'name'>, reminders: Reminder[], today: string): string {
  const lines: string[] = [`# ${list.name}`, ''];
  for (const reminder of reminders) {
    const [first, ...rest] = reminder.text.split('\n');
    const mark = isAcknowledged(reminder, today) ? 'x' : ' ';
    lines.push(`- [${mark}] ${first}`);
    for (const line of rest) lines.push(`  ${line}`);
  }
  return `${lines.join('\n')}\n`;
}

export interface ParsedList {
  name: string | null;
  items: string[];
}

/** Reads the format produced by listToMarkdown, and tolerates plain Markdown bullet lists. */
export function parseListMarkdown(markdown: string): ParsedList {
  let name: string | null = null;
  const items: string[] = [];
  let current: string[] | null = null;

  const flush = () => {
    if (current) items.push(current.join('\n'));
    current = null;
  };

  for (const raw of markdown.split(/\r?\n/)) {
    const heading = /^#\s+(.+)$/.exec(raw);
    if (heading && name === null && items.length === 0 && current === null) {
      name = heading[1].trim();
      continue;
    }

    const bullet = /^[-*]\s+(?:\[[ xX]\]\s+)?(.*)$/.exec(raw);
    if (bullet) {
      flush();
      current = [bullet[1].trim()];
      continue;
    }

    if (current && /^ {2}\S/.test(raw)) {
      current.push(raw.slice(2).trimEnd());
      continue;
    }

    if (raw.trim() === '') {
      flush();
    }
  }
  flush();

  return { name, items: items.map((item) => item.trim()).filter(Boolean) };
}
