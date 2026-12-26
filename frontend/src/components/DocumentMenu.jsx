import { Fragment, useEffect, useEffectEvent, useRef, useState } from 'react';
import { FiChevronDown, FiChevronLeft } from 'react-icons/fi';
import { fa, useDismiss } from '../lib/ui';
import SubjectList from './SubjectList';

// The document title in the header; it opens the document menu: the sections of the book
// (the side navigation is hidden in a narrow window), its subject, a new document, delete this one.
export default function DocumentMenu({
  docInfo, currentPage, section, onSection, subject, onSubjectError, onOpenNew, onDelete,
}) {
  const [view, setView] = useState(''); // '' (closed) | 'main' | 'subject'
  const open = view !== '';
  const wrapRef = useRef(null);
  const buttonRef = useRef(null);
  const menuRef = useRef(null);
  const cameBack = useRef(false);

  const show = (next) => {
    cameBack.current = view === 'subject' && next === 'main';
    setView(next);
    if (view === 'subject') subject.settle();
    if (next && !subject.list.length) subject.load();
  };
  useDismiss(wrapRef, open, () => show(''));

  // Keyboard focus moves into each view: to its first item, to the chosen subject, or
  // back to the row that opened the subjects.
  useEffect(() => {
    const at = view === 'subject' ? '[aria-checked=true]' : cameBack.current ? '[aria-haspopup]' : '[role=menuitem]';
    (menuRef.current?.querySelector(at) ?? menuRef.current?.querySelector('[role=menuitem]'))?.focus();
  }, [view]);

  // A save that fails while its list is not on the screen is reported in the error bar.
  const unseen = subject.status === 'error' && view !== 'subject';
  const report = useEffectEvent(() => onSubjectError(subject.message));
  useEffect(() => {
    if (unseen) report();
  }, [unseen]);

  const items = [
    { label: 'خواندن', action: () => onSection('reading'), current: section === 'reading' },
    { label: 'واژه‌نامهٔ این کتاب', action: () => onSection('glossary'), current: section === 'glossary' },
    { label: 'موضوع کتاب', value: subject.saved ? subject.name : 'نامشخص' },
    { label: 'باز کردن سند تازه…', action: onOpenNew },
    { label: 'حذف این سند…', action: onDelete, tone: 'text-danger-strong hover:bg-sunken focus:bg-sunken' },
  ];

  const run = (action) => {
    show('');
    buttonRef.current?.focus();
    action();
  };

  const onMenuKey = (e) => {
    const buttons = Array.from(menuRef.current.querySelectorAll('button'));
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
      show('');
    } else if (e.key === 'ArrowLeft' && document.activeElement.ariaHasPopup) {
      // The button goes away before the page shortcuts look where the key was pressed.
      e.preventDefault();
      show('subject');
    } else if (e.key === 'ArrowRight' && view === 'subject') {
      e.preventDefault();
      show('main');
    }
  };

  return (
    <div ref={wrapRef} className="relative min-w-0">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="menu"
        aria-expanded={open}
        title="بخش‌های کتاب، موضوع، سند تازه، حذف"
        onClick={() => show(open ? '' : 'main')}
        onKeyDown={(e) => {
          if (e.key === 'ArrowDown' && !open) {
            e.preventDefault();
            show('main');
          }
        }}
        className="flex items-center gap-2 min-h-11 px-2.5 py-1 rounded-[10px] hover:bg-sunken text-right min-w-0"
      >
        <span className="flex flex-col min-w-0">
          <span dir="auto" className="text-sm font-bold text-ink truncate max-w-64">
            {docInfo.filename}
          </span>
          <span className="text-[12.5px] text-muted">
            صفحهٔ {fa(currentPage)} از {fa(docInfo.total_pages)}{subject.name && ' · ' + subject.name}
          </span>
        </span>
        <FiChevronDown size={14} className="text-muted shrink-0" aria-hidden="true" />
      </button>

      {open && (
        <div
          ref={menuRef}
          role="menu"
          aria-label={view === 'subject' ? 'موضوع کتاب' : 'سند'}
          onKeyDown={onMenuKey}
          className="absolute top-full mt-2 right-0 z-30 w-75 max-w-[calc(100vw-76px)] max-h-[calc(100dvh-76px)] overflow-auto flex flex-col bg-surface border border-line-strong rounded-[14px] shadow-pop p-1.5"
        >
          {view === 'subject' && <SubjectList subject={subject} onBack={() => show('main')} />}
          {view === 'main' && items.map(({ label, action, value, current, tone }) => (
            <Fragment key={label}>
              {tone && <div className="shrink-0 border-t border-line-soft my-1.5" role="separator" />}
              <button
                role="menuitem"
                type="button"
                aria-current={current ? 'page' : undefined}
                aria-haspopup={value === undefined ? undefined : 'menu'}
                onClick={() => (value === undefined ? run(action) : show('subject'))}
                className={`flex items-center gap-2.5 shrink-0 text-right min-h-11 px-3 py-1 rounded-lg text-[13.5px] ${tone || (current
                  ? 'bg-accent-soft text-accent font-semibold' : 'text-ink hover:bg-sunken focus:bg-sunken')}`}
              >
                {label}
                {value !== undefined && <>
                  <span className="ms-auto text-[12.5px] text-muted whitespace-nowrap">{value}</span>
                  <FiChevronLeft size={14} className="text-muted" aria-hidden="true" />
                </>}
              </button>
            </Fragment>
          ))}
        </div>
      )}
    </div>
  );
}
