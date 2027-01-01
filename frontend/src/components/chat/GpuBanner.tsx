import React from 'react';
import { Gamepad2 } from 'lucide-react';
import { useGpuStatus } from '../../hooks/useGpuStatus';

/** Finché un gioco occupa la GPU: chi risponde intanto, e con quali limiti. Sparisce da sola a fine partita. */
export const GpuBanner: React.FC = () => {
  const gpu = useGpuStatus();
  if (!gpu.busy) return null;
  return (
    <div
      role="status"
      data-testid="gpu-banner"
      className="bg-amber-500/10 border-b border-amber-500/30 px-3 sm:px-6 py-1.5 flex items-start gap-2 text-xs text-amber-300 z-20 shrink-0 min-w-0"
    >
      <Gamepad2 size={14} aria-hidden="true" className="mt-0.5 shrink-0" />
      <span className="min-w-0 [overflow-wrap:anywhere]">
        {gpu.message}.{' '}
        {gpu.cloud
          ? `Sono disponibili solo i modelli cloud: risponde ${gpu.cloud.model} (${gpu.cloud.provider}), che non può usare dati privati e ha un costo.`
          : 'Nessun modello cloud è attivo: l’agente torna a rispondere alla fine della partita.'}
      </span>
    </div>
  );
};
