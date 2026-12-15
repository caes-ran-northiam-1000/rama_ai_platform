export type ReminderId = string;
export type ListId = string;

export interface Reminder {
  id: ReminderId;
  listId: ListId;
  /** Plain text. Line breaks are preserved. */
  text: string;
  pinned: boolean;
  /** Local date (YYYY-MM-DD) of the last acknowledgment, or null. */
  acknowledgedOn: string | null;
  /** Order within the list. Unique within a list. */
  position: number;
  createdAt: string;
  updatedAt: string;
}

export const MAX_PINNED = 12;
