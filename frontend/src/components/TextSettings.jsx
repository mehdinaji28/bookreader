import { useCallback, useEffect, useRef, useState } from 'react';
import { fa, useDismiss } from '../lib/ui';

export const FONTS = [
  { family: 'Vazirmatn', label: 'وزیرمتن' },
  { family: 'Parastoo', label: 'پرستو' },
  { family: 'Estedad', label: 'استعداد' },
  { family: 'Noto Naskh Arabic', label: 'نسخ' },
];

export const WIDTHS = [
  { px: 560, label: 'باریک' },
  { px: 720, label: 'متوسط' },
  { px: 880, label: 'پهن' },
];

export const DEFAULT_TEXT_SETTINGS = { font: 'Vazirmatn', size: 17, leading: 1.95, width: 1 };

// The CSS variables the reading text uses (see .reading-fa / .reading-src in index.css).
export function textSettingsStyle(s) {
  return {
    '--read-fa-font': `'${s.font}'`,
    '--read-size': `${s.size}px`,
    '--read-leading': s.leading,
    '--read-width': `${WIDTHS[s.width]?.px ?? 720}px`,
  };
}

function Slider({ id, label, valueText, ...input }) {
  return (
    <div className="flex flex-col gap-1.5 text-[13px]">
      <span className="flex justify-between">
        <label htmlFor={id}>{label}</label>
        <span className="text-ink-2">{valueText}</span>
      </span>
      <input id={id} type="range" dir="ltr" aria-valuetext={valueText} className="w-full accent-accent" {...input} />
    </div>
  );
}

// The "Aa" button and its dialog: translation font, size, line height, column width.
export default function TextSettings({ settings, onChange }) {
  const [open, setOpen] = useState(false);
  const wrapRef = useRef(null);
  const firstRef = useRef(null);
  const close = useCallback(() => setOpen(false), []);
  useDismiss(wrapRef, open, close);

  useEffect(() => {
    if (open) firstRef.current?.focus();
  }, [open]);

  const set = (patch) => onChange({ ...settings, ...patch });
  const fontIndex = Math.max(0, FONTS.findIndex((f) => f.family === settings.font));

  const onRadioKey = (e) => {
    const step = { ArrowLeft: 1, ArrowDown: 1, ArrowRight: -1, ArrowUp: -1 }[e.key];
    if (!step) return;
    e.preventDefault();
    const next = (fontIndex + step + FONTS.length) % FONTS.length;
    set({ font: FONTS[next].family });
    e.currentTarget.querySelectorAll('[role="radio"]')[next]?.focus();
  };

  return (
    <div ref={wrapRef} className="relative">
      <button
        type="button"
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-label="تنظیمات متن"
        title="فونت، اندازه و فاصلهٔ خط"
        onClick={() => setOpen((o) => !o)}
        className="h-9 px-2.5 rounded-lg border border-line bg-surface text-ink hover:bg-sunken flex items-center gap-0.5"
      >
        <span className="font-latin text-[15px]" aria-hidden="true">A</span>
        <span className="text-[13px]" aria-hidden="true">ا</span>
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="تنظیمات متن"
          className="absolute top-full mt-2 left-0 z-30 w-80 p-4 flex flex-col gap-3.5 bg-surface border border-line-strong rounded-[14px] shadow-pop"
        >
          <div role="radiogroup" aria-label="فونت ترجمه" onKeyDown={onRadioKey} className="grid grid-cols-2 gap-2">
            {FONTS.map((f, i) => {
              const checked = i === fontIndex;
              return (
                <button
                  key={f.family}
                  ref={i === fontIndex ? firstRef : undefined}
                  type="button"
                  role="radio"
                  aria-checked={checked}
                  tabIndex={checked ? 0 : -1}
                  onClick={() => set({ font: f.family })}
                  style={{ fontFamily: `'${f.family}'` }}
                  className={`h-12 rounded-[10px] text-[15px] text-ink ${
                    checked ? 'border-2 border-accent bg-accent-soft' : 'border border-line'
                  }`}
                >
                  {f.label}
                </button>
              );
            })}
          </div>
          <Slider
            id="read-size"
            label="اندازهٔ متن"
            valueText={`${fa(settings.size)} پیکسل`}
            min={14}
            max={22}
            step={1}
            value={settings.size}
            onChange={(e) => set({ size: Number(e.target.value) })}
          />
          <Slider
            id="read-leading"
            label="فاصلهٔ خط"
            valueText={settings.leading.toLocaleString('fa-IR', { minimumFractionDigits: 2 })}
            min={1.6}
            max={2.4}
            step={0.05}
            value={settings.leading}
            onChange={(e) => set({ leading: Number(e.target.value) })}
          />
          <Slider
            id="read-width"
            label="پهنای ستون"
            valueText={WIDTHS[settings.width]?.label}
            min={0}
            max={WIDTHS.length - 1}
            step={1}
            value={settings.width}
            onChange={(e) => set({ width: Number(e.target.value) })}
          />
          <button
            type="button"
            onClick={() => onChange(DEFAULT_TEXT_SETTINGS)}
            className="self-start h-8 px-1 text-[12.5px] text-accent font-semibold"
          >
            بازگشت به پیش‌فرض
          </button>
        </div>
      )}
    </div>
  );
}
