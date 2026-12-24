import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { CalendarSidebar } from './CalendarSidebar';

afterEach(cleanup);

describe('CalendarSidebar: categorie', () => {
  it('«Casa» filtra la categoria `home`', () => {
    const onCategoryChange = vi.fn();
    render(
      <CalendarSidebar calendars={[]} visibleCalendarIds={new Set()} onToggleCalendar={vi.fn()} searchQuery="" onSearchChange={vi.fn()} category="all"
        onCategoryChange={onCategoryChange} totalEvents={0} filteredEvents={0} onManageCalendars={vi.fn()} isMobileOpen={false} onCloseMobile={vi.fn()} />,
    );
    fireEvent.click(screen.getByRole('button', { name: 'Casa' }));
    expect(onCategoryChange).toHaveBeenCalledWith('home');
  });
});
