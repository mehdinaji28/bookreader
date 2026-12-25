import { useEffect, useState } from 'react';
import { fa } from '../lib/ui';
import { getLibrary, errorMessage } from '../services/api';
import Welcome from './Welcome';
import './Library.css';

const colors = ['#24564f', '#36516b', '#984e36', '#705670', '#785e36'];
const percent = n => n == null ? 'نامشخص' : fa(Math.round(n)) + '٪';

function Book({ book, featured, languageName, onOpen, onDelete, missing, onPick }) {
  const title = book.filename.replace(/\.[^.]+$/, '') || book.filename;
  const tone = colors[(book.book_id - 1) % colors.length];
  const page = book.last_page || 1;
  return (
    <article className={'library-card' + (featured ? ' featured' : '')}>
      <div className="library-cover" aria-hidden="true" style={{ backgroundColor: tone }}>
        {Array.from(title)[0].toUpperCase()}
      </div>
      <div className="library-info">
        {featured && <div className="text-accent font-bold text-sm">ادامهٔ خواندن</div>}
        <strong><bdi>{book.filename}</bdi></strong>
        <div className="text-ink-2 text-[13px]">
          <bdi>{book.file_type.toUpperCase()}</bdi>
          {book.total_pages != null && <> ‌ · ‌ صفحهٔ {fa(page)} از {fa(book.total_pages)}</>}
        </div>
      </div>
      <div className="library-progress text-ink-2">
        مطالعه ‌ {percent(book.reading_percent)}
        <div className="bg-line h-1.5 my-1.5 rounded-full overflow-hidden">
          <div className="bg-accent h-full" style={{ width: (book.reading_percent ?? 0) + '%' }} />
        </div>
        ترجمهٔ <bdi>{languageName}</bdi> ‌ {percent(book.translation_percent)}
      </div>
      <div className="flex items-center gap-2">
        <button className={'library-open' + (featured ? ' primary' : '')} onClick={() => onOpen(book)}>
          {book.last_page ? 'ادامه از صفحهٔ ' + fa(page) : 'شروع مطالعه'} ←
        </button>
        <button className="library-delete" aria-label={'حذف ' + book.filename} onClick={() => onDelete(book)}>حذف</button>
      </div>
      {missing?.document_id === book.document_id && (
        <div role="alert" className="w-full text-sm text-danger-ink">
          کپی سالم کتاب پیدا نشد. همان فایل را دوباره انتخاب کنید. ‌
          <button className="library-recover" onClick={() => onPick(book)}>انتخاب دوبارهٔ فایل</button>
        </div>
      )}
    </article>
  );
}

function Shelf({ language, ...props }) {
  const [books, setBooks] = useState(null);
  const [failure, setFailure] = useState('');
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    getLibrary(language, signal)
      .then(data => { if (!signal.aborted) setBooks(data); })
      .catch(err => { if (!signal.aborted) setFailure(errorMessage(err)); });
    return () => controller.abort();
  }, [language, attempt]);

  if (failure) return (
    <div role="alert" className="library-notice">
      کتابخانه باز نشد. {failure} ‌
      <button className="library-retry" onClick={() => { setFailure(''); setAttempt(n => n + 1); }}>تلاش دوباره</button>
    </div>
  );
  if (!books) return <div role="status" className="library-notice">در حال دریافت کتاب‌ها…</div>;
  if (!books.length) return <Welcome />;
  return (
    <>
      <Book featured book={books[0]} {...props} />
      {books.length > 1 && <>
        <h2 className="mt-6 mb-3 text-lg font-bold">سایر کتاب‌ها ‌ · ‌ {fa(books.length - 1)}</h2>
        <div className="library-stack">
          {books.slice(1).map(book => <Book key={book.book_id} book={book} {...props} />)}
        </div>
      </>}
    </>
  );
}

export default function Library({ busy, refresh, onFile, ...props }) {
  return (
    <main className="library flex-1 overflow-auto" aria-busy={busy}
      onDragOver={e => e.preventDefault()} onDrop={e => {
        e.preventDefault();
        if (!busy && e.dataTransfer.files[0]) onFile(e.dataTransfer.files[0]);
      }}>
      <div className="library-inner">
        <div className="flex items-center justify-between gap-2 flex-wrap mb-5">
          <h1 className="text-[28px] max-sm:text-[23px] font-bold">کتابخانهٔ من</h1>
          <button className="primary" disabled={busy} onClick={() => props.onPick()}>＋ افزودن کتاب</button>
        </div>
        {busy && <p role="status" className="text-sm mb-3">لطفاً صبر کنید…</p>}
        <fieldset disabled={busy} className="min-w-0">
          <Shelf key={props.language + ':' + refresh} {...props} />
        </fieldset>
      </div>
    </main>
  );
}
