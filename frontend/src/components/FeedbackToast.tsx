import React from 'react';
import { AlertCircle, Check } from 'lucide-react';
import type { Feedback } from '../hooks/useFeedback';
import { navigate } from '../hooks/useRoute';
import { formatRoute, isPlainClick } from '../utils/route';

const ToastLink: React.FC<{ link: NonNullable<Feedback['link']> }> = ({ link }) => (
  <a
    href={formatRoute(link.route)}
    onClick={(e) => {
      if (!isPlainClick(e)) return;
      e.preventDefault();
      navigate(link.route);
    }}
    className="shrink-0 inline-flex items-center min-h-10 -my-1 font-semibold underline underline-offset-2"
  >
    {link.label}
  </a>
);

export const FeedbackToast: React.FC<{ feedback: Feedback | null }> = ({ feedback }) =>
  feedback && (
    // Gli errori si annunciano subito, le conferme quando il lettore di schermo ha finito
    <div
      role={feedback.type === 'success' ? 'status' : 'alert'}
      className={`absolute top-14 right-4 z-50 px-3 py-1.5 rounded-xl text-xs font-medium flex items-center gap-1.5 shadow-lg animate-in fade-in duration-200 max-w-[90vw] sm:max-w-sm ${
        feedback.type === 'success'
          ? 'bg-emerald-950/90 text-emerald-300 border border-emerald-800'
          : 'bg-rose-950/90 text-rose-300 border border-rose-800'
      }`}
    >
      {feedback.type === 'success' ? <Check size={14} className="shrink-0" /> : <AlertCircle size={14} className="shrink-0" />}
      {/* Va a capo: l'aiuto dei comandi e un avviso lungo si devono leggere interi */}
      <span className="min-w-0 [overflow-wrap:anywhere]">{feedback.text}</span>
      {feedback.link && <ToastLink link={feedback.link} />}
    </div>
  );
