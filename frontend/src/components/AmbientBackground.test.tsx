import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ThemeProvider } from '../theme/ThemeContext';
import { AmbientBackground } from './AmbientBackground';

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function renderWith(reduceMotion: boolean) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: reduceMotion && query === '(prefers-reduced-motion: reduce)',
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
  return render(
    <ThemeProvider>
      <AmbientBackground />
    </ThemeProvider>,
  );
}

describe('AmbientBackground', () => {
  it('disegna lo sfondo animato di default', () => {
    expect(renderWith(false).container.querySelector('[aria-hidden="true"]')).not.toBeNull();
  });

  it('con prefers-reduced-motion non disegna nulla: le sfocature pesano sulla GPU di un telefono', () => {
    expect(renderWith(true).container.innerHTML).toBe('');
  });
});
