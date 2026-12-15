import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it } from 'vitest';
import { useReminderStore } from '../features/reminders/reminderStore';
import { todayLocalISO } from '../lib/dates';
import { makeReminder } from '../test/fixtures';
import { ReminderItem } from './ReminderItem';

beforeEach(() => {
  useReminderStore.getState().hydrate([]);
});

describe('ReminderItem', () => {
  it('acknowledges the reminder when its checkbox is clicked', async () => {
    const reminder = makeReminder({ id: 'r-1', text: 'Stillness behind thought' });
    useReminderStore.getState().hydrate([reminder]);

    render(
      <ul>
        <ReminderItem reminder={reminder} today={todayLocalISO()} draggable={false} />
      </ul>,
    );

    await userEvent.click(screen.getByRole('checkbox', { name: 'Stillness behind thought' }));
    expect(useReminderStore.getState().reminders['r-1'].acknowledgedOn).toBe(todayLocalISO());
  });
});
