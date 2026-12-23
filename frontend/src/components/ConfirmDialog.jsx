import { useEffect, useId, useRef } from 'react';

// An in-app confirmation (instead of the browser's window.confirm).
// Focus starts on Cancel, so Enter never deletes by accident; Esc cancels.
export default function ConfirmDialog({ open, title, body, confirmLabel, onConfirm, onCancel }) {
  const cancelRef = useRef(null);
  const confirmRef = useRef(null);
  const titleId = useId();
  const bodyId = useId();

  useEffect(() => {
    if (!open) return undefined;
    const previous = document.activeElement;
    cancelRef.current?.focus();
    return () => previous?.focus?.();
  }, [open]);

  if (!open) return null;

  const onKeyDown = (e) => {
    if (e.key === 'Escape') {
      e.stopPropagation();
      onCancel();
    } else if (e.key === 'Tab') {
      // keep focus inside the dialog (two buttons)
      e.preventDefault();
      const next = document.activeElement === cancelRef.current ? confirmRef : cancelRef;
      next.current?.focus();
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-ink/30 p-4"
      onMouseDown={(e) => e.target === e.currentTarget && onCancel()}
    >
      <div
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
        <div className="flex gap-2 mt-1">
          <button
            ref={confirmRef}
            type="button"
            onClick={onConfirm}
            className="h-10 px-4 rounded-[10px] bg-danger-strong text-on-accent text-[13px] font-semibold dark:text-page"
          >
            {confirmLabel}
          </button>
          <button
            ref={cancelRef}
            type="button"
            onClick={onCancel}
            className="h-10 px-4 rounded-[10px] border border-field bg-surface text-ink text-[13px]"
          >
            انصراف
          </button>
        </div>
      </div>
    </div>
  );
}
