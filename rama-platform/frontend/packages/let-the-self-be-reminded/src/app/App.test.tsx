import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { App } from './App';

describe('App', () => {
  it('shows the first-run welcome when there are no lists', async () => {
    render(<App />);
    expect(await screen.findByRole('button', { name: 'Create your first list' })).toBeInTheDocument();
  });
});
