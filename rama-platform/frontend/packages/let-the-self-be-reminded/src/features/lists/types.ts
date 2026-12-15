import type { ListId } from '../reminders/types';

export const LIST_COLORS = ['slate', 'sage', 'clay', 'plum'] as const;
export type ListColor = (typeof LIST_COLORS)[number];

export interface List {
  id: ListId;
  name: string;
  /** Order in the sidebar and on the board. Kept equal to the index after each change. */
  position: number;
  createdAt: string;
  /** Last content or organization edit, used to merge per-user cloud sync. */
  updatedAt?: string;
  /** Optional accent for the column. Undefined means the default neutral. */
  color?: ListColor;
}

export const MAX_LIST_NAME = 60;

/** Collapses whitespace, trims, and enforces the maximum length. Returns '' for blank names. */
export function normalizeListName(name: string): string {
  return name.replace(/\s+/g, ' ').trim().slice(0, MAX_LIST_NAME);
}
