import { downloadText, safeFilename } from '../../lib/download';
import { todayLocalISO } from '../../lib/dates';
import { listToMarkdown, parseListMarkdown } from '../../lib/markdown';
import { notify } from '../../lib/toast';
import { remindersInList } from '../reminders/selectors';
import { useReminderStore } from '../reminders/reminderStore';
import { useViewStore } from '../views/viewStore';
import { uniqueListName } from './selectors';
import { useListStore } from './listStore';
import { normalizeListName } from './types';

/** Deletes a list and all of its reminders, moving the view away if it was showing that list. */
export function deleteListWithReminders(listId: string): void {
  const removed = useListStore.getState().deleteList(listId);
  if (!removed) return;

  const count = useReminderStore.getState().deleteForList(listId);

  const { view, setView } = useViewStore.getState();
  if (view.type === 'list' && view.listId === listId) {
    setView({ type: 'all' });
  }

  notify(`Deleted “${removed.name}” and ${count} ${count === 1 ? 'reminder' : 'reminders'}.`);
}

/** Downloads one list as a Markdown file. */
export function exportListMarkdown(listId: string): void {
  const list = useListStore.getState().lists.find((l) => l.id === listId);
  if (!list) return;
  const reminders = remindersInList(Object.values(useReminderStore.getState().reminders), listId);
  downloadText(safeFilename(list.name), listToMarkdown(list, reminders, todayLocalISO()));
  notify(`Exported “${list.name}”.`);
}

/** Creates a list from Markdown text. Returns the new list id, or null if nothing could be created. */
export function importListMarkdown(text: string, fallbackName: string): string | null {
  const parsed = parseListMarkdown(text);
  const base = normalizeListName(parsed.name ?? fallbackName) || 'Imported list';
  const name = uniqueListName(useListStore.getState().lists, base);
  const id = useListStore.getState().addList(name);
  if (!id) return null;
  for (const item of parsed.items) {
    useReminderStore.getState().addReminder(id, item);
  }
  notify(`Imported “${name}” with ${parsed.items.length} ${parsed.items.length === 1 ? 'reminder' : 'reminders'}.`);
  return id;
}
