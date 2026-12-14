import React from 'react';
import { PRESET_COLORS } from './formStyles';

interface ColorPickerProps {
  value: string;
  onChange: (color: string) => void;
  colors?: string[];
  size?: 'sm' | 'md';
  /** Nome di un colore per i lettori di schermo (e il suggerimento); senza, vale l'esadecimale. */
  colorName?: (color: string) => string;
  /** Il selettore libero accanto ai colori predefiniti; senza, si sceglie solo tra `colors`. */
  allowCustom?: boolean;
}

/** Colori predefiniti, con in più un selettore libero se `allowCustom`. */
export const ColorPicker: React.FC<ColorPickerProps> = ({
  value,
  onChange,
  colors = PRESET_COLORS,
  size = 'sm',
  colorName = (color) => color,
  allowCustom = true,
}) => {
  const swatch = size === 'md' ? 'w-7 h-7' : 'w-6 h-6';
  return (
    <div className="flex flex-wrap items-center gap-2 pt-0.5" role="group" aria-label="Colore">
      {colors.map((color) => {
        const selected = value.toLowerCase() === color;
        return (
          <button
            key={color}
            type="button"
            onClick={() => onChange(color)}
            aria-pressed={selected}
            className={`${swatch} rounded-full border transition cursor-pointer ${
              selected ? 'scale-110 border-white ring-2 ring-accent shadow-md' : 'border-transparent hover:scale-105'
            }`}
            style={{ backgroundColor: color }}
            aria-label={`Colore ${colorName(color)}`}
            title={colorName(color)}
          />
        );
      })}
      {allowCustom && (
        <input
          type="color"
          value={value}
          onChange={(e) => onChange(e.target.value)}
          className={`${size === 'md' ? 'w-8 h-8 rounded-full' : 'w-7 h-7 rounded-sm'} border border-border cursor-pointer bg-transparent`}
          title="Colore personalizzato"
        />
      )}
    </div>
  );
};
