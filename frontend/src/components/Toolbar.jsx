import { useRef } from 'react';
import { FiUpload, FiMoon, FiSun, FiGlobe, FiCpu } from 'react-icons/fi';

export default function Toolbar({
  onFileSelect,
  models,
  selectedModel,
  onModelChange,
  languages,
  selectedLang,
  onLangChange,
  dark,
  onToggleDark
}) {
  const inputRef = useRef(null);

  return (
    <header className="flex flex-wrap items-center justify-between px-5 py-2.5 bg-white dark:bg-gray-800 border-b border-gray-200 dark:border-gray-700 shadow-sm gap-3">
      {/* لوگو و نام برنامه */}
      <div className="flex items-center gap-2.5">
        <span className="text-2xl">🌐</span>
        <div>
          <h1 className="text-base font-bold text-gray-800 dark:text-white leading-tight">
            مترجم هوشمند آفلاین
          </h1>
          <p className="text-[11px] text-gray-500 dark:text-gray-400">
            ترجمه کتاب، PDF و اسناد با هوش مصنوعی محلی
          </p>
        </div>
      </div>

      {/* کنترل‌ها */}
      <div className="flex items-center flex-wrap gap-2.5">
        {/* انتخاب زبان مقصد */}
        <div className="flex items-center gap-1.5 bg-gray-50 dark:bg-gray-700/60 px-2 py-1 rounded-lg border border-gray-200 dark:border-gray-600">
          <FiGlobe className="text-blue-500" size={15} />
          <span className="text-xs text-gray-500 dark:text-gray-400">زبان مقصد:</span>
          <select
            value={selectedLang}
            onChange={(e) => onLangChange(e.target.value)}
            className="text-xs bg-transparent text-gray-800 dark:text-gray-200 font-medium focus:outline-none cursor-pointer"
          >
            {Object.entries(languages).map(([code, info]) => (
              <option key={code} value={code} className="dark:bg-gray-800 text-gray-800 dark:text-gray-200">
                {info.name}
              </option>
            ))}
          </select>
        </div>

        {/* انتخاب مدل هوش مصنوعی */}
        <div className="flex items-center gap-1.5 bg-gray-50 dark:bg-gray-700/60 px-2 py-1 rounded-lg border border-gray-200 dark:border-gray-600">
          <FiCpu className="text-purple-500" size={15} />
          <span className="text-xs text-gray-500 dark:text-gray-400">مدل:</span>
          <select
            value={selectedModel}
            onChange={(e) => onModelChange(e.target.value)}
            className="text-xs bg-transparent text-gray-800 dark:text-gray-200 font-medium focus:outline-none cursor-pointer"
          >
            {models.map((m) => (
              <option key={m} value={m} className="dark:bg-gray-800 text-gray-800 dark:text-gray-200">
                {m}
              </option>
            ))}
            {selectedModel && !models.includes(selectedModel) && (
              <option value={selectedModel} className="dark:bg-gray-800 text-gray-800 dark:text-gray-200">
                {selectedModel} (نصب نیست)
              </option>
            )}
          </select>
        </div>

        {/* دکمه آپلود فایل */}
        <input
          ref={inputRef}
          type="file"
          accept=".pdf,.docx,.epub"
          className="hidden"
          onChange={(e) => {
            if (e.target.files[0]) onFileSelect(e.target.files[0]);
          }}
        />
        <button
          onClick={() => inputRef.current?.click()}
          className="flex items-center gap-1.5 px-3.5 py-1.5 text-xs font-semibold text-white bg-blue-600 hover:bg-blue-700 rounded-lg shadow-sm transition-all"
        >
          <FiUpload size={14} />
          باز کردن سند
        </button>

        {/* دکمه تم تاریک/روشن */}
        <button
          onClick={onToggleDark}
          className="p-2 rounded-lg hover:bg-gray-100 dark:hover:bg-gray-700 text-gray-600 dark:text-gray-300 transition-colors"
          title="تغییر تم"
        >
          {dark ? <FiSun size={16} /> : <FiMoon size={16} />}
        </button>
      </div>
    </header>
  );
}
