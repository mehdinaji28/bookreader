import { FiArrowLeft, FiBookOpen, FiMoon, FiSun } from 'react-icons/fi';
import DocumentMenu from './DocumentMenu';
import ModelMenu from './ModelMenu';

export default function AppHeader({
  docInfo,
  currentPage,
  section,
  onSection,
  subject,
  onSubjectError,
  onLibrary,
  onOpenNew,
  onDelete,
  languages,
  targetLang,
  onLangChange,
  modelMenu,
  dark,
  onToggleDark,
}) {
  return (
    <header className="flex flex-wrap items-center justify-between gap-4 px-5 py-2.5 border-b border-line bg-bar">
      <div className="flex items-center gap-2.5 min-w-0">
        <div className="w-9 h-9 rounded-[10px] bg-accent flex items-center justify-center shrink-0">
          <FiBookOpen size={20} className="text-on-accent" aria-hidden="true" />
        </div>
        {docInfo ? (
          <DocumentMenu
            docInfo={docInfo}
            currentPage={currentPage}
            section={section}
            onSection={onSection}
            subject={subject}
            onSubjectError={onSubjectError}
            onOpenNew={onOpenNew}
            onDelete={onDelete}
          />
        ) : (
          <span className="text-[15px] font-bold">مترجم آفلاین</span>
        )}
      </div>

      {docInfo && (
        <button type="button" className="text-sm text-accent font-bold px-3 py-2 rounded-lg hover:bg-sunken"
          id="return-library" onClick={onLibrary}>کتابخانه</button>
      )}

      <div className="flex items-center gap-1 p-1 rounded-full bg-surface border border-line">
        {/* The backend detects the book's language itself; only the target is chosen */}
        <span className="px-3.5 h-9 flex items-center text-[13px] text-ink-2">زبان کتاب</span>
        <FiArrowLeft size={15} className="text-ink-2" aria-hidden="true" />
        <label className="sr-only" htmlFor="target-lang">
          زبان مقصد
        </label>
        <select
          id="target-lang"
          value={targetLang}
          onChange={(e) => onLangChange(e.target.value)}
          className="h-9 px-4 rounded-full text-[13px] font-semibold text-accent bg-accent-soft border-0 cursor-pointer appearance-none text-center"
        >
          {Object.entries(languages).map(([code, info]) => (
            <option key={code} value={code} className="bg-surface text-ink">
              {info.name}
            </option>
          ))}
        </select>
      </div>

      <div className="flex items-center gap-2">
        {docInfo && <ModelMenu {...modelMenu} />}
        <button
          type="button"
          onClick={onToggleDark}
          aria-label={dark ? 'حالت روشن' : 'حالت تیره'}
          title={dark ? 'حالت روشن' : 'حالت تیره'}
          className="w-10 h-10 rounded-[10px] flex items-center justify-center text-ink-2 hover:bg-sunken"
        >
          {dark ? <FiSun size={18} aria-hidden="true" /> : <FiMoon size={18} aria-hidden="true" />}
        </button>
      </div>
    </header>
  );
}
