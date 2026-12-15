import { useState, type KeyboardEvent } from 'react';
import { Plus } from 'lucide-react';
import { MAX_REMINDER_LENGTH, useReminderStore } from '../features/reminders/reminderStore';

interface QuickEntryProps {
  listId: string;
}

export function QuickEntry({ listId }: QuickEntryProps) {
  const addReminder = useReminderStore((s) => s.addReminder);
  const [value, setValue] = useState('');

  const submit = () => {
    if (addReminder(listId, value) !== null) setValue('');
  };

  const onKeyDown = (event: KeyboardEvent<HTMLTextAreaElement>) => {
    if (event.nativeEvent.isComposing) return;
    if (event.key === 'Enter' && !event.shiftKey) {
      event.preventDefault();
      submit();
    } else if (event.key === 'Escape') {
      setValue('');
      event.currentTarget.blur();
    }
  };

  return (
    <div className="quick-entry">
      <Plus size={16} aria-hidden="true" className="quick-entry__icon" />
      <textarea
        data-quick-entry
        rows={1}
        className="quick-entry__input"
        aria-label="Add a reminder"
        placeholder="Add a reminder"
        value={value}
        maxLength={MAX_REMINDER_LENGTH}
        onChange={(e) => setValue(e.target.value)}
        onKeyDown={onKeyDown}
      />
    </div>
  );
}
