import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useListStore } from '../features/lists/listStore';
import { useReminderStore } from '../features/reminders/reminderStore';
import { useViewStore } from '../features/views/viewStore';
import { SearchDialog } from './SearchDialog';

beforeEach(() => {
  useListStore.getState().hydrate([]);
  useReminderStore.getState().hydrate([]);
  useViewStore.setState({ view: { type: 'pinned' }, pendingFocusId: null });
});

describe('SearchDialog', () => {
  it('finds reminders and switches to the all view on selection', async () => {
    const listId = useListStore.getState().addList('Non-Duality') as string;
    const id = useReminderStore.getState().addReminder(listId, 'Stillness behind thought') as string;
    const onClose = vi.fn();
    render(<SearchDialog open onClose={onClose} />);

    await userEvent.type(screen.getByRole('searchbox', { name: 'Search reminders' }), 'stillness');
    await userEvent.click(screen.getByRole('button', { name: /Stillness behind thought/ }));

    expect(useViewStore.getState().view).toEqual({ type: 'all' });
    expect(useViewStore.getState().pendingFocusId).toBe(id);
    expect(onClose).toHaveBeenCalled();
  });

  it('shows a gentle message when nothing matches', async () => {
    render(<SearchDialog open onClose={() => {}} />);
    await userEvent.type(screen.getByRole('searchbox', { name: 'Search reminders' }), 'zzz');
    expect(screen.getByText('Nothing matches. Try a shorter phrase.')).toBeInTheDocument();
  });

  it('closes on Escape', async () => {
    const onClose = vi.fn();
    render(<SearchDialog open onClose={onClose} />);
    await userEvent.keyboard('{Escape}');
    expect(onClose).toHaveBeenCalled();
  });
});
