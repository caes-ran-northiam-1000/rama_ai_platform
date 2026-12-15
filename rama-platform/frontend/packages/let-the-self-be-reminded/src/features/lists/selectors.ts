import { MAX_LIST_NAME, type List } from './types';

export function sortLists(lists: readonly List[]): List[] {
  return [...lists].sort((a, b) => a.position - b.position);
}

/** Case-insensitive comparison. `exceptId` lets a list keep its own name when renamed. */
export function isListNameTaken(lists: readonly List[], name: string, exceptId?: string): boolean {
  const key = name.trim().toLowerCase();
  return lists.some((list) => list.id !== exceptId && list.name.toLowerCase() === key);
}

/** Returns `base` if free, otherwise `base (2)`, `base (3)`, and so on. */
export function uniqueListName(lists: readonly List[], base: string): string {
  if (!isListNameTaken(lists, base)) return base;
  for (let n = 2; ; n += 1) {
    const candidate = `${base.slice(0, MAX_LIST_NAME - 4)} (${n})`;
    if (!isListNameTaken(lists, candidate)) return candidate;
  }
}
