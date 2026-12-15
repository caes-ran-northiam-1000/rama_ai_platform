import { render, fireEvent } from '@testing-library/react';
import { describe, expect, it, vi } from 'vitest';
import { useShortcuts } from './keyboard';

function Probe({ map }: { map: Parameters<typeof useShortcuts>[0] }) {
  useShortcuts(map);
  return <input aria-label="field" />;
}

describe('useShortcuts', () => {
  it('runs a plain key binding case-insensitively', () => {
    const n = vi.fn();
    render(<Probe map={{ n }} />);
    fireEvent.keyDown(document.body, { key: 'N' });
    expect(n).toHaveBeenCalledTimes(1);
  });

  it('prefers a shift binding when Shift is held', () => {
    const plain = vi.fn();
    const shifted = vi.fn();
    render(<Probe map={{ n: plain, 'shift+n': shifted }} />);
    fireEvent.keyDown(document.body, { key: 'N', shiftKey: true });
    expect(shifted).toHaveBeenCalledTimes(1);
    expect(plain).not.toHaveBeenCalled();
  });

  it('ignores shortcuts while typing in a text field', () => {
    const slash = vi.fn();
    const { getByLabelText } = render(<Probe map={{ '/': slash }} />);
    fireEvent.keyDown(getByLabelText('field'), { key: '/' });
    expect(slash).not.toHaveBeenCalled();
  });
});
