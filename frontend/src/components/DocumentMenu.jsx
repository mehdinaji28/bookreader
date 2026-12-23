import { useCallback, useEffect, useRef, useState } from 'react';
import { FiChevronDown } from 'react-icons/fi';
import { fa, useDismiss } from '../lib/ui';

// The document title in the header; it opens the document menu
// (open a new document, delete this one). Recent documents come with `library`.
export default function DocumentMenu({ docInfo, currentPage, onOpenNew, onDelete }) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef(null);
  const buttonRef = useRef(null);
  const itemsRef = useRef([]);

  const close = useCallback(() => setOpen(false), []);
  useDismiss(wrapRef, open, close);

  // keyboard focus moves to the first item when the menu opens
  useEffect(() => {
    if (open) itemsRef.current[0]?.focus();
  }, [open]);

  const run = (action) => {
    setOpen(false);
    buttonRef.current?.focus();
    action();
  };

  const onMenuKey = (e) => {
    const items = itemsRef.current.filter(Boolean);
    const i = items.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      items[(i + 1) % items.length]?.focus();
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      items[(i - 1 + items.length) % items.length]?.focus();
    } else if (e.key === 'Escape') {
      buttonRef.current?.focus();
    } else if (e.key === 'Tab') {
      setOpen(false);
    }
  };

  return (
    <div ref={wrapRef} className="relative min-w-0">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        title="سند تازه، حذف"
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' && !open) {
            e.preventDefault();
            setOpen(true);
          }
        }}
        className="flex items-center gap-2 min-h-11 px-2.5 py-1 rounded-[10px] hover:bg-sunken text-right min-w-0"
      >
        <span className="flex flex-col min-w-0">
          <span dir="auto" className="text-sm font-bold text-ink truncate max-w-64">
            {docInfo.filename}
          </span>
          <span className="text-[12.5px] text-muted">
            صفحهٔ {fa(currentPage)} از {fa(docInfo.total_pages)}
          </span>
        </span>
        <FiChevronDown size={14} className="text-muted shrink-0" aria-hidden="true" />
      </button>

      {open && (
        <div
          role="menu"
          aria-label="سند"
          onKeyDown={onMenuKey}
          className="absolute top-full mt-2 right-0 z-30 w-64 flex flex-col bg-surface border border-line-strong rounded-[14px] shadow-pop p-1.5"
        >
          <button
            ref={(el) => {
              itemsRef.current[0] = el;
            }}
            role="menuitem"
            type="button"
            onClick={() => run(onOpenNew)}
            className="text-right h-10 px-3 rounded-lg text-[13.5px] font-semibold text-ink hover:bg-sunken focus:bg-sunken"
          >
            باز کردن سند تازه…
          </button>
          <div className="border-t border-line-soft my-1.5" role="separator" />
          <button
            ref={(el) => {
              itemsRef.current[1] = el;
            }}
            role="menuitem"
            type="button"
            onClick={() => run(onDelete)}
            className="text-right h-10 px-3 rounded-lg text-[13px] text-danger-strong hover:bg-sunken focus:bg-sunken"
          >
            حذف این سند…
          </button>
        </div>
      )}
    </div>
  );
}
