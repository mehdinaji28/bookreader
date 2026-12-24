import { useRef } from 'react';
import ReactMarkdown from 'react-markdown';
import { FiX } from 'react-icons/fi';
import { useDismiss } from '../lib/ui';

export default function QuickLook({ lookup, onClose, onContinue, onRetry }) {
  const ref = useRef(null);
  useDismiss(ref, true, onClose);
  const { rect, text, answer, error } = lookup;
  const above = rect.bottom + 300 > window.innerHeight && rect.top > 300;
  return (
    <div ref={ref} role="dialog" aria-label="نگاه سریع"
      className="fixed z-40 w-[360px] max-w-[calc(100vw-24px)] max-h-[min(360px,80dvh)] flex flex-col rounded-[14px] bg-surface border border-line-strong shadow-pop select-text"
      style={{
        left: `clamp(12px, ${rect.left}px, 100vw - 372px)`,
        ...(above ? { bottom: window.innerHeight - rect.top + 8 }
          : { top: Math.max(12, Math.min(rect.bottom + 8, window.innerHeight - 372)) }),
      }}>
      <div className="flex items-center justify-between border-b border-line px-2 pt-1">
        <div role="tablist" aria-label="نگاه سریع">
          <button type="button" role="tab" aria-selected="true"
            className="h-10 px-2.5 text-[13px] font-semibold text-accent border-b-2 border-accent">در این متن</button>
        </div>
        <button type="button" onClick={onClose} aria-label="بستن نگاه سریع"
          className="size-8 grid place-items-center rounded-lg hover:bg-sunken"><FiX /></button>
      </div>
      <div className="p-4 overflow-auto text-sm leading-[1.9] wrap-anywhere" aria-live="polite">
        <p dir="auto" className="line-clamp-2 mb-2 text-muted">{text}</p>
        {error ? (
          <div role="alert" className="text-danger">
            {error}
            <button type="button" className="block underline" onClick={onRetry}>دوباره امتحان کن</button>
          </div>
        ) : answer ? <ReactMarkdown disallowedElements={['img']}>{answer}</ReactMarkdown> : (
          <div aria-label="در حال آماده شدن پاسخ" className="space-y-2 animate-pulse-soft">
            <div className="h-3 rounded bg-sunken" /><div className="h-3 rounded bg-sunken w-2/3" />
          </div>
        )}
      </div>
      <button type="button" onClick={onContinue}
        className="m-3 mt-0 self-start rounded-lg bg-accent-soft text-accent font-semibold text-[13px] px-3 py-2">
        ادامه در گفتگو
      </button>
    </div>
  );
}
