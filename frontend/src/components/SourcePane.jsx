import { fa } from '../lib/ui';

// The original page: its text (selectable, for questions) or the rendered page image.
export default function SourcePane({ pageData, currentPage, loading, view, onViewChange, onTextSelect }) {
  const hasImage = Boolean(pageData?.image);
  const showImage = hasImage && view === 'image';

  const onMouseUp = () => {
    const text = window.getSelection()?.toString().trim();
    if (text) onTextSelect(text);
  };

  return (
    <section
      aria-label="متن اصلی"
      className="flex-1 basis-[340px] min-w-0 min-h-0 flex flex-col bg-surface border border-line rounded-2xl shadow-card"
    >
      <div className="flex items-center justify-between gap-2 py-2.5 pr-5 pl-4 border-b border-line-soft">
        <h2 className="m-0 text-[13.5px] font-semibold">
          متن اصلی <span className="font-normal text-muted">· صفحهٔ {fa(currentPage)}</span>
        </h2>
        {hasImage && (
          <div role="group" aria-label="نمایش" className="flex p-[3px] rounded-lg bg-sunken">
            {[
              ['text', 'متن'],
              ['image', 'تصویر صفحه'],
            ].map(([key, label]) => (
              <button
                key={key}
                type="button"
                aria-pressed={view === key}
                onClick={() => onViewChange(key)}
                className={`h-[30px] px-3 rounded-md text-[12.5px] ${
                  view === key ? 'bg-surface text-ink shadow-sm' : 'text-ink-2'
                }`}
              >
                {label}
              </button>
            ))}
          </div>
        )}
      </div>

      <div className="flex-1 overflow-auto px-pane-x py-pane-y" onMouseUp={onMouseUp}>
        {loading ? (
          <div className="flex flex-col gap-3 pt-2" aria-label="در حال بارگذاری صفحه">
            {['92%', '100%', '78%', '96%', '64%'].map((w, i) => (
              <span key={i} className="block h-3 rounded-md bg-sunken animate-pulse-soft" style={{ width: w }} />
            ))}
          </div>
        ) : !pageData ? null : showImage ? (
          <img
            src={`data:image/png;base64,${pageData.image}`}
            alt={`تصویر صفحهٔ ${fa(currentPage)}`}
            className="w-full rounded-lg border border-line-soft"
          />
        ) : pageData.text ? (
          <div
            dir="auto"
            className="reading-src whitespace-pre-wrap select-text cursor-text mx-auto"
            style={{ maxWidth: 'var(--read-width)' }}
          >
            {pageData.text}
          </div>
        ) : (
          <p className="text-[13.5px] text-muted">
            در این صفحه متنی پیدا نشد{hasImage ? '؛ «تصویر صفحه» را ببینید.' : '.'}
          </p>
        )}
      </div>
    </section>
  );
}
