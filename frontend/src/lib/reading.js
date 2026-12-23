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
