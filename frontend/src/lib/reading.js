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

export const DEFAULT_TEXT_SETTINGS = { font: 'Vazirmatn', size: 12, leading: 1.95, width: 1, version: 2 };

// Earlier versions persisted the default even when the menu was never opened.
export function migrateTextSettings(saved) {
  if (saved.version === 2) return saved;
  const oldDefault = saved.size === 17 && saved.font === 'Vazirmatn' &&
    saved.leading === 1.95 && saved.width === 1;
  return oldDefault ? DEFAULT_TEXT_SETTINGS : { ...saved, version: 2 };
}

// The CSS variables the reading text uses (see .reading-fa / .reading-src in index.css).
export function textSettingsStyle(s) {
  return {
    '--read-fa-font': `'${s.font}'`,
    '--read-size': `${s.size}px`,
    '--read-leading': s.leading,
    '--read-width': `${WIDTHS[s.width]?.px ?? 720}px`,
  };
}
