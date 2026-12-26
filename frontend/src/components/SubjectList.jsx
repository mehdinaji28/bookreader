import { FiCheck, FiChevronRight } from 'react-icons/fi';

const SAY = 'min-h-[52px] px-3 pt-1.5 pb-1 text-[12.5px] leading-[1.8]';

// The second view of the document menu: what the book is about. One click saves, and the
// list stays open to show how that ended.
export default function SubjectList({ subject, onBack }) {
  const { list, listError, status, saved, wanted, message } = subject;
  const saving = status === 'saving';
  const chosen = saving ? wanted : saved;

  const problem = (text, retry) => (
    <div role="alert" className="flex flex-col items-start gap-1.5 px-3 py-2.5 rounded-[10px] border border-danger-line bg-danger-soft text-danger text-[12.5px] leading-[1.8]">
      <span>{text}</span>
      <button type="button" role="menuitem" onClick={retry}
        className="min-h-11 px-3.5 py-1 rounded-lg border border-danger-line bg-surface text-ink text-[13px] font-semibold hover:bg-sunken">
        تلاش دوباره
      </button>
    </div>
  );

  return (
    <>
      <button type="button" role="menuitem" data-back aria-label="موضوع کتاب، برگشت به منوی سند" onClick={onBack}
        className="flex items-center gap-2.5 shrink-0 min-h-11 px-3 py-1 rounded-lg text-[13.5px] font-bold text-right hover:bg-sunken focus:bg-sunken">
        <FiChevronRight size={16} className="text-ink-2" aria-hidden="true" />موضوع کتاب
      </button>
      <div className="shrink-0 border-t border-line-soft my-1.5" role="separator" />
      {list.map(({ key, name }) => {
        const on = key === chosen;
        return (
          <button key={name} type="button" role="menuitemradio" aria-checked={on} onClick={() => subject.pick(key)}
            className={`flex items-center gap-2.5 shrink-0 min-h-11 px-3 py-1 rounded-lg text-[13.5px] text-right ${
              on ? 'bg-accent-soft text-accent font-semibold' : 'text-ink hover:bg-sunken focus:bg-sunken'}`}>
            {name}
            <span className="ms-auto size-[18px] grid place-items-center" aria-hidden="true">
              {on && (saving
                ? <span className="spinner size-3.5 rounded-full border-2 border-line-strong border-t-accent animate-spin [animation-duration:.8s]" />
                : <FiCheck size={16} strokeWidth={2.4} />)}
            </span>
          </button>
        );
      })}
      {list.length > 0 && <div className="shrink-0 border-t border-line-soft my-1.5" role="separator" />}
      {!list.length && (listError
        ? problem(listError, (e) => {
          e.currentTarget.closest('[role=menu]').querySelector('[data-back]').focus();
          subject.load();
        })
        : <p role="status" className={`${SAY} text-ink-2`}>در حال دریافت فهرست…</p>)}
      {list.length > 0 && status === 'idle' && (
        <p className={`${SAY} text-ink-2`}>مدل معنای هر واژه را متناسب با این موضوع انتخاب می‌کند. ترجمه‌های آماده عوض نمی‌شوند.</p>
      )}
      {saving && <p role="status" className={`${SAY} text-ink-2`}>در حال ذخیره…</p>}
      {status === 'saved' && (
        <p role="status" className={`${SAY} text-accent`}>ذخیره شد. از ترجمهٔ بعدی به کار می‌رود و ترجمه‌های آماده عوض نمی‌شوند.</p>
      )}
      {status === 'error' && problem(message, (e) => {
        // This button goes away, so the focus moves to the subject it saves.
        const radios = e.currentTarget.closest('[role=menu]').querySelectorAll('[role=menuitemradio]');
        radios[list.findIndex((s) => s.key === wanted)].focus();
        subject.pick(wanted);
      })}
    </>
  );
}
