import { useCallback, useEffect, useEffectEvent, useId, useRef, useState } from 'react';
import { FiChevronDown } from 'react-icons/fi';
import { useDismiss } from '../lib/ui';
import { getLoadedModels } from '../services/api';

// The model chip in the header and its list of installed models.
// status: 'ready' | 'missing' | 'preparing' | 'offline' | 'loading'
const STATUS = {
  ready: { dot: 'bg-dot-ok', label: 'آماده' },
  preparing: { dot: 'bg-dot-wait animate-pulse-soft', label: 'در حال بارگذاری در حافظه…' },
  missing: { dot: 'bg-dot-bad', label: 'نصب نیست' },
  offline: { dot: 'bg-dot-bad', label: 'Ollama در دسترس نیست' },
  loading: { dot: 'bg-line-strong', label: 'در حال خواندن فهرست…' },
};

export default function ModelMenu({ models, defaultModel, selectedModel, status, onSelect, onError }) {
  const [open, setOpen] = useState(false);
  const [loaded, setLoaded] = useState([]); // models in memory, asked while the menu is open
  const [active, setActive] = useState(0);
  const wrapRef = useRef(null);
  const buttonRef = useRef(null);
  const listRef = useRef(null);
  const listId = useId();

  // keyboard focus moves into the list when it opens
  useEffect(() => {
    if (open) listRef.current?.focus();
  }, [open]);

  // Ollama unloads a model by itself, so ask each time the menu opens, and again
  // when a load ends while it is open.
  const report = useEffectEvent(onError);
  useEffect(() => {
    if (!open) return undefined;
    const controller = new AbortController();
    getLoadedModels(controller.signal)
      .then((names) => {
        if (!controller.signal.aborted) setLoaded(names);
      })
      .catch((err) => {
        if (!controller.signal.aborted) report(err);
      });
    return () => {
      controller.abort();
      setLoaded([]);
    };
  }, [open, status]);

  const close = useCallback(() => setOpen(false), []);
  useDismiss(wrapRef, open, close);

  const bad = status === 'missing' || status === 'offline';
  const { dot, label } = STATUS[status] || STATUS.ready;

  const openMenu = () => {
    const i = models.indexOf(selectedModel);
    setActive(i >= 0 ? i : 0);
    setOpen(true);
  };

  const choose = (name) => {
    onSelect(name);
    setOpen(false);
    buttonRef.current?.focus();
  };

  const onButtonKey = (e) => {
    if (['ArrowDown', 'ArrowUp', 'Enter', ' '].includes(e.key) && !open) {
      e.preventDefault();
      openMenu();
    }
  };

  const onListKey = (e) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setActive((i) => Math.min(models.length - 1, i + 1));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActive((i) => Math.max(0, i - 1));
    } else if (e.key === 'Home') {
      e.preventDefault();
      setActive(0);
    } else if (e.key === 'End') {
      e.preventDefault();
      setActive(models.length - 1);
    } else if ((e.key === 'Enter' || e.key === ' ') && models[active]) {
      e.preventDefault();
      choose(models[active]);
    } else if (e.key === 'Escape') {
      buttonRef.current?.focus();
    } else if (e.key === 'Tab') {
      setOpen(false);
    }
  };

  return (
    <div ref={wrapRef} className="relative">
      <button
        ref={buttonRef}
        type="button"
        aria-haspopup="listbox"
        aria-expanded={open}
        aria-controls={open ? listId : undefined}
        title="انتخاب مدل"
        onClick={() => (open ? setOpen(false) : openMenu())}
        onKeyDown={onButtonKey}
        className={`flex items-center gap-2 h-10 px-3 rounded-[10px] border text-[12.5px] ${
          bad ? 'border-danger-line bg-danger-soft text-danger' : 'border-line bg-surface text-ink'
        }`}
      >
        <span className={`w-2 h-2 rounded-full ${dot}`} aria-hidden="true" />
        <span dir="ltr" className="font-mono text-xs">
          {selectedModel || '—'}
        </span>
        <span className={bad ? '' : 'text-muted'}>{label}</span>
        <FiChevronDown size={14} className="text-muted" aria-hidden="true" />
      </button>

      {open && (
        <div className="absolute top-full mt-2 left-0 z-30 w-80 max-sm:fixed max-sm:inset-x-3 max-sm:top-1/2 max-sm:-translate-y-1/2 max-sm:w-auto max-h-[85dvh] overflow-auto bg-surface border border-line-strong rounded-[14px] shadow-pop p-1.5">
          {models.length > 0 ? (
            <ul
              id={listId}
              role="listbox"
              aria-label="مدل‌های نصب‌شده"
              tabIndex={-1}
              aria-activedescendant={`${listId}-${active}`}
              onKeyDown={onListKey}
              ref={listRef}
              className="outline-none max-h-72 overflow-auto"
            >
              {models.map((name, i) => {
                const selected = name === selectedModel;
                return (
                  <li
                    key={name}
                    id={`${listId}-${i}`}
                    role="option"
                    aria-selected={selected}
                    onClick={() => choose(name)}
                    onMouseEnter={() => setActive(i)}
                    className={`flex items-center justify-between gap-2 px-3 py-2.5 rounded-[10px] cursor-pointer ${
                      selected ? 'bg-accent-soft' : i === active ? 'bg-sunken' : ''
                    } ${i === active ? 'ring-1 ring-line-strong' : ''}`}
                  >
                    <span dir="ltr" className="font-mono text-[12.5px] text-ink">
                      {name}
                    </span>
                    <span className={`text-[12.5px] ${selected ? 'text-accent-strong' : 'text-muted'}`}>
                      {name === defaultModel ? 'پیش‌فرض' : 'نصب‌شده'}
                      {loaded.includes(name) && ' · در حافظه'}
                    </span>
                  </li>
                );
              })}
            </ul>
          ) : (
            <p className="px-3 py-2.5 text-[13px] text-ink-2">هیچ مدلی نصب نیست.</p>
          )}
          <div className="border-t border-line-soft mt-1.5 px-3 pt-2.5 pb-1.5 text-[12.5px] leading-[1.8] text-ink-2">
            مدل دیگری می‌خواهید؟ در PowerShell:{' '}
            <code dir="ltr" className="font-mono bg-sunken px-1.5 py-px rounded">
              ollama pull &lt;نام&gt;
            </code>
          </div>
        </div>
      )}
    </div>
  );
}
