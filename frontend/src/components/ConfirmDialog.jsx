import { useEffect, useId, useRef } from 'react';

// An in-app confirmation (instead of the browser's window.confirm).
// Focus starts on Cancel, so Enter never deletes by accident; Esc cancels.
// `busy` locks the dialog while its request runs; `error` shows why it failed.
// `safe` is for a confirmation that destroys nothing; `other` adds a second choice.
export default function ConfirmDialog({
  open, title, body, confirmLabel, onConfirm, onCancel, busy = false, error, safe = false, other,
}) {
  const dialogRef = useRef(null);
  const cancelRef = useRef(null);
  const titleId = useId();
  const bodyId = useId();

  useEffect(() => {
    if (!open) return undefined;
    const previous = document.activeElement;
    return () => previous?.focus?.();
  }, [open]);

  // Disabled buttons cannot hold focus, so the dialog itself keeps it while busy.
  useEffect(() => {
    if (open) (busy ? dialogRef : cancelRef).current?.focus();
  }, [open, busy]);

  if (!open) return null;

  const onKeyDown = (e) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      if (!busy) onCancel();
    } else if (e.key === 'Tab') {
      // keep focus inside the dialog
      e.preventDefault();
      const buttons = [...dialogRef.current.querySelectorAll('button:enabled')];
      const i = buttons.indexOf(document.activeElement);
      const next = e.shiftKey ? (i <= 0 ? buttons.length - 1 : i - 1) : (i + 1) % buttons.length;
      buttons[next]?.focus();
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-ink/30 p-4"
      onMouseDown={(e) => e.target === e.currentTarget && !busy && onCancel()}
    >
      <div
        ref={dialogRef}
        tabIndex={-1}
        aria-busy={busy}
        role="alertdialog"
        aria-modal="true"
        aria-labelledby={titleId}
        aria-describedby={bodyId}
        onKeyDown={onKeyDown}
        className="w-full max-w-sm p-5 rounded-[14px] bg-surface border border-line-strong shadow-pop flex flex-col gap-2.5"
      >
        <strong id={titleId} dir="auto" className="text-[15px] text-ink">
          {title}
        </strong>
        <span id={bodyId} className="text-[13px] leading-[1.9] text-ink-2">
          {body}
        </span>
        {error && (
          <span role="alert" className="text-[13px] leading-[1.9] text-danger-ink" dir="auto">
            {error}
          </span>
        )}
        <div className="flex flex-wrap gap-2 mt-1">
          <button
            type="button"
            disabled={busy}
            onClick={onConfirm}
            className={`h-10 px-4 rounded-[10px] text-on-accent text-[13px] font-semibold disabled:opacity-40 ${
              safe ? 'bg-accent' : 'bg-danger-strong dark:text-page'
            }`}
          >
            {confirmLabel}
          </button>
          {other && (
            <button
              type="button"
              disabled={busy}
              onClick={other.onClick}
              className="h-10 px-4 rounded-[10px] border border-field bg-surface text-danger-strong text-[13px] disabled:opacity-40"
            >
              {other.label}
            </button>
          )}
          <button
            ref={cancelRef}
            type="button"
            disabled={busy}
            onClick={onCancel}
            className="h-10 px-4 rounded-[10px] border border-field bg-surface text-ink text-[13px] disabled:opacity-40"
          >
            انصراف
          </button>
        </div>
      </div>
    </div>
  );
}
