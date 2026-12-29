import React from 'react';
import type { UiTile } from '../../api/ui';

export const GridBlock: React.FC<{ items: UiTile[]; columns: number; render: (tile: UiTile) => React.ReactNode }> = ({ items, columns, render }) => (
  <div data-ui="grid" className={`grid gap-2 ${columns === 3 ? 'grid-cols-3' : 'grid-cols-2'}`}>
    {items.map((tile, i) => (
      <div key={i} className="min-w-0">
        {render(tile)}
      </div>
    ))}
  </div>
);
