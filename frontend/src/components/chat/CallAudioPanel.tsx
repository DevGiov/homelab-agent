import React, { useId, useState } from 'react';
import type { CallAudio } from '../../hooks/useCallAudio';
import type { AudioDevice } from '../../utils/audioRoute';

const ROW = 'flex min-h-10 items-center gap-2 cursor-pointer';

const Devices: React.FC<{ legend: string; devices: AudioDevice[]; selected: string; onSelect: (id: string) => void }> = ({ legend, devices, selected, onSelect }) => {
  const name = useId();
  return (
    <fieldset className="min-w-0">
      <legend className="font-medium">{legend}</legend>
      {[{ id: '', label: 'Predefinito' }, ...devices].map((device) => (
        <label key={device.id} className={ROW}>
          <input type="radio" name={name} checked={selected === device.id} onChange={() => onSelect(device.id)} className="shrink-0 w-4 h-4 accent-accent" />
          <span className="min-w-0 break-words">{device.label}</span>
        </label>
      ))}
    </fieldset>
  );
};

/** La scelta di microfono e uscita durante una chiamata, e ciò che il browser dice del suo audio. */
export const CallAudioPanel: React.FC<{ id: string; audio: CallAudio }> = ({ id, audio }) => {
  const [copied, setCopied] = useState('');
  const diagnostics = audio.diagnostics();
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(diagnostics);
      setCopied('Copiato.');
    } catch {
      setCopied('Non riesco a copiare: seleziona il testo.');
    }
  };
  return (
    <div id={id} className="flex flex-col gap-2 border-t border-accent/30 px-3 py-2 max-h-[40vh] overflow-y-auto text-xs text-fg">
      <Devices legend="Microfono" devices={audio.inputs} selected={audio.input} onSelect={audio.selectInput} />
      {/* Con una sola voce non c'è niente da scegliere */}
      {audio.outputs.length >= 2 ? (
        <Devices legend="Uscita" devices={audio.outputs} selected={audio.output} onSelect={audio.selectOutput} />
      ) : (
        <p className="text-fg-muted">{audio.outputHint}</p>
      )}
      {audio.speakerTest !== null && (
        <label className={ROW}>
          <input type="checkbox" checked={audio.speakerTest} onChange={(e) => audio.setSpeakerTest(e.target.checked)} className="shrink-0 w-4 h-4 accent-accent" />
          <span>Prova l'altoparlante</span>
        </label>
      )}
      {audio.error && (
        <p role="alert" className="text-amber-300">
          {audio.error}
        </p>
      )}
      <details>
        <summary className="py-3 cursor-pointer text-fg-muted">Dettagli</summary>
        <pre className="whitespace-pre-wrap break-all select-text rounded-lg border border-border bg-panel p-2">{diagnostics}</pre>
        <div className="flex items-center gap-2">
          <button type="button" onClick={() => void copy()} className="min-h-10 min-w-10 rounded-lg px-3 font-medium text-accent-text hover:bg-panel cursor-pointer">
            Copia
          </button>
          <span role="status" className="text-fg-muted">
            {copied}
          </span>
        </div>
      </details>
    </div>
  );
};
