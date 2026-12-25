import { FiBarChart2, FiBook, FiBookOpen, FiSliders, FiType } from 'react-icons/fi';

// The app's sections. "library" and "reading" exist today; each later idea turns
// its item on (glossary, translation-eval for the lab, settings).
const ITEMS = [
  { id: 'library', label: 'کتابخانه', Icon: FiBook, ready: true },
  { id: 'reading', label: 'خواندن', Icon: FiBookOpen, ready: true },
  { id: 'glossary', label: 'واژه‌نامه', Icon: FiType },
  { id: 'lab', label: 'آزمایشگاه', Icon: FiBarChart2 },
  { id: 'settings', label: 'تنظیمات', Icon: FiSliders, bottom: true },
];

function NavItem({ item, current, onClick }) {
  const { label, Icon, ready } = item;
  const base =
    'w-16 min-h-[58px] rounded-xl border flex flex-col items-center justify-center gap-1 text-xs';
  if (!ready) {
    return (
      <button
        type="button"
        aria-disabled="true"
        title={`${label}: به‌زودی`}
        onClick={(e) => e.preventDefault()}
        className={`${base} border-transparent text-muted`}
      >
        <Icon size={20} aria-hidden="true" />
        {label}
        <span className="sr-only">(به‌زودی)</span>
      </button>
    );
  }
  return (
    <button
      type="button"
      aria-current={current ? 'page' : undefined}
      title={label}
      onClick={onClick}
      className={`${base} ${
        current ? 'bg-surface border-line text-ink font-semibold' : 'border-transparent text-ink-2 hover:bg-surface'
      }`}
    >
      <Icon size={20} className={current ? 'text-accent' : ''} aria-hidden="true" />
      {label}
    </button>
  );
}

export default function SideNav({ current = 'reading', onLibrary }) {
  return (
    <nav
      aria-label="بخش‌های برنامه"
      className="w-20 shrink-0 bg-sunken border-l border-line flex flex-col items-center gap-1.5 py-3 max-[1000px]:hidden"
    >
      {ITEMS.filter((i) => !i.bottom).map((item) => (
        <NavItem key={item.id} item={item} current={item.id === current}
          onClick={item.id === 'library' ? onLibrary : undefined} />
      ))}
      <span className="flex-1" />
      {ITEMS.filter((i) => i.bottom).map((item) => (
        <NavItem key={item.id} item={item} current={item.id === current} />
      ))}
    </nav>
  );
}
