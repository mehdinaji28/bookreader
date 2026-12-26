import { useEffect, useImperativeHandle, useRef, useState } from 'react';
import { flushSync } from 'react-dom';
import { FiAlertCircle, FiCheck, FiPlus, FiSquare } from 'react-icons/fi';
import useGlossary, { sameTerm, useMismatches, useSuggestion } from '../lib/useGlossary';
import { fa } from '../lib/ui';
import { Sparkle } from './ParagraphTools';
import './Glossary.css';

const TABS = [['candidate', 'برای تأیید'], ['approved', 'تأییدشده'], ['rejected', 'ردشده']];

const NO_ROWS = {
  candidate: ['چیزی برای تأیید نمانده است', 'معادل‌های تأییدشده از ترجمهٔ بعدی به کار می‌روند.'],
  approved: ['هنوز معادلی تأیید نکرده‌اید', 'معادل‌ها را از «برای تأیید» تأیید کنید.'],
  rejected: ['اصطلاح ردشده‌ای نیست', 'اصطلاحی که رد کنید در بررسی دوباره برنمی‌گردد.'],
};

// What fills the sheet while the glossary holds no term.
const BLANK = {
  empty: ['هنوز اصطلاحی در این واژه‌نامه نیست', 'برنامه می‌تواند نام‌ها، مخفف‌ها و عبارت‌های پرتکرار کتاب را پیدا کند. این کار متن کل کتاب را روی همین رایانه می‌خواند، پس نام‌های ادامهٔ کتاب هم در فهرست می‌آیند.'],
  scan: ['در حال خواندن متن کتاب', 'اصطلاح‌ها پس از پایان بررسی یک‌جا می‌آیند. می‌توانید به «خواندن» برگردید؛ بررسی ادامه پیدا می‌کند.'],
  stopped: ['بررسی متوقف شد', 'چون بررسی کامل نشد، چیزی به فهرست اضافه نشد. می‌توانید دوباره شروع کنید یا اصطلاح را خودتان بیفزایید.'],
  none: ['اصطلاح پرتکراری پیدا نشد', 'جست‌وجوی خودکار برای متن انگلیسی ساخته شده است. اگر کتاب کوتاه است یا زبان دیگری دارد، اصطلاح‌ها را با «افزودن اصطلاح» وارد کنید.'],
};

// Persian and Arabic keyboards write these two letters differently.
const searchable = text => text.toLowerCase().replace(/ي/g, 'ی').replace(/ك/g, 'ک').trim();

function Blank({ text: [title, body], children }) {
  return <div className="blank"><b>{title}</b><p>{body}</p>{children}</div>;
}

function Reason({ message }) {
  return message.includes('ollama serve')
    ? <>ارتباط با Ollama برقرار نشد. در ترمینال <code dir="ltr">ollama serve</code> را اجرا کنید.</> : <bdi>{message}</bdi>;
}

function Failure({ outcome, kept }) {
  return <div className="glossary-alert" role="alert"><span>
    <b>{outcome.work === 'scan' ? 'بررسی کتاب کامل نشد.' : 'پیشنهاد معادل کامل نشد.'}</b>{' '}
    <Reason message={outcome.message} />{' '}
    {outcome.work === 'suggest' ? 'معادل‌هایی که تا اینجا آمده‌اند ذخیره شده‌اند.' : kept && 'فهرست قبلی حفظ شد.'}
  </span></div>;
}

export default function Glossary({ ref, docId, visible, language, languageLabel, model, onSuggesting, onPlace }) {
  const glossary = useGlossary({ docId, language, model, visible });
  const { terms, drafts, form, problem, busy, work, progress, outcome, listed, missing, start } = glossary;
  const [tab, setTab] = useState('candidate');
  const [query, setQuery] = useState('');
  const [adding, setAdding] = useState(false);
  const [openTerm, setOpenTerm] = useState(null); // the term whose paragraphs are listed
  const mismatches = useMismatches({ docId, language, terms, shown: visible && tab === 'approved' });
  const tabs = useRef(null);
  const addButton = useRef(null);
  const sourceField = useRef(null);
  const targetField = useRef(null);
  const askButton = useRef(null);
  const targetDir = ['fa', 'ar'].includes(language) ? 'rtl' : 'ltr';

  const { ask, start: startAsking, cancel: stopAsking } = useSuggestion({ docId, language, model, onAnswer(target, arrived) {
    const waiting = document.activeElement === askButton.current;
    flushSync(() => {
      glossary.setForm({ ...form, target });
      arrived();
    });
    // The user waited at the button: go on to the text, ready to be changed or approved.
    if (!waiting) return;
    targetField.current.focus();
    targetField.current.select();
  } });
  const asking = ask?.state === 'asking';

  // What the user writes or selects goes before a suggestion that is still on its way.
  function editForm(part) {
    stopAsking();
    glossary.clearFormProblem();
    glossary.setForm({ ...form, ...part });
  }

  useImperativeHandle(ref, () => ({
    hasUnsavedEdits: glossary.hasUnsavedEdits,
    saveEdits: glossary.saveEdits,
    // Text the reader selected goes into one field of the form. The other field keeps its text,
    // so a term and its translation can be picked one after the other.
    compose(part) {
      const next = { ...form, ...part };
      flushSync(() => {
        editForm(part);
        setAdding(true);
      });
      (next.source.trim() ? targetField : sourceField).current.focus();
    },
  }));

  const suggesting = work === 'suggest';
  const modelBusy = suggesting || asking;
  useEffect(() => {
    onSuggesting(modelBusy);
    return () => onSuggesting(false);
  }, [modelBusy, onSuggesting]);

  useEffect(() => {
    if (adding) sourceField.current?.focus();
  }, [adding]);

  const all = terms ?? [];
  const hasList = all.length > 0;
  const value = term => drafts[term.id] ?? term.target;
  const inTab = state => all.filter(term => term.state === state);
  const waiting = inTab('candidate');
  const empty = waiting.filter(term => !value(term).trim()).length;
  const wanted = searchable(query);
  // A row that is being written stays in view, whatever its text becomes.
  const rows = inTab(tab).filter(term => !wanted || term.id in drafts
    || searchable(term.source).includes(wanted) || searchable(term.target).includes(wanted));
  const twin = form.source.trim() && all.find(term => sameTerm(term.source, form.source));
  const failed = outcome?.result === 'failed' ? outcome : null;
  const lost = problem && problem.id !== 'form' && !rows.some(term => term.id === problem.id) && problem;
  const complete = form.source.trim() && form.target.trim() && !twin;

  // The row leaves this list, so the focus moves on before its button disappears.
  function leaveRow(event, term, action) {
    const row = event.target.closest('li');
    const next = row.nextElementSibling ?? row.previousElementSibling;
    (next?.querySelector('input') ?? tabs.current.querySelector('[aria-pressed="true"]')).focus();
    glossary.act(term, action);
  }

  function submitRow(event, term) {
    event.preventDefault();
    if (busy.includes(term.id) || !value(term).trim()) return;
    if (term.state === 'candidate') leaveRow(event, term, 'approve');
    else if (term.id in drafts) saveRow(event, term);
  }

  function saveRow(event, term) {
    event.target.closest('li').querySelector('input').focus();
    glossary.act(term, 'save');
  }

  function openForm() {
    if (!adding) glossary.clearFormProblem(); // from a request that failed after the form was closed
    setAdding(true);
  }

  function closeForm() {
    setAdding(false);
    stopAsking();
    glossary.clearFormProblem();
    glossary.setForm({ source: '', target: '' });
    addButton.current.focus();
  }

  async function submitForm(event) {
    event.preventDefault();
    if (!complete || busy.includes('form')) return;
    if (!await glossary.add()) return;
    setTab('approved');
    setQuery('');
    setAdding(false);
    addButton.current?.focus();
  }

  function showTwin() {
    setTab(twin.state);
    setQuery(twin.source);
    closeForm();
  }

  // One line under the form: a problem, or what the model is doing.
  let formNote = null;
  let formProblem = true;
  if (twin) formNote = <>این اصطلاح از قبل در فهرست هست. <button type="button" className="go" onClick={showTwin}>نمایش آن</button></>;
  else if (problem?.id === 'form') formNote = problem.message;
  else if (ask?.state === 'failed') formNote = <Reason message={ask.message} />;
  else {
    formProblem = false;
    if (asking) formNote = 'در حال پیشنهاد معادل… اگر خودتان بنویسید، پیشنهاد کنار می‌رود.';
    else if (ask && ask.target === form.target) {
      formNote = 'پیشنهاد مدل است. اگر لازم است ویرایشش کنید. برای پیشنهاد تازه، معادل را پاک کنید.';
    }
  }

  function note(term) {
    if (problem?.id === term.id) return <span className="note bad" role="alert">{problem.message}</span>;
    const changed = term.id in drafts;
    let text = '';
    if (term.state === 'approved' && changed) text = 'ذخیره نشده';
    else if (term.origin === 'manual') text = 'افزودهٔ شما';
    else if (term.state === 'candidate') {
      if (value(term)) text = term.suggested && !changed ? 'پیشنهاد مدل' : '';
      else if (missing.includes(term.id)) text = 'پیشنهادی نیامد؛ خودتان بنویسید';
      else if (suggesting) text = 'در نوبت پیشنهاد';
    }
    return <span className="note">{text}</span>;
  }

  function actions(term) {
    const locked = busy.includes(term.id);
    const unwritten = !value(term).trim();
    if (term.state === 'candidate') return <>
      <button type="button" className="yes" disabled={locked || unwritten} onClick={e => leaveRow(e, term, 'approve')}>تأیید</button>
      <button type="button" className="no" disabled={locked} onClick={e => leaveRow(e, term, 'reject')}>رد</button>
    </>;
    if (term.state === 'rejected') return <button type="button" className="no" disabled={locked}
      onClick={e => leaveRow(e, term, 'restore')}>بازگرداندن</button>;
    if (term.id in drafts) return <>
      <button type="button" className="yes" disabled={locked || unwritten} onClick={e => saveRow(e, term)}>ذخیره</button>
      <button type="button" className="no" disabled={locked} onClick={e => {
        e.target.closest('li').querySelector('input').focus();
        glossary.type(term, undefined);
      }}>برگرداندن</button>
    </>;
    return <button type="button" className="no" disabled={locked} onClick={e => leaveRow(e, term, 'reject')}>کنار گذاشتن</button>;
  }

  function places(term) {
    const found = term.state === 'approved' && !(term.id in drafts) && mismatches.of(term);
    if (!found) return null;
    const open = openTerm === term.id;
    return <>
      <button type="button" className="stale" aria-expanded={open} onClick={() => setOpenTerm(open ? null : term.id)}>
        <FiAlertCircle size={14} aria-hidden="true" />{fa(found.count)} بند ترجمه‌شده هنوز این معادل را ندارد</button>
      {open && <ul className="places" aria-label="بندهای بدون این معادل">
        {found.places.map(place => <li key={place.paragraph_id}>
          <span className="meta">صفحهٔ {fa(place.page)}</span>
          <p dir={targetDir}>{place.text}</p>
          <button type="button" className="go" aria-label={'رفتن به بند در صفحهٔ ' + fa(place.page)}
            onClick={() => onPlace(place)}>رفتن به بند</button></li>)}
        {found.count > found.places.length && <li className="meta">
          و {fa(found.count - found.places.length)} بند دیگر در ادامهٔ کتاب</li>}
      </ul>}
    </>;
  }

  function row(term) {
    return <li key={term.id} className="term" aria-busy={busy.includes(term.id)}>
      <form className="line" onSubmit={e => submitRow(e, term)}>
        <div className="what">
          <span className="name"><bdi className="source">{term.source}</bdi>
            {term.count && <span className="meta">{fa(term.count)} بار · از صفحهٔ {fa(term.first_page)}</span>}</span>
          {term.example && <span className="example" dir="auto" title={term.example}>{term.example}</span>}
        </div>
        <div className="answer">
          <input className="field" dir={targetDir} aria-label={'معادل ' + term.source} placeholder="معادل را بنویسید"
            autoComplete="off" value={value(term)} readOnly={term.state === 'rejected'}
            onChange={e => glossary.type(term, e.target.value)} />
          {note(term)}
        </div>
        <div className="acts">{actions(term)}</div>
      </form>
      {places(term)}
    </li>;
  }

  // ─── The bar: what the main button does now, and one short text ───
  let main = null;
  let status = '';
  const finished = hasList && !work && !waiting.length;
  if (work) main = { label: <><FiSquare size={12} fill="currentColor" aria-hidden="true" />توقف</>, run: glossary.stop };
  else if (terms && !hasList) {
    main = { label: outcome ? 'بررسی دوباره' : 'پیدا کردن اصطلاح‌ها', run: () => start('scan') };
    if (!outcome) status = 'بدون مدل و بدون اینترنت';
  } else if (hasList && waiting.length) {
    if (empty) main = { run: () => start('suggest'),
      label: failed?.work === 'suggest' ? 'تلاش دوباره' : `پیشنهاد معادل برای ${fa(empty)} اصطلاح` };
    status = fa(waiting.length) + ' اصطلاح منتظر تأیید شما';
    if (listed && listed.found > listed.shown) {
      status += ` · ${fa(listed.shown)} از ${fa(listed.found)} مورد پرتکرار در فهرست آمد`;
    }
  }
  if (hasList && outcome?.work === 'scan' && outcome.result === 'stopped') status = 'بررسی متوقف شد. فهرست تغییر نکرد.';
  const [done, total] = progress ? [progress.page ?? progress.done, progress.total] : [0, 0];
  const doing = !progress ? 'در حال شروع…' : work === 'scan' ? `صفحهٔ ${fa(done)} از ${fa(total)}`
    : `در حال پیشنهاد معادل · ${fa(done)} از ${fa(total)}`;

  let sheet;
  if (!terms) {
    sheet = glossary.loadError
      ? <Blank text={['واژه‌نامه باز نشد', glossary.loadError]}>
        <button type="button" className="outlined" onClick={glossary.reload}>تلاش دوباره</button></Blank>
      : <div className="blank" role="status">در حال دریافت…</div>;
  } else if (!hasList) {
    sheet = <Blank text={BLANK[work === 'scan' ? 'scan' : ['stopped', 'none'].includes(outcome?.result) ? outcome.result : 'empty']} />;
  } else {
    sheet = <>
      <ul className="terms" aria-label="اصطلاح‌ها">{rows.map(row)}</ul>
      {!rows.length && <Blank text={wanted ? ['چیزی پیدا نشد', 'عبارت دیگری را جست‌وجو کنید.'] : NO_ROWS[tab]} />}
    </>;
  }

  return <main hidden={!visible} className="glossary">
    <div className="title wide">
      <div>
        <h1>واژه‌نامهٔ این کتاب</h1>
        <p>معادل‌هایی که تأیید می‌کنید در ترجمه‌های بعدی همین کتاب به کار می‌روند.</p>
      </div>
      <div className="title-actions">
        {hasList && <button type="button" className="quiet" disabled={Boolean(work)} onClick={() => start('scan')}>بررسی دوبارهٔ کتاب</button>}
        <button ref={addButton} type="button" className="outlined" disabled={!terms} aria-expanded={adding} onClick={openForm}>
          <FiPlus size={16} className="text-accent" aria-hidden="true" />افزودن اصطلاح</button>
      </div>
    </div>

    {hasList && <div className="filters wide">
      <div ref={tabs} className="tabs" role="group" aria-label="نمایش">
        {TABS.map(([state, label]) => <button key={state} type="button" aria-pressed={tab === state}
          onClick={() => setTab(state)}>{label} · {fa(inTab(state).length)}</button>)}
      </div>
      <input className="field search" type="search" aria-label="جست‌وجو در واژه‌نامه" placeholder="جست‌وجو در اصطلاح یا معادل"
        value={query} onChange={e => setQuery(e.target.value)} />
    </div>}

    <div className="paper wide">
      {adding && <form className="add" aria-label="افزودن اصطلاح" onSubmit={submitForm}>
        <label>اصطلاح در متن کتاب
          <input ref={sourceField} className="field" dir="auto" autoComplete="off" maxLength={120} value={form.source}
            aria-invalid={Boolean(twin)} aria-describedby="term-problem"
            onChange={e => editForm({ source: e.target.value })} /></label>
        <div className="asked">
          <label htmlFor="term-target">معادل {languageLabel}</label>
          <div>
            <input ref={targetField} id="term-target" className="field" dir={targetDir} autoComplete="off" maxLength={200}
              placeholder="معادل را بنویسید" value={form.target} aria-describedby="term-problem"
              onChange={e => editForm({ target: e.target.value })} />
            {/* One button element for every step, so the keyboard focus stays on it. */}
            <button ref={askButton} type="button" className="outlined"
              disabled={!asking && Boolean(!form.source.trim() || form.target.trim() || twin)}
              onClick={() => (asking ? stopAsking() : startAsking(form.source, form.paragraph))}>
              {asking ? <><FiSquare size={12} fill="currentColor" aria-hidden="true" />توقف</>
                : <><Sparkle size={15} className="text-accent" aria-hidden="true" />
                  {ask?.state === 'failed' ? 'تلاش دوباره' : 'پیشنهاد معادل'}</>}</button>
          </div>
        </div>
        <div>
          <button className="primary" disabled={!complete}>افزودن و تأیید</button>
          <button type="button" className="no" onClick={closeForm}>انصراف</button>
        </div>
        <span id="term-problem" className={'add-note' + (formNote && formProblem ? ' bad' : '')}
          role={formNote && formProblem ? 'alert' : 'status'}>{formNote}</span>
      </form>}
      {failed && <Failure outcome={failed} kept={hasList} />}
      {lost && <div className="glossary-alert" role="alert">{lost.message}</div>}
      {terms && glossary.loadError && <div className="glossary-alert" role="alert">
        فهرست تازه نشد. {glossary.loadError}
        <button type="button" className="go" onClick={glossary.reload}>تلاش دوباره</button></div>}
      {tab === 'approved' && mismatches.error && <div className="glossary-alert" role="alert">
        بندهای ناهماهنگ بررسی نشدند. {mismatches.error}
        <button type="button" className="go" onClick={mismatches.retry}>تلاش دوباره</button></div>}
      {sheet}
    </div>

    <div className="glossary-bar wide" role="region" aria-label="نوار واژه‌نامه">
      <div>
        {/* One button element for every step, so the keyboard focus stays on it. */}
        {main && <button type="button" className="primary" onClick={main.run}>{main.label}</button>}
        {work && <span className="count" role="status">{doing}
          <span className="track" aria-hidden="true"><span style={{ width: (total ? 100 * done / total : 0) + '%' }} /></span></span>}
        {!work && status && <span className="bar-text" role="status">{status}</span>}
        {finished && <span className="bar-done" role="status"><FiCheck size={16} aria-hidden="true" />همهٔ اصطلاح‌ها بررسی شدند</span>}
      </div>
      {hasList && tab === 'candidate' && waiting.length > 0 && <span className="tip"><kbd>Enter</kbd> تأیید و رفتن به بعدی</span>}
    </div>
  </main>;
}
