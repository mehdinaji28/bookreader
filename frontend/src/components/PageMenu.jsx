import { useCallback, useEffect, useRef, useState } from 'react';
import { FiMoreHorizontal } from 'react-icons/fi';
import { useDismiss } from '../lib/ui';

// The "⋯" menu with the less common actions on the whole page.
// An unavailable action stays reachable by keyboard, and `note` says why it is grey.
// items: [{ label, hint, icon, disabled, separated, onSelect }]
export default function PageMenu({ items, note }) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef(null);
  const buttonRef = useRef(null);
  const menuRef = useRef(null);
  const close = useCallback(() => setOpen(false), []);
  useDismiss(wrapRef, open, close);

  const entries = () => [...menuRef.current.querySelectorAll('[role="menuitem"]')];
  useEffect(() => {
    if (open) entries()[0].focus();
  }, [open]);

  const onKeyDown = (e) => {
    const step = { ArrowDown: 1, ArrowUp: -1 }[e.key];
    if (step) {
      e.preventDefault();
      const all = entries();
      all[(all.indexOf(document.activeElement) + step + all.length) % all.length].focus();
    } else if (e.key === 'Escape') {
      buttonRef.current.focus(); // useDismiss closes the menu
    } else if (e.key === 'Tab') {
      setOpen(false);
    }
  };

  return (
    <div ref={wrapRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        aria-label="کارهای صفحه"
        title="کارهای صفحه"
        onClick={() => setOpen((o) => !o)}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' && !open) {
            e.preventDefault();
            setOpen(true);
          }
        }}
        className="size-9 grid place-items-center rounded-lg border border-line bg-surface text-ink-2 hover:bg-sunken"
      >
        <FiMoreHorizontal size={18} aria-hidden="true" />
      </button>
      {open && (
        <div
          ref={menuRef}
          role="menu"
          aria-label="کارهای صفحه"
          onKeyDown={onKeyDown}
          className="absolute top-full mt-2 left-0 z-30 w-[270px] p-1.5 flex flex-col bg-surface border border-line-strong rounded-[14px] shadow-pop"
        >
          {items.map(({ label, hint, icon: Icon, disabled, separated, onSelect }) => (
            <div key={label} role="none" className={separated ? 'border-t border-line-soft mt-1.5 pt-1.5' : ''}>
              <button
                type="button"
                role="menuitem"
                aria-disabled={disabled}
                onClick={() => {
                  if (disabled) return;
                  setOpen(false);
                  buttonRef.current.focus();
                  onSelect();
                }}
                className="w-full min-h-[42px] px-3 py-1 flex items-center gap-2.5 rounded-lg text-right text-[13.5px] text-ink hover:bg-sunken focus:bg-sunken aria-disabled:opacity-50"
              >
                <Icon size={16} className="shrink-0 text-ink-2" aria-hidden="true" />
                <span>
                  {label}
                  {hint && <small className="block text-[12px] text-muted">{hint}</small>}
                </span>
              </button>
            </div>
          ))}
          {note && <small className="px-3 pt-1 pb-2 text-[12px] leading-[1.7] text-muted">{note}</small>}
        </div>
      )}
    </div>
  );
}
