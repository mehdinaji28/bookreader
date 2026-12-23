import { useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { FiCheck, FiChevronLeft, FiCopy, FiEdit3, FiRotateCw, FiSquare, FiX } from 'react-icons/fi';
import { fa } from '../lib/ui';

function SparkleIcon(props) {
  return (
    <svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8"
      strokeLinecap="round" strokeLinejoin="round" aria-hidden="true" {...props}>
      <path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z" />
    </svg>
  );
}

const iconButton =
  'w-9 h-9 rounded-lg flex items-center justify-center text-ink-2 hover:bg-sunken disabled:opacity-40';

function Chip({ tone = 'accent', pulse, children }) {
  const tones = {
    accent: 'text-accent bg-accent-soft',
    honey: 'text-honey-ink bg-honey-soft',
    quiet: 'text-ink-2 bg-sunken',
  };
  return (
    <span className={`inline-flex items-center gap-1.5 text-[12.5px] px-2.5 py-[3px] rounded-full ${tones[tone]}`}>
      {pulse && <span className="w-[7px] h-[7px] rounded-full bg-current animate-pulse-soft" aria-hidden="true" />}
      {children}
    </span>
  );
}

// An error shown inside the pane, with its fix. The previous translation is kept.
function ErrorCard({ error, hadText, onRetry, onDismiss }) {
  const [details, setDetails] = useState(false);
  const [copied, setCopied] = useState(false);

  const copy = () => {
    navigator.clipboard.writeText('ollama serve');
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const title = error.down
    ? 'به Ollama وصل نشد'
    : error.action === 'refine'
      ? 'روان‌سازی انجام نشد'
      : 'ترجمهٔ این صفحه کامل نشد';

  return (
    <div role="alert" className="relative flex flex-col gap-2 p-4 mb-4 rounded-[14px] bg-danger-soft border border-danger-line">
      <button type="button" onClick={onDismiss} aria-label="بستن پیام خطا"
        className="absolute top-2 left-2 w-8 h-8 rounded-lg flex items-center justify-center text-danger hover:bg-surface">
        <FiX size={14} aria-hidden="true" />
      </button>
      <strong className="text-sm text-danger">{title}</strong>
      {error.down ? (
        <>
          <span className="text-[13px] leading-[1.9] text-danger-ink">Ollama روشن نیست. در PowerShell این را اجرا کنید:</span>
          <span className="flex items-center gap-1.5">
            <code dir="ltr" className="font-mono text-[12.5px] bg-surface border border-danger-line px-2.5 py-1.5 rounded-md text-ink">
              ollama serve
            </code>
            <button type="button" onClick={copy}
              className="h-8 px-2.5 border border-danger-line rounded-md bg-surface text-danger text-[12.5px]">
              {copied ? 'کپی شد' : 'کپی'}
            </button>
          </span>
        </>
      ) : (
        <span className="text-[13px] leading-[1.9] text-danger-ink">
          {hadText ? 'چیزی از ترجمهٔ قبلی پاک نشده است.' : 'هنوز ترجمه‌ای برای این صفحه ذخیره نشده است.'}
          {details && (
            <span dir="auto" className="block mt-1.5 whitespace-pre-wrap">
              {error.message}
            </span>
          )}
        </span>
      )}
      <span className="flex flex-wrap gap-2 mt-1">
        <button type="button" onClick={onRetry}
          className="h-9 px-3.5 rounded-[9px] bg-danger text-on-accent dark:text-page text-[13px] font-semibold">
          دوباره امتحان کن
        </button>
        {!error.down && (
          <button type="button" aria-expanded={details} onClick={() => setDetails((d) => !d)}
            className="h-9 px-3 rounded-[9px] border border-danger-line bg-transparent text-danger-ink text-[13px]">
            جزئیات
          </button>
        )}
      </span>
    </div>
  );
}

/**
 * The translation of the current page and everything done to it.
 *
 * entry: the current version including its model and optional previous version
 * busy:  'translate' | 'refine' | null (only when the running job is this page's)
 * layout: 'pane' (side by side) or 'column' (interleaved / translation only)
 */
export default function TranslationPane({
  entry,
  draft,
  setDraft,
  busy,
  error,
  sourceText = '',
  showSource = false,
  layout = 'pane',
  targetLang,
  canGoNext,
  pageLoading,
  onTranslate,
  onContinue,
  prefetch,
  onRefine,
  onStop,
  onUndo,
  onSaveEdit,
  onRetry,
  onDismissError,
  onNext,
  onTextSelect,
}) {
  const editing = draft !== undefined;
  const [copied, setCopied] = useState(false);

  const text = entry?.text || '';
  const rtl = ['fa', 'ar'].includes(targetLang);
  const waiting = (busy === 'translate' || prefetch.here || prefetch.queued) && !text;
  const percent = sourceText ? Math.min(99, Math.round((text.length / sourceText.length) * 100)) : 0;

  const copy = () => {
    navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  };

  const startEdit = () => {
    setDraft(text);
  };

  const saveEdit = () => {
    if (draft.trim() && draft !== text) onSaveEdit(draft);
    setDraft(undefined);
  };

  const onMouseUp = () => {
    const selected = window.getSelection()?.toString().trim();
    if (selected) onTextSelect(selected);
  };

  const column = layout === 'column';

  return (
    <section
      aria-label="ترجمه"
      className={`min-w-0 min-h-0 flex flex-col bg-surface border border-line rounded-2xl shadow-card ${
        column ? 'flex-1 w-full' : 'flex-1 basis-[340px]'
      }`}
    >
      {/* header: state chip and actions */}
      <div className="flex flex-wrap items-center justify-between gap-1.5 py-1.5 pr-5 pl-2.5 border-b border-line-soft min-h-[49px]">
        <div className="flex flex-wrap items-center gap-2">
          <h2 className="m-0 text-[13.5px] font-semibold">ترجمه</h2>
          {text && entry?.models?.length > 0 && (
            <span className="text-xs text-muted max-w-full wrap-anywhere">
              مدل ترجمه <bdi dir="ltr">{entry.models.join(' + ')}</bdi>
            </span>
          )}
          {busy === 'translate' && (
            <Chip pulse>در حال ترجمه{text ? ` · حدود ${fa(percent)}٪` : ''}</Chip>
          )}
          {busy === 'refine' && <Chip pulse>در حال روان‌سازی…</Chip>}
          {!busy && entry?.stopped && <Chip tone="quiet">متوقف شد</Chip>}
          {!busy && entry?.kind === 'refined' && (
            <Chip>
              <FiCheck size={12} aria-hidden="true" />
              روان‌شده
            </Chip>
          )}
          {!busy && entry?.kind === 'edited' && <Chip tone="quiet">ویرایش‌شده</Chip>}
          {!busy && !editing && entry?.prev && (
            <button type="button" onClick={onUndo}
              className="h-8 px-2 rounded-md text-[12.5px] text-ink-2 underline underline-offset-[3px] hover:bg-sunken">
              برگرداندن نسخهٔ قبل
            </button>
          )}
        </div>
        {text && !entry?.stopped && !busy && !editing && (
          <div className="flex gap-0.5">
            <button type="button" onClick={startEdit} aria-label="ویرایش ترجمه" title="ویرایش دستی" className={iconButton}>
              <FiEdit3 size={15} aria-hidden="true" />
            </button>
            <button type="button" onClick={onRefine} title="بازنویسی روان‌تر؛ نسخهٔ قبل نگه داشته می‌شود"
              className="h-9 px-2.5 rounded-lg flex items-center gap-1.5 text-[12.5px] text-ink-2 hover:bg-sunken">
              <SparkleIcon />
              روان‌تر کن
            </button>
            <button type="button" onClick={onTranslate} aria-label="ترجمهٔ دوباره" title="ترجمهٔ دوباره" className={iconButton}>
              <FiRotateCw size={15} aria-hidden="true" />
            </button>
            <button type="button" onClick={copy} aria-label={copied ? 'کپی شد' : 'کپی ترجمه'} title="کپی ترجمه" className={iconButton}>
              {copied ? <FiCheck size={15} className="text-accent" aria-hidden="true" /> : <FiCopy size={15} aria-hidden="true" />}
            </button>
          </div>
        )}
      </div>

      {/* body */}
      <div className="flex-1 overflow-auto px-pane-x py-pane-y" onMouseUp={editing ? undefined : onMouseUp}>
        <div className="mx-auto flex flex-col h-full" style={{ maxWidth: column ? 'min(720px, var(--read-width))' : 'var(--read-width)' }}>
          {error && !busy && !editing && (
            <ErrorCard
              key={error.message}
              error={error}
              hadText={Boolean(text)}
              onRetry={onRetry}
              onDismiss={onDismissError}
            />
          )}

          {showSource && sourceText && (
            <div dir="auto"
              className="reading-src whitespace-pre-wrap select-text text-ink-2 ps-3.5 border-s-2 border-line-strong mb-5"
              style={{ fontSize: 'calc(var(--read-size) * 0.9)' }}>
              {sourceText}
            </div>
          )}

          {editing ? (
            <div className="flex-1 flex flex-col gap-3 min-h-[240px]">
              <label htmlFor="edit-translation" className="sr-only">ویرایش ترجمه</label>
              <textarea
                id="edit-translation"
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                dir={rtl ? 'rtl' : 'ltr'}
                autoFocus
                className="reading-fa flex-1 w-full resize-none p-3 rounded-xl border border-field bg-surface"
              />
              <div className="flex gap-2">
                <button type="button" onClick={saveEdit}
                  className="h-10 px-4 rounded-[10px] bg-accent text-on-accent text-[13px] font-semibold">
                  ذخیرهٔ ویرایش
                </button>
                <button type="button" onClick={() => setDraft(undefined)}
                  className="h-10 px-4 rounded-[10px] border border-field bg-surface text-ink text-[13px]">
                  انصراف
                </button>
              </div>
            </div>
          ) : waiting ? (
            <div className="flex flex-col gap-3 pt-1" aria-live="polite">
              <p role="status" className="m-0 text-[13px] text-muted">
                {prefetch.queued ? 'در صف · منتظر کارت گرافیک'
                  : prefetch.here ? 'در حال پیش‌ترجمهٔ این صفحه…' : 'در حال خواندن صفحه و آماده شدن مدل…'}
              </p>
              {['88%', '100%', '72%'].map((w, i) => (
                <span key={i} className="block h-3 rounded-md bg-sunken animate-pulse-soft" style={{ width: w }} />
              ))}
            </div>
          ) : text ? (
            <div dir={rtl ? 'rtl' : 'ltr'}
              className={`reading-fa select-text cursor-text ${busy === 'refine' ? 'opacity-60' : ''}`}>
              <ReactMarkdown disallowedElements={['img']}>{text}</ReactMarkdown>
              {busy === 'translate' && (
                <span aria-hidden="true"
                  className="inline-block w-0.5 h-[1.1em] align-middle bg-accent rounded-sm animate-pulse-soft" />
              )}
            </div>
          ) : !error && !pageLoading ? (
            <div className="flex-1 flex flex-col items-center justify-center gap-2 text-center py-10">
              <p className="m-0 text-sm font-medium text-ink">هنوز ترجمه‌ای برای این صفحه نیست.</p>
              <p className="m-0 text-[13px] text-muted max-w-xs leading-[1.9]">
                «ترجمهٔ این صفحه» را بزنید؛ متن هم‌زمان با نوشته شدن نمایش داده می‌شود.
              </p>
            </div>
          ) : null}
        </div>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-3 py-2.5 pr-3 pl-5 border-t border-line-soft">
        {canGoNext && (
          <div className="flex flex-wrap items-center gap-x-[18px] gap-y-1.5 text-[12.5px] text-ink-2">
            {prefetch.status && (
              <span role="status" className="flex items-center gap-2">
                {prefetch.ready && <span className="size-2 rounded-full bg-accent" />}
                {prefetch.status}
              </span>
            )}
            <button type="button" role="switch" aria-checked={prefetch.enabled}
              title="وقتی می‌خوانید، صفحهٔ بعد در پس‌زمینه ترجمه می‌شود"
              onClick={prefetch.toggle} className="flex items-center gap-2 h-9 px-1.5 rounded-lg hover:bg-sunken">
              <span aria-hidden="true" className={`flex items-center w-[34px] h-5 p-[3px] rounded-full ${prefetch.enabled ? 'bg-accent justify-end' : 'bg-muted'}`}>
                <span className="size-3.5 rounded-full bg-surface" />
              </span>
              پیش‌ترجمهٔ صفحهٔ بعد
            </button>
          </div>
        )}
        {busy ? (
          <>
            <span className="flex-1 min-w-36 flex flex-col gap-1.5">
              {busy === 'translate' && (
                <span className="block h-1 rounded-full bg-sunken overflow-hidden">
                  <span className="block h-full bg-accent rounded-full" style={{ width: `${percent}%` }} />
                </span>
              )}
              <span className="text-[12.5px] text-ink-2">
                {busy === 'translate' ? 'متن تا اینجا نگه داشته می‌شود' : 'نسخهٔ فعلی نگه داشته می‌شود'}
              </span>
            </span>
            <button type="button" onClick={onStop} title="توقف"
              className="flex items-center gap-2 h-11 px-[18px] rounded-xl border border-field bg-transparent text-ink text-sm font-semibold">
              <FiSquare size={12} className="fill-current" aria-hidden="true" />
              توقف
            </button>
          </>
        ) : entry?.stopped ? (
          <>
            <button type="button" onClick={onTranslate} disabled={!sourceText}
              className="h-11 px-4 rounded-xl border border-field text-sm">از اول</button>
            <button type="button" onClick={onContinue} disabled={!sourceText}
              className="h-11 px-4 rounded-xl bg-accent text-on-accent text-sm font-semibold">ادامهٔ ترجمه</button>
          </>
        ) : text ? (
          <>
            {canGoNext ? (
              <button type="button" onClick={onNext} title="صفحهٔ بعد"
                className="ms-auto flex items-center gap-2 h-11 px-[18px] rounded-xl bg-accent text-on-accent text-sm font-semibold">
                صفحهٔ بعد
                <FiChevronLeft size={16} aria-hidden="true" />
              </button>
            ) : (
              <span className="text-[12.5px] text-muted h-11 flex items-center">آخرین صفحهٔ سند</span>
            )}
          </>
        ) : (
          <>
            <button type="button" onClick={onTranslate} disabled={pageLoading || !sourceText}
              className="ms-auto h-11 px-[18px] rounded-xl bg-accent text-on-accent text-sm font-semibold disabled:opacity-50">
              {prefetch.here ? 'ترجمه از اول' : 'ترجمهٔ این صفحه'}
            </button>
          </>
        )}
      </div>
    </section>
  );
}
