/** Focuses the first visible "Add a reminder" field. Returns false if none is on screen. */
export function focusQuickEntry(): boolean {
  const field = document.querySelector<HTMLTextAreaElement>('[data-quick-entry]');
  if (!field) return false;
  field.focus();
  return true;
}
