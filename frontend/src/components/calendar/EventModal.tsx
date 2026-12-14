import React, { useId, useRef, useState, useEffect } from 'react';
import { X, Trash2, Calendar as CalIcon, Clock, MapPin, Palette, Tag, AlertCircle, CheckCircle2 } from 'lucide-react';
import type { CalendarItem, CalendarEventItem, CalendarLabel } from '../../api/calendar';
import { calendarApi } from '../../api/calendar';
import { formatApiError } from '../../utils/error';
import { useConfirm } from '../../hooks/useConfirm';
import { useModalFocus } from '../../hooks/useModalFocus';
import { ConfirmDialog } from '../ConfirmDialog';

interface EventModalProps {
  isOpen: boolean;
  onClose: () => void;
  onSave: () => void;
  calendars: CalendarItem[];
  /** Etichette tra cui scegliere (la prima voce è "nessuna"). */
  labels?: CalendarLabel[];
  eventToEdit?: CalendarEventItem | null;
  defaultDate?: string; // YYYY-MM-DD
}

export const EventModal: React.FC<EventModalProps> = ({
  isOpen,
  onClose,
  onSave,
  calendars,
  labels = [],
  eventToEdit,
  defaultDate,
}) => {
  const titleId = useId();
  // Ogni etichetta è legata al suo campo: `${fieldId}-<campo>`
  const fieldId = useId();
  const [summary, setSummary] = useState('');
  const [calendarId, setCalendarId] = useState('');
  const [dtstart, setDtstart] = useState('');
  const [dtend, setDtend] = useState('');
  const [duration, setDuration] = useState('1h');
  const [useDuration, setUseDuration] = useState(true);
  const [allDay, setAllDay] = useState(false);
  const [location, setLocation] = useState('');
  const [description, setDescription] = useState('');
  const [category, setCategory] = useState('meeting');
  const [labelId, setLabelId] = useState('');
  const [importance, setImportance] = useState('normal');
  const [isSaving, setIsSaving] = useState(false);
  const [isDeleting, setIsDeleting] = useState(false);
  const dialogRef = useRef<HTMLDivElement>(null);
  useModalFocus(dialogRef, { active: isOpen, onClose: isSaving || isDeleting ? undefined : onClose });
  const { confirm, dialog } = useConfirm();
  const [error, setError] = useState<string | null>(null);
  const [conflictWarning, setConflictWarning] = useState<string | null>(null);

  useEffect(() => {
    if (!isOpen) return;

    setError(null);
    setConflictWarning(null);

    if (eventToEdit) {
      setSummary(eventToEdit.summary || '');
      setCalendarId(eventToEdit.calendar_id || (calendars[0]?.id ?? ''));
      setAllDay(eventToEdit.all_day);
      setLocation(eventToEdit.location || '');
      setDescription(eventToEdit.description || '');
      setCategory(eventToEdit.category || 'meeting');
      setLabelId(eventToEdit.label?.id ?? eventToEdit.label_id ?? '');
      setImportance(eventToEdit.importance || 'normal');
      setUseDuration(false);

      if (eventToEdit.all_day) {
        setDtstart(eventToEdit.dtstart.substring(0, 10));
        setDtend(eventToEdit.dtend.substring(0, 10));
      } else {
        setDtstart(eventToEdit.dtstart.substring(0, 16));
        setDtend(eventToEdit.dtend.substring(0, 16));
      }
    } else {
      // Nuovo evento
      const now = new Date();
      let datePrefix = defaultDate;
      if (!datePrefix) {
        const y = now.getFullYear();
        const m = String(now.getMonth() + 1).padStart(2, '0');
        const d = String(now.getDate()).padStart(2, '0');
        datePrefix = `${y}-${m}-${d}`;
      }

      const nextHour = String(Math.min(now.getHours() + 1, 23)).padStart(2, '0');
      const defaultStart = `${datePrefix}T${nextHour}:00`;

      setSummary('');
      setCalendarId(calendars.find(c => !c.is_read_only)?.id || calendars[0]?.id || '');
      setAllDay(false);
      setDtstart(defaultStart);
      setDtend('');
      setDuration('1h');
      setUseDuration(true);
      setLocation('');
      setDescription('');
      setCategory('meeting');
      setLabelId('');
      setImportance('normal');
    }
  }, [isOpen, eventToEdit, defaultDate, calendars]);

  // Controllo conflitti al cambio di orario
  useEffect(() => {
    if (!isOpen || allDay || !dtstart || eventToEdit) return;

    const checkTimeout = setTimeout(async () => {
      try {
        const res = await calendarApi.checkAvailability({
          start_time: dtstart,
          duration: useDuration ? duration : undefined,
          end_time: !useDuration && dtend ? dtend : undefined,
          calendar_id: calendarId || undefined,
        });

        if (!res.available && res.conflict_count > 0) {
          const names = res.conflicts.map(c => c.summary).slice(0, 2).join(', ');
          setConflictWarning(`Attenzione: ${res.conflict_count} evento/i in conflitto (${names})`);
        } else {
          setConflictWarning(null);
        }
      } catch {
        // Ignora errori di check background
      }
    }, 400);

    return () => clearTimeout(checkTimeout);
  }, [isOpen, dtstart, dtend, duration, useDuration, calendarId, allDay, eventToEdit]);

  if (!isOpen) return null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!summary.trim()) {
      setError('Inserisci un titolo per l\'evento');
      return;
    }
    if (!dtstart) {
      setError('Specifica la data di inizio');
      return;
    }

    setIsSaving(true);
    setError(null);

    try {
      let finalStart = dtstart;
      let finalEnd = dtend;

      if (allDay) {
        if (!finalStart.includes('T')) finalStart = `${finalStart}T00:00:00`;
        if (!finalEnd || !finalEnd.includes('T')) finalEnd = `${finalStart.substring(0, 10)}T23:59:59`;
      }

      if (eventToEdit) {
        await calendarApi.updateEvent(eventToEdit.uid || eventToEdit.id, {
          calendar_id: calendarId,
          summary: summary.trim(),
          dtstart: finalStart,
          dtend: !useDuration && finalEnd ? finalEnd : undefined,
          duration: useDuration ? duration : undefined,
          all_day: allDay,
          location: location.trim(),
          description: description.trim(),
          category,
          label_id: labelId || null,
          importance,
        });
      } else {
        await calendarApi.createEvent({
          calendar_id: calendarId,
          summary: summary.trim(),
          dtstart: finalStart,
          dtend: !useDuration && finalEnd ? finalEnd : undefined,
          duration: useDuration ? duration : undefined,
          all_day: allDay,
          location: location.trim(),
          description: description.trim(),
          category,
          label_id: labelId || undefined,
          importance,
        });
      }

      onSave();
      onClose();
    } catch (err: any) {
      setError(formatApiError(err, 'Errore durante il salvataggio dell\'evento'));
    } finally {
      setIsSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!eventToEdit) return;
    if (!(await confirm({ message: `Sei sicuro di voler eliminare l'evento "${eventToEdit.summary}"?` }))) return;

    setIsDeleting(true);
    setError(null);
    try {
      await calendarApi.deleteEvent(eventToEdit.uid || eventToEdit.id);
      onSave();
      onClose();
    } catch (err: any) {
      setError(formatApiError(err, 'Errore durante l\'eliminazione'));
    } finally {
      setIsDeleting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/60 backdrop-blur-xs flex items-center justify-center p-4 animate-in fade-in duration-200">
      <div
        ref={dialogRef}
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        className="w-full max-w-lg glass-panel border border-border/70 rounded-2xl shadow-2xl bg-panel overflow-hidden flex flex-col max-h-[90vh]"
        onClick={e => e.stopPropagation()}
      >
        {/* Modal Header */}
        <div className="px-4 sm:px-6 py-4 border-b border-border/50 flex items-center justify-between gap-2 bg-panel-header/50">
          <div className="flex items-center gap-2.5 min-w-0">
            <div className="w-8 h-8 shrink-0 rounded-lg bg-accent/15 border border-accent/30 flex items-center justify-center text-accent-text">
              <CalIcon size={18} />
            </div>
            <div className="min-w-0">
              <h2 id={titleId} className="font-semibold text-base text-fg">
                {eventToEdit ? 'Modifica Evento' : 'Nuovo Evento'}
              </h2>
              <p className="text-xs text-fg-muted">
                {eventToEdit ? 'Aggiorna i dettagli dell\'appuntamento' : 'Pianifica un nuovo appuntamento o promemoria'}
              </p>
            </div>
          </div>
          <button
            onClick={onClose}
            className="p-1.5 shrink-0 text-fg-muted hover:text-fg hover:bg-panel-hover rounded-lg transition"
            title="Chiudi"
          >
            <X size={18} />
          </button>
        </div>

        {/* Modal Body / Form */}
        <form onSubmit={handleSubmit} className="p-4 sm:p-6 overflow-y-auto stack-y-4 flex-1">
          {error && (
            <div role="alert" className="p-3 bg-rose-500/10 border border-rose-500/25 rounded-xl flex items-start gap-2.5 text-xs text-rose-300">
              <AlertCircle size={16} className="shrink-0 mt-0.5" />
              <span>{error}</span>
            </div>
          )}

          {conflictWarning && (
            <div role="status" className="p-3 bg-amber-500/10 border border-amber-500/25 rounded-xl flex items-start gap-2.5 text-xs text-amber-300">
              <AlertCircle size={16} className="shrink-0 mt-0.5" />
              <span>{conflictWarning}</span>
            </div>
          )}

          {/* Titolo */}
          <div>
            <label htmlFor={`${fieldId}-summary`} className="block text-xs font-medium text-fg/90 mb-1.5">
              Titolo Evento <span className="text-rose-400">*</span>
            </label>
            <input
              id={`${fieldId}-summary`}
              type="text"
              value={summary}
              onChange={e => setSummary(e.target.value)}
              placeholder="es. Riunione Team Progetto, Manutenzione Homelab..."
              required
              className="w-full px-3.5 py-2.5 bg-input-bg text-fg border border-input-border rounded-xl text-sm focus:border-accent transition shadow-inner"
            />
          </div>

          {/* Calendario & Categoria */}
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 *:min-w-0">
            <div>
              <label htmlFor={`${fieldId}-calendar`} className="block text-xs font-medium text-fg/90 mb-1.5">
                Calendario
              </label>
              <select
                id={`${fieldId}-calendar`}
                value={calendarId}
                onChange={e => setCalendarId(e.target.value)}
                className="w-full px-3 py-2 bg-input-bg text-fg border border-input-border rounded-xl text-xs focus:border-accent transition cursor-pointer"
              >
                {calendars.map(c => (
                  <option key={c.id} value={c.id} className="bg-panel text-fg">
                    {c.name} {c.is_read_only ? '(Sola lettura)' : ''}
                  </option>
                ))}
              </select>
            </div>

            <div>
              <label htmlFor={`${fieldId}-category`} className="block text-xs font-medium text-fg/90 mb-1.5 flex items-center gap-1">
                <Tag size={12} /> Categoria
              </label>
              <select
                id={`${fieldId}-category`}
                value={category}
                onChange={e => setCategory(e.target.value)}
                className="w-full px-3 py-2 bg-input-bg text-fg border border-input-border rounded-xl text-xs focus:border-accent transition cursor-pointer"
              >
                <option value="meeting" className="bg-panel text-fg">Riunione / Meeting</option>
                <option value="personal" className="bg-panel text-fg">Personale</option>
                <option value="homelab" className="bg-panel text-fg">Homelab / Server</option>
                <option value="flight" className="bg-panel text-fg">Viaggio / Volo</option>
                <option value="reminder" className="bg-panel text-fg">Promemoria</option>
                <option value="general" className="bg-panel text-fg">Generale</option>
              </select>
            </div>
          </div>

          {/* Etichetta: il suo colore è quello con cui l'evento si disegna nel calendario */}
          <div>
            <label htmlFor={`${fieldId}-label`} className="block text-xs font-medium text-fg/90 mb-1.5 flex items-center gap-1">
              <Palette size={12} /> Etichetta
            </label>
            <div className="flex items-center gap-2">
              <span
                aria-hidden="true"
                className="w-3.5 h-3.5 rounded-full shrink-0 border border-border/60"
                style={{ backgroundColor: labels.find((l) => l.id === labelId)?.color ?? 'transparent' }}
              />
              <select
                id={`${fieldId}-label`}
                value={labelId}
                onChange={e => setLabelId(e.target.value)}
                className="w-full px-3 py-2 bg-input-bg text-fg border border-input-border rounded-xl text-xs focus:border-accent transition cursor-pointer"
              >
                <option value="" className="bg-panel text-fg">Nessuna (colore del calendario)</option>
                {labels.map(l => (
                  <option key={l.id} value={l.id} className="bg-panel text-fg">
                    {l.name}
                  </option>
                ))}
              </select>
            </div>
          </div>

          {/* Flag Tutto il Giorno */}
          <div className="flex items-center gap-2 pt-1">
            <input
              type="checkbox"
              id={`${fieldId}-all-day`}
              checked={allDay}
              onChange={e => setAllDay(e.target.checked)}
              className="rounded-sm border-input-border text-accent-text bg-input-bg"
            />
            <label htmlFor={`${fieldId}-all-day`} className="text-xs font-medium text-fg cursor-pointer select-none">
              Evento per l'intera giornata
            </label>
          </div>

          {/* Date & Orari */}
          <div className="p-3.5 bg-panel-header/40 border border-border/60 rounded-xl stack-y-3">
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-3 *:min-w-0">
              <div>
                <label htmlFor={`${fieldId}-start`} className="block text-xs font-medium text-fg/90 mb-1 flex items-center gap-1">
                  <Clock size={12} /> {allDay ? 'Data' : 'Inizio'}
                </label>
                <input
                  id={`${fieldId}-start`}
                  type={allDay ? 'date' : 'datetime-local'}
                  value={dtstart}
                  onChange={e => setDtstart(e.target.value)}
                  required
                  style={{ colorScheme: 'dark' }}
                  className="w-full min-w-0 px-3 py-2 bg-input-bg text-fg border border-input-border rounded-lg text-xs focus:border-accent transition"
                />
              </div>

              {!allDay && (
                <div>
                  <div className="flex items-center justify-between mb-1">
                    <label htmlFor={`${fieldId}-end`} className="text-xs font-medium text-fg/90">
                      {useDuration ? 'Durata' : 'Fine'}
                    </label>
                    <button
                      type="button"
                      onClick={() => setUseDuration(!useDuration)}
                      className="text-xs text-accent-text hover:underline cursor-pointer font-medium"
                    >
                      {useDuration ? 'Specifica orario fine' : 'Usa durata'}
                    </button>
                  </div>

                  {useDuration ? (
                    <select
                      id={`${fieldId}-end`}
                      value={duration}
                      onChange={e => setDuration(e.target.value)}
                      className="w-full px-3 py-2 bg-input-bg text-fg border border-input-border rounded-lg text-xs focus:border-accent transition cursor-pointer"
                    >
                      <option value="15m" className="bg-panel text-fg">15 minuti</option>
                      <option value="30m" className="bg-panel text-fg">30 minuti</option>
                      <option value="45m" className="bg-panel text-fg">45 minuti</option>
                      <option value="1h" className="bg-panel text-fg">1 ora</option>
                      <option value="1h30m" className="bg-panel text-fg">1 ora e 30m</option>
                      <option value="2h" className="bg-panel text-fg">2 ore</option>
                      <option value="3h" className="bg-panel text-fg">3 ore</option>
                      <option value="4h" className="bg-panel text-fg">4 ore</option>
                    </select>
                  ) : (
                    <input
                      id={`${fieldId}-end`}
                      type="datetime-local"
                      value={dtend}
                      onChange={e => setDtend(e.target.value)}
                      style={{ colorScheme: 'dark' }}
                      className="w-full min-w-0 px-3 py-2 bg-input-bg text-fg border border-input-border rounded-lg text-xs focus:border-accent transition"
                    />
                  )}
                </div>
              )}
            </div>
          </div>

          {/* Luogo / Link Meeting */}
          <div>
            <label htmlFor={`${fieldId}-location`} className="block text-xs font-medium text-fg/90 mb-1.5 flex items-center gap-1">
              <MapPin size={12} /> Luogo o Link Virtuale
            </label>
            <input
              id={`${fieldId}-location`}
              type="text"
              value={location}
              onChange={e => setLocation(e.target.value)}
              placeholder="es. Stanza 3A, oppure https://meet.google.com/xyz..."
              className="w-full px-3.5 py-2 bg-input-bg text-fg border border-input-border rounded-xl text-xs focus:border-accent transition"
            />
          </div>

          {/* Descrizione / Note */}
          <div>
            <label htmlFor={`${fieldId}-description`} className="block text-xs font-medium text-fg/90 mb-1.5">
              Descrizione / Note
            </label>
            <textarea
              id={`${fieldId}-description`}
              rows={3}
              value={description}
              onChange={e => setDescription(e.target.value)}
              placeholder="Aggiungi ordine del giorno, codici prenotazione, note o dettagli..."
              className="w-full px-3.5 py-2 bg-input-bg text-fg border border-input-border rounded-xl text-xs focus:border-accent transition resize-none"
            />
          </div>

          {/* Modal Footer */}
          <div className="pt-2 border-t border-border/40 flex flex-wrap items-center justify-between gap-2">
            {eventToEdit ? (
              <button
                type="button"
                onClick={handleDelete}
                disabled={isDeleting || isSaving}
                className="px-3 py-2 bg-rose-500/10 hover:bg-rose-500/20 text-rose-300 border border-rose-500/25 rounded-xl text-xs font-medium flex items-center gap-1.5 transition cursor-pointer"
              >
                <Trash2 size={14} />
                <span>{isDeleting ? 'Eliminazione...' : 'Elimina'}</span>
              </button>
            ) : <div />}

            <div className="flex items-center gap-2">
              <button
                type="button"
                onClick={onClose}
                disabled={isSaving || isDeleting}
                className="px-4 py-2 bg-panel-header/50 hover:bg-panel-hover text-fg-muted hover:text-fg border border-border/60 rounded-xl text-xs font-medium transition cursor-pointer"
              >
                Annulla
              </button>
              <button
                type="submit"
                disabled={isSaving || isDeleting}
                className="px-4 py-2 bg-accent hover:bg-accent-hover text-accent-contrast rounded-xl text-xs font-medium flex items-center gap-1.5 shadow-xs shadow-accent/20 transition cursor-pointer disabled:opacity-50"
              >
                {isSaving ? (
                  <span>Salvataggio...</span>
                ) : (
                  <>
                    <CheckCircle2 size={14} />
                    <span>{eventToEdit ? 'Salva Modifiche' : 'Crea Evento'}</span>
                  </>
                )}
              </button>
            </div>
          </div>
        </form>
        <ConfirmDialog {...dialog} />
      </div>
    </div>
  );
};
