import { Fragment, useCallback, useEffect, useRef, useState } from 'react';
import { FiChevronDown } from 'react-icons/fi';
import { fa, useDismiss } from '../lib/ui';

// The document title in the header; it opens the document menu: the sections of the book
// (the side navigation is hidden in a narrow window), a new document, delete this one.
export default function DocumentMenu({ docInfo, currentPage, section, onSection, onOpenNew, onDelete }) {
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

  const items = [
    { label: 'خواندن', action: () => onSection('reading'), current: section === 'reading' },
    { label: 'واژه‌نامهٔ این کتاب', action: () => onSection('glossary'), current: section === 'glossary' },
    { label: 'باز کردن سند تازه…', action: onOpenNew },
    { label: 'حذف این سند…', action: onDelete, tone: 'text-danger-strong hover:bg-sunken focus:bg-sunken' },
  ];

  const run = (action) => {
    setOpen(false);
    buttonRef.current?.focus();
    action();
  };

  const onMenuKey = (e) => {
    const buttons = itemsRef.current.filter(Boolean);
    const i = buttons.indexOf(document.activeElement);
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      buttons[(i + 1) % buttons.length]?.focus();
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      buttons[(i - 1 + buttons.length) % buttons.length]?.focus();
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
        title="بخش‌های کتاب، سند تازه، حذف"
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
          {items.map(({ label, action, current, tone }, i) => (
            <Fragment key={label}>
              {tone && <div className="border-t border-line-soft my-1.5" role="separator" />}
              <button
                ref={(el) => {
                  itemsRef.current[i] = el;
                }}
                role="menuitem"
                type="button"
                aria-current={current ? 'page' : undefined}
                onClick={() => run(action)}
                className={`text-right min-h-11 px-3 py-1 rounded-lg text-[13.5px] ${tone || (current
                  ? 'bg-accent-soft text-accent font-semibold' : 'text-ink hover:bg-sunken focus:bg-sunken')}`}
              >
                {label}
              </button>
            </Fragment>
          ))}
        </div>
      )}
    </div>
  );
}
