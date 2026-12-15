import { render, screen } from '@testing-library/react';
import axe from 'axe-core';
import { beforeEach, describe, expect, it } from 'vitest';
import { useListStore } from '../features/lists/listStore';
import { useReminderStore } from '../features/reminders/reminderStore';
import { App } from './App';

beforeEach(() => {
  useListStore.getState().hydrate([]);
  useReminderStore.getState().hydrate([]);
});

describe('accessibility', () => {
  it('has no axe violations on a populated board', async () => {
    const listId = useListStore.getState().addList('Non-Duality') as string;
    useReminderStore.getState().addReminder(listId, 'Stillness behind thought');

    const { container } = render(<App />);
    await screen.findByRole('checkbox', { name: 'Stillness behind thought' });

    const results = await axe.run(container, {
      // Colour contrast needs real layout and rendering, which jsdom does not provide.
      rules: { 'color-contrast': { enabled: false } },
    });
    expect(results.violations.map((v) => `${v.id}: ${v.help}`)).toEqual([]);
  });
});
