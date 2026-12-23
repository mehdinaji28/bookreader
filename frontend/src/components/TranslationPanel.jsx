import { useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { FiGlobe, FiLoader, FiCopy, FiCheck, FiRefreshCw, FiZap, FiSquare } from 'react-icons/fi';

export default function TranslationPanel({
  translatedText,
  loading,
  actionType, // 'translate' | 'refine' | null
  onTranslate,
  onRefine,
  onStop,
  onTextSelect,
  targetLang = 'fa'
}) {
  const [copied, setCopied] = useState(false);

  const isRTL = ['fa', 'ar'].includes(targetLang);

  const handleCopy = () => {
    if (translatedText) {
      navigator.clipboard.writeText(translatedText);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    }
  };

  const handleMouseUp = () => {
    const selection = window.getSelection();
    const text = selection?.toString().trim();
    if (text) {
      onTextSelect(text);
    }
  };

  return (
    <div className="flex flex-col h-full bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 overflow-hidden">
      {/* هدر پنل ترجمه */}
      <div className="flex items-center justify-between px-4 py-2.5 border-b border-gray-200 dark:border-gray-700 bg-gray-50/50 dark:bg-gray-800/80">
        <div className="flex items-center gap-2">
          <span className="text-base">🌐</span>
          <h2 className="text-xs font-bold text-gray-700 dark:text-gray-200">
            صفحه ترجمه شده
          </h2>
          {loading ? (
            <span className="flex items-center gap-1 text-[10px] bg-blue-100 text-blue-700 dark:bg-blue-900/40 dark:text-blue-300 px-2 py-0.5 rounded-full font-medium animate-pulse">
              <span className="w-1.5 h-1.5 bg-blue-500 rounded-full animate-ping" />
              در حال تایپ زنده...
            </span>
          ) : translatedText ? (
            <span className="text-[10px] bg-green-100 text-green-700 dark:bg-green-900/40 dark:text-green-300 px-1.5 py-0.5 rounded-full font-medium">
              تکمیل شد
            </span>
          ) : null}
        </div>

        {/* دکمه‌های عملیاتی بالای پنل */}
        <div className="flex items-center gap-1.5">
          {loading && onStop && (
            <button
              onClick={onStop}
              className="flex items-center gap-1 text-[11px] font-medium text-red-600 hover:bg-red-50 dark:hover:bg-red-900/30 px-2 py-1 rounded-md transition-colors"
              title="توقف تولید"
            >
              <FiSquare size={11} />
              <span>توقف</span>
            </button>
          )}

          {translatedText && !loading && (
            <>
              <button
                onClick={onRefine}
                disabled={loading}
                className="flex items-center gap-1 text-[11px] font-medium text-purple-600 dark:text-purple-400 hover:bg-purple-50 dark:hover:bg-purple-900/30 px-2 py-1 rounded-md transition-colors"
                title="بهبود و روان‌سازی ترجمه فعلی توسط ویراستار هوش مصنوعی"
              >
                <FiZap size={13} />
                <span>بهبود لحن</span>
              </button>

              <button
                onClick={onTranslate}
                disabled={loading}
                className="flex items-center gap-1 text-[11px] font-medium text-blue-600 dark:text-blue-400 hover:bg-blue-50 dark:hover:bg-blue-900/30 px-2 py-1 rounded-md transition-colors"
                title="تلاش مجدد و تولید ترجمه تازه"
              >
                <FiRefreshCw size={12} />
                <span>تولید مجدد</span>
              </button>

              <button
                onClick={handleCopy}
                className="p-1.5 rounded-md hover:bg-gray-100 dark:hover:bg-gray-700 text-gray-500 dark:text-gray-400 transition-colors"
                title="کپی متن ترجمه"
              >
                {copied ? <FiCheck size={14} className="text-green-500" /> : <FiCopy size={14} />}
              </button>
            </>
          )}
        </div>
      </div>

      {/* محتوای متن ترجمه شده به صورت استریم زنده */}
      <div
        className="flex-1 overflow-auto p-5"
        onMouseUp={handleMouseUp}
        dir={isRTL ? 'rtl' : 'ltr'}
      >
        {loading && !translatedText ? (
          /* در حال اتصال به مدل و انتظار برای اولین توکن */
          <div className="flex flex-col items-center justify-center h-full gap-3 text-center">
            <FiLoader size={30} className="animate-spin text-blue-500" />
            <p className="text-xs font-medium text-gray-600 dark:text-gray-300">
              {actionType === 'refine'
                ? 'در حال آماده‌سازی بازنویسی و پیرایش ترجمه...'
                : 'در حال خواندن صفحه و شروع استریم ترجمه...'}
            </p>
            <span className="text-[11px] text-gray-400">
              با درک جملات پیوسته بین صفحات و اصطلاحات تخصصی
            </span>
          </div>
        ) : translatedText ? (
          /* نمایش زنده مارک‌داون هم‌زمان با استریم توکن‌ها */
          <div className="prose prose-sm dark:prose-invert max-w-none text-gray-800 dark:text-gray-200 select-text cursor-text leading-relaxed font-sans">
            <ReactMarkdown
              components={{
                h1: ({ node, ...props }) => <h1 className="text-base font-bold my-3 pb-1 border-b border-gray-200 dark:border-gray-700" {...props} />,
                h2: ({ node, ...props }) => <h2 className="text-sm font-bold my-2.5 text-blue-600 dark:text-blue-400" {...props} />,
                h3: ({ node, ...props }) => <h3 className="text-xs font-semibold my-2 text-gray-700 dark:text-gray-300" {...props} />,
                p: ({ node, ...props }) => <p className="mb-3 text-[13px] leading-7" {...props} />,
                ul: ({ node, ...props }) => <ul className="list-disc list-inside my-2 space-y-1 text-[13px]" {...props} />,
                ol: ({ node, ...props }) => <ol className="list-decimal list-inside my-2 space-y-1 text-[13px]" {...props} />,
                li: ({ node, ...props }) => <li className="leading-6" {...props} />,
                strong: ({ node, ...props }) => <strong className="font-semibold text-gray-900 dark:text-white" {...props} />,
                blockquote: ({ node, ...props }) => (
                  <blockquote className="border-r-4 border-blue-500 pr-3 my-2 text-xs italic text-gray-600 dark:text-gray-400" {...props} />
                ),
              }}
            >
              {translatedText}
            </ReactMarkdown>

            {/* نشانگر تایپ زنده در انتهای متن */}
            {loading && (
              <span className="inline-block w-2 h-4 bg-blue-500 animate-pulse mr-1 align-middle" />
            )}
          </div>
        ) : (
          /* وضعیت خالی بدون ترجمه */
          <div className="flex flex-col items-center justify-center h-full text-gray-400 dark:text-gray-500 text-center gap-2">
            <span className="text-4xl mb-1">📖</span>
            <p className="text-xs font-medium text-gray-600 dark:text-gray-300">
              هنوز ترجمه‌ای برای این صفحه انجام نشده است.
            </p>
            <p className="text-[11px] max-w-xs text-gray-400">
              روی دکمه «ترجمه این صفحه» کلیک کنید تا متن به زبان انتخابی و به صورت زنده استریم شود.
            </p>
          </div>
        )}
      </div>

      {/* دکمه اصلی در پایین */}
      <div className="p-3 border-t border-gray-200 dark:border-gray-700 bg-gray-50/50 dark:bg-gray-800/80">
        <button
          onClick={onTranslate}
          disabled={loading}
          className="w-full flex items-center justify-center gap-2 py-2 px-4 text-xs font-semibold text-white bg-green-600 hover:bg-green-700 disabled:bg-gray-400 rounded-lg shadow-sm transition-all"
        >
          <FiGlobe size={15} />
          {loading
            ? 'در حال تایپ زنده ترجمه...'
            : translatedText
            ? '🔄 ترجمه مجدد کل صفحه'
            : 'ترجمه این صفحه'}
        </button>
      </div>
    </div>
  );
}
