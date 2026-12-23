import { useState, useEffect } from 'react';
import { FiChevronLeft, FiChevronRight } from 'react-icons/fi';

export default function DocumentViewer({ pageData, currentPage, totalPages, onPageChange, onTextSelect, loading }) {
  const [inputPage, setInputPage] = useState(currentPage);

  useEffect(() => {
    setInputPage(currentPage);
  }, [currentPage]);

  const handlePageSubmit = (e) => {
    e.preventDefault();
    const pageNum = parseInt(inputPage, 10);
    if (!isNaN(pageNum) && pageNum >= 1 && pageNum <= totalPages) {
      onPageChange(pageNum);
    } else {
      setInputPage(currentPage);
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
      {/* هدر سند با کنترل متمرکز شماره صفحه و فلش‌های اصلاح‌شده */}
      <div className="grid grid-cols-3 items-center px-4 py-2 border-b border-gray-200 dark:border-gray-700 bg-gray-50/70 dark:bg-gray-800/90">
        {/* ستون راست: عنوان */}
        <div className="flex items-center gap-2">
          <span className="text-base">📖</span>
          <h2 className="text-xs font-bold text-gray-700 dark:text-gray-200 whitespace-nowrap">سند اصلی</h2>
        </div>

        {/* ستون وسط: کادر یکپارچه تک‌خطی با فلش‌های در جهت درست */}
        {totalPages > 0 ? (
          <div className="flex items-center justify-center whitespace-nowrap">
            <div className="inline-flex items-center gap-2 bg-white dark:bg-gray-700/80 px-2.5 py-1 rounded-lg border border-gray-300 dark:border-gray-600 shadow-2xs whitespace-nowrap">
              {/* فلش سمت چپ: صفحه قبل (<) */}
              <button
                type="button"
                onClick={() => onPageChange(currentPage - 1)}
                disabled={currentPage <= 1 || loading}
                className="p-1 rounded-md hover:bg-gray-100 dark:hover:bg-gray-600 text-gray-700 dark:text-gray-200 disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
                title="صفحه قبل"
              >
                <FiChevronLeft size={18} />
              </button>

              {/* ورودی شماره صفحه (کاملاً در یک خط بدون شکستن) */}
              <form onSubmit={handlePageSubmit} className="flex items-center gap-1.5 text-xs whitespace-nowrap">
                <span className="text-xs text-gray-500 dark:text-gray-400 whitespace-nowrap">صفحه:</span>
                <input
                  type="number"
                  min={1}
                  max={totalPages}
                  value={inputPage}
                  onChange={(e) => setInputPage(e.target.value)}
                  onBlur={handlePageSubmit}
                  className="w-14 text-center py-0.5 px-1 bg-gray-50 dark:bg-gray-800 border border-gray-300 dark:border-gray-600 rounded text-xs font-bold text-gray-800 dark:text-gray-100 focus:outline-none focus:ring-1 focus:ring-blue-500"
                />
                <span className="text-xs font-medium text-gray-600 dark:text-gray-300 whitespace-nowrap">از {totalPages}</span>
              </form>

              {/* فلش سمت راست: صفحه بعد (>) */}
              <button
                type="button"
                onClick={() => onPageChange(currentPage + 1)}
                disabled={currentPage >= totalPages || loading}
                className="p-1 rounded-md hover:bg-gray-100 dark:hover:bg-gray-600 text-gray-700 dark:text-gray-200 disabled:opacity-30 disabled:cursor-not-allowed transition-colors"
                title="صفحه بعد"
              >
                <FiChevronRight size={18} />
              </button>
            </div>
          </div>
        ) : (
          <div />
        )}

        {/* ستون چپ: اطلاعات سند */}
        <div className="flex justify-end">
          {pageData?.text && (
            <span className="text-[10px] text-gray-400 dark:text-gray-500 hidden sm:inline whitespace-nowrap">
              {pageData.text.length} کاراکتر
            </span>
          )}
        </div>
      </div>

      {/* محتوای صفحه */}
      <div
        className="flex-1 overflow-auto p-4"
        onMouseUp={handleMouseUp}
      >
        {loading ? (
          <div className="flex flex-col items-center justify-center h-full gap-2">
            <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-blue-500" />
            <p className="text-xs text-gray-400">در حال بارگذاری صفحه...</p>
          </div>
        ) : !pageData ? (
          <div className="flex flex-col items-center justify-center h-full text-gray-400 dark:text-gray-500">
            <span className="text-5xl mb-3">📄</span>
            <p className="text-xs">برای شروع، یک فایل PDF، Word یا EPUB باز کنید</p>
          </div>
        ) : (
          <div className="space-y-4">
            {/* تصویر رندرشده PDF در صورت وجود */}
            {pageData.image && (
              <img
                src={`data:image/png;base64,${pageData.image}`}
                alt={`Page ${currentPage}`}
                className="w-full rounded-lg shadow-sm border border-gray-200 dark:border-gray-700"
              />
            )}
            {/* متن قابل انتخاب سند */}
            <div
              className="text-xs leading-relaxed text-gray-800 dark:text-gray-200 whitespace-pre-wrap select-text cursor-text font-sans"
              dir="auto"
            >
              {pageData.text || '(متنی در این صفحه یافت نشد)'}
            </div>
          </div>
        )}
      </div>

      {/* نوار ناوبری پایین */}
      {totalPages > 0 && (
        <div className="flex items-center justify-between px-4 py-2 border-t border-gray-200 dark:border-gray-700 bg-gray-50/50 dark:bg-gray-800/80">
          <button
            onClick={() => onPageChange(currentPage - 1)}
            disabled={currentPage <= 1 || loading}
            className="flex items-center gap-1 px-2.5 py-1 text-xs rounded-lg hover:bg-gray-200 dark:hover:bg-gray-700 disabled:opacity-30 disabled:cursor-not-allowed transition-colors text-gray-700 dark:text-gray-200"
          >
            <FiChevronLeft size={16} />
            <span>صفحه قبل</span>
          </button>

          <span className="text-xs font-medium text-gray-600 dark:text-gray-300">
            {currentPage} از {totalPages}
          </span>

          <button
            onClick={() => onPageChange(currentPage + 1)}
            disabled={currentPage >= totalPages || loading}
            className="flex items-center gap-1 px-2.5 py-1 text-xs rounded-lg hover:bg-gray-200 dark:hover:bg-gray-700 disabled:opacity-30 disabled:cursor-not-allowed transition-colors text-gray-700 dark:text-gray-200"
          >
            <span>صفحه بعد</span>
            <FiChevronRight size={16} />
          </button>
        </div>
      )}
    </div>
  );
}
