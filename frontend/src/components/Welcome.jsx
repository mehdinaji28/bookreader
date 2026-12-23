import { useRef, useState } from 'react';
import { FiLoader, FiLock, FiUpload } from 'react-icons/fi';

const ACCEPTED = ['.pdf', '.docx', '.epub'];
const MAX_MB = 100; // the backend's MAX_UPLOAD_BYTES

// What a file is wrong with, or '' when it can be opened.
export function fileProblem(file) {
  const name = file.name.toLowerCase();
  if (!ACCEPTED.some((ext) => name.endsWith(ext))) {
    return `«${file.name}» باز نمی‌شود: فقط فایل PDF، DOCX یا EPUB.`;
  }
  if (file.size > MAX_MB * 1024 * 1024) {
    return `«${file.name}» بزرگ‌تر از ${MAX_MB.toLocaleString('fa-IR')} مگابایت است.`;
  }
  return '';
}

// The start screen when no document is open: a drop zone and three cards.
// "Continue reading" (recent books) comes with the `library` idea.
export default function Welcome({ onFile, uploading, modelName, modelStatus, targetName }) {
  const inputRef = useRef(null);
  const [over, setOver] = useState(false);

  const take = (file) => {
    if (file && !uploading) onFile(file);
  };

  const modelLine = {
    ready: 'آماده است',
    missing: 'نصب نیست؛ از منوی مدل یکی را انتخاب کنید',
    offline: 'Ollama در دسترس نیست (ollama serve)',
    loading: 'در حال خواندن فهرست مدل‌ها…',
  }[modelStatus] || 'آماده است';
  const modelDot = {
    ready: 'bg-dot-ok',
    missing: 'bg-dot-bad',
    offline: 'bg-dot-bad',
    loading: 'bg-line-strong',
  }[modelStatus] || 'bg-dot-ok';

  return (
    <main className="flex-1 overflow-auto flex justify-center px-6 py-10">
      <div className="w-full max-w-[880px] flex flex-col gap-7">
        <div className="flex flex-col items-center gap-2.5 text-center">
          <h1 className="m-0 text-4xl font-extrabold tracking-tight leading-[1.4]">
            کتابی که می‌خواهید بخوانید را باز کنید
          </h1>
          <p className="m-0 text-base leading-[1.9] text-ink-2 max-w-[600px]">
            صفحه‌به‌صفحه ترجمه می‌شود، کنار متن اصلی. هر جا گیر کردید، همان جمله را انتخاب کنید و بپرسید.
          </p>
        </div>

        <label
          onDragOver={(e) => {
            e.preventDefault();
            setOver(true);
          }}
          onDragLeave={() => setOver(false)}
          onDrop={(e) => {
            e.preventDefault();
            setOver(false);
            take(e.dataTransfer.files?.[0]);
          }}
          className={`flex flex-col items-center gap-4 px-6 py-9 rounded-[20px] border-[1.5px] border-dashed text-center cursor-pointer focus-within:outline-2 focus-within:outline-accent focus-within:outline-offset-2 ${
            over ? 'border-accent bg-accent-soft' : 'border-field bg-surface'
          }`}
        >
          <span className="w-16 h-16 rounded-[18px] bg-accent-soft flex items-center justify-center">
            {uploading ? (
              <FiLoader size={28} className="text-accent animate-spin" aria-hidden="true" />
            ) : (
              <FiUpload size={28} className="text-accent" aria-hidden="true" />
            )}
          </span>
          <span className="text-lg font-semibold">
            {uploading ? 'در حال باز کردن سند…' : 'فایل را اینجا رها کنید'}
          </span>
          <span className="text-sm text-muted">
            یا{' '}
            <span className="text-accent font-semibold underline underline-offset-4">از رایانه انتخاب کنید</span>
          </span>
          <span className="flex flex-wrap justify-center gap-2 mt-1">
            {['PDF', 'DOCX', 'EPUB'].map((t) => (
              <span key={t} className="text-xs font-semibold text-ink-2 bg-sunken px-2.5 py-1 rounded-md">
                {t}
              </span>
            ))}
            <span className="text-xs text-muted px-1.5 py-1">تا {MAX_MB.toLocaleString('fa-IR')} مگابایت</span>
          </span>
          <input
            ref={inputRef}
            type="file"
            accept={ACCEPTED.join(',')}
            disabled={uploading}
            className="sr-only"
            onChange={(e) => {
              take(e.target.files?.[0]);
              e.target.value = ''; // the same file can be chosen again
            }}
          />
        </label>

        <div className="grid grid-cols-1 sm:grid-cols-3 gap-4">
          <div className="p-[18px] rounded-2xl bg-surface border border-line flex flex-col gap-2.5">
            <span className="text-xs text-muted">مدل ترجمه</span>
            <span className="flex items-center gap-2">
              <span className={`w-2 h-2 rounded-full ${modelDot}`} aria-hidden="true" />
              <span dir="ltr" className="font-mono text-[13px] font-semibold">
                {modelName || '—'}
              </span>
            </span>
            <span className="text-[12.5px] text-ink-2 leading-[1.8]">{modelLine}</span>
          </div>
          <div className="p-[18px] rounded-2xl bg-surface border border-line flex flex-col gap-2.5">
            <span className="text-xs text-muted">زبان مقصد</span>
            <span className="text-[15px] font-semibold">{targetName}</span>
            <span className="text-[12.5px] text-ink-2 leading-[1.8]">بعداً هم از نوار بالا قابل تغییر است</span>
          </div>
          <div className="p-[18px] rounded-2xl bg-accent-soft border border-line flex flex-col gap-2.5">
            <span className="flex items-center gap-2 text-xs text-accent-strong">
              <FiLock size={14} aria-hidden="true" />
              حریم خصوصی
            </span>
            <span className="text-[15px] font-semibold text-accent-strong">کاملاً روی همین رایانه</span>
            <span className="text-[12.5px] text-ink-2 leading-[1.8]">هیچ متنی به اینترنت فرستاده نمی‌شود</span>
          </div>
        </div>
      </div>
    </main>
  );
}
