import { useEffect, useState } from 'react';
import { FiChevronLeft, FiChevronRight } from 'react-icons/fi';
import { fa, parseNumber } from '../lib/ui';

// Page navigation under the panes: previous, the page number, next.
// Right to left: "previous" sits on the right (→), "next" on the left (←).
export default function PagePill({ currentPage, totalPages, onPageChange, disabled }) {
  const [input, setInput] = useState(fa(currentPage));

  useEffect(() => {
    setInput(fa(currentPage));
  }, [currentPage]);

  const submit = (e) => {
    e?.preventDefault();
    const n = parseNumber(input);
    if (!Number.isNaN(n) && n >= 1 && n <= totalPages && n !== currentPage) {
      onPageChange(n);
    } else {
      setInput(fa(currentPage));
    }
  };

  const arrow =
    'w-9 h-9 rounded-full flex items-center justify-center text-ink-2 hover:bg-sunken disabled:opacity-35 disabled:hover:bg-transparent';

  return (
    <div className="flex justify-center">
      <div className="flex items-center gap-1 p-1 rounded-full bg-surface border border-line">
        <button
          type="button"
          aria-label="صفحهٔ قبل"
          title="صفحهٔ قبل"
          onClick={() => onPageChange(currentPage - 1)}
          disabled={disabled || currentPage <= 1}
          className={arrow}
        >
          <FiChevronRight size={16} aria-hidden="true" />
        </button>
        <form onSubmit={submit} className="flex items-center gap-2 px-1.5 text-[13px] text-ink-2">
          <label htmlFor="page-number">صفحهٔ</label>
          <input
            id="page-number"
            value={input}
            inputMode="numeric"
            onChange={(e) => setInput(e.target.value)}
            onBlur={submit}
            onFocus={(e) => e.target.select()}
            className="w-12 h-8 text-center border border-field rounded-lg bg-surface text-[13px] font-semibold text-ink"
          />
          <span>از {fa(totalPages)}</span>
        </form>
        <button
          type="button"
          aria-label="صفحهٔ بعد"
          title="صفحهٔ بعد"
          onClick={() => onPageChange(currentPage + 1)}
          disabled={disabled || currentPage >= totalPages}
          className={arrow}
        >
          <FiChevronLeft size={16} aria-hidden="true" />
        </button>
      </div>
    </div>
  );
}
