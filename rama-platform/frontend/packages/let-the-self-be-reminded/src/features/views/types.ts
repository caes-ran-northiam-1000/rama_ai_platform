import type { ListId } from '../reminders/types';

export type View =
  | { type: 'all' }
  | { type: 'pinned' }
  | { type: 'list'; listId: ListId };
