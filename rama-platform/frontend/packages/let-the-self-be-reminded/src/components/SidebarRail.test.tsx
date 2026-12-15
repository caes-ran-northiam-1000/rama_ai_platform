import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { useListStore } from '../features/lists/listStore';
import { useReminderStore } from '../features/reminders/reminderStore';
import { useViewStore } from '../features/views/viewStore';
import { SidebarRail } from './SidebarRail';

beforeEach(() => {
  useListStore.getState().hydrate([]);
  useReminderStore.getState().hydrate([]);
  useViewStore.setState({ view: { type: 'all' }, pendingFocusId: null });
});

describe('SidebarRail', () => {
  it('shows views and each list with its count', () => {
    const listId = useListStore.getState().addList('Daily Orientation') as string;
    useReminderStore.getState().addReminder(listId, 'Morning grounding');

    render(<SidebarRail open createListRequest={0} onNavigate={() => {}} />);

    expect(screen.getByRole('button', { name: /All reminders/ })).toHaveAttribute('aria-current', 'page');
    expect(screen.getByRole('button', { name: /Daily Orientation/ })).toBeInTheDocument();
  });

  it('switches the view when a list is chosen', async () => {
    const listId = useListStore.getState().addList('Evenings') as string;
    const onNavigate = vi.fn();
    render(<SidebarRail open createListRequest={0} onNavigate={onNavigate} />);

    await userEvent.click(screen.getByRole('button', { name: /Evenings/ }));

    expect(useViewStore.getState().view).toEqual({ type: 'list', listId });
    expect(onNavigate).toHaveBeenCalled();
  });

  it('creates a list from the inline form and refuses duplicates', async () => {
    render(<SidebarRail open createListRequest={0} onNavigate={() => {}} />);

    await userEvent.click(screen.getByRole('button', { name: 'Create new list' }));
    const field = screen.getByRole('textbox', { name: 'New list name' });
    await userEvent.type(field, 'Rama{Enter}');
    expect(useListStore.getState().lists.map((l) => l.name)).toEqual(['Rama']);

    await userEvent.type(field, 'rama{Enter}');
    expect(useListStore.getState().lists).toHaveLength(1);
  });
});
