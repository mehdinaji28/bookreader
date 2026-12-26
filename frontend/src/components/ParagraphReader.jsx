import { useCallback, useEffect, useEffectEvent, useImperativeHandle, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { FiCheck, FiCopy, FiEdit3, FiMaximize, FiRotateCw, FiSquare } from 'react-icons/fi';
import useParagraphs, { readable, translatable } from '../lib/useParagraphs';
import { fa } from '../lib/ui';
import { changeVersion, recordPosition, errorMessage } from '../services/api';
import ConfirmDialog from './ConfirmDialog';
import ReadingDialog from './ReadingDialog';
import PdfGuide from './PdfGuide';
import PdfTable from './PdfTable';
import PageMenu from './PageMenu';
import ParagraphTools, { Sparkle } from './ParagraphTools';
import Segmented from './Segmented';
import './ParagraphReader.css';

// Opening the editor without changing the text leaves nothing to save.
const unsaved = draft => draft.value !== draft.original;

export default function ParagraphReader(props) {
  const [drafts, showDrafts] = useState({});
  // The ref is the current truth between renders and survives a language change.
  const latestDraftsRef = useRef(drafts);
  const setDrafts = update => {
    latestDraftsRef.current = update(latestDraftsRef.current);
    showDrafts(latestDraftsRef.current);
  };
  const savingRef = useRef(Promise.resolve());
  // One position queue per open book: a language change must not start a second one.
  const positionRef = useRef({ pending: Promise.resolve(), timer: null, target: null, unsent: false });
  const [preload, setPreload] = useState(false);
  // The source selection belongs to the document, not the language-specific stream.
  const [active, setActive] = useState(props.initialParagraph || '');
  return <Reader key={props.language} {...props} drafts={drafts} setDrafts={setDrafts}
    latestDraftsRef={latestDraftsRef} savingRef={savingRef} positionRef={positionRef}
    active={active} setActive={setActive} preload={preload} setPreload={setPreload} />;
}

function Reader({ ref, drafts, setDrafts, latestDraftsRef, savingRef, positionRef, ...props }) {
  const { page, pageData, loading, language, onSelect, onPage, mode, swapped, view, setView } = props;
  const { preload, setPreload } = props;
  const { rows, targets, count, complete, busy, error, errorId, stop, change, prefetching,
    ready, retry, translate } = useParagraphs(props);
  const { active, setActive } = props;
  const { onWorking } = props;
  const working = Boolean(busy || prefetching);
  useEffect(() => {
    onWorking(working);
    return () => onWorking(false);
  }, [working, onWorking]);
  const [replacement, setReplacement] = useState(null);
  const [notice, setNotice] = useState(null);
  useEffect(() => {
    if (!notice?.brief) return undefined;
    const timer = setTimeout(() => setNotice(null), 4000);
    return () => clearTimeout(timer);
  }, [notice]);
  const container = useRef(null);
  const [fitPage, setFitPage] = useState(false);
  const pendingJump = useRef('');
  const pressing = useRef(false);
  // A PDF page has an image. While the page loads, the book keeps its shape.
  const hasImage = pageData ? Boolean(pageData.image) : props.pdf;
  const image = mode === 'side' && hasImage && view === 'image';
  const empty = !loading && ready && !rows.length;
  const draftKey = row => language + ':' + row.paragraph_id;
  const draft = row => drafts[draftKey(row)];
  const editing = rows.some(r => draft(r));
  const pageDrafts = rows.filter(r => draft(r) && !draft(r).single);
  const editor = rows.find(row => draft(row)?.single);
  const prose = targets.filter(r => r.block_kind !== 'table');
  const stopped = targets.some(r => r.state === 'stopped' || r.state === 'failed');
  const disabled = busy || !targets.length || editing || loading;
  const selected = rows.find(row => row.paragraph_id === active)?.paragraph_id;
  const runningId = !busy?.action && !busy?.background ? busy?.id : null;
  // An error of one paragraph is shown under it, any other error above the sheet.
  const failedId = error && rows.some(r => r.paragraph_id === errorId) ? errorId : null;
  const { docId } = props;
  const translationDir = ['fa', 'ar'].includes(language) ? 'rtl' : 'ltr';

  // Serialize writes so a slow previous page cannot overwrite the final selection.
  const sendPosition = useCallback(() => {
    const queue = positionRef.current;
    const { page: number, paragraph } = queue.target;
    clearTimeout(queue.timer);
    queue.unsent = false;
    queue.pending = queue.pending.catch(() => {}).then(() => recordPosition(docId, number, paragraph));
    return queue.pending;
  }, [docId, positionRef]);
  useEffect(() => {
    if (!ready || loading || !pageData) return;
    let current = true;
    const queue = positionRef.current;
    queue.target = { page, paragraph: selected };
    queue.unsent = true;
    queue.timer = setTimeout(() => {
      sendPosition().catch(err => {
        if (current) setNotice({ page, message: errorMessage(err) });
      });
    }, image && selected ? 180 : 0);
    // An unsent target stays in the queue, so leaving right now still records it.
    return () => { current = false; clearTimeout(queue.timer); };
  }, [page, pageData, ready, loading, selected, image, positionRef, sendPosition]);

  useImperativeHandle(ref, () => ({
    // Record the last position, with one more try if that fails.
    flushPosition: () => {
      const queue = positionRef.current;
      return (queue.unsent ? sendPosition() : queue.pending).catch(sendPosition);
    },
    hasUnsavedEdits: () => Object.values(latestDraftsRef.current).some(unsaved),
    saveEdits,
    stop,
    // Bring one paragraph of any page into view and give it the focus.
    show: (id, number) => {
      if (number === page && rows.some(r => r.paragraph_id === id)) jump(id);
      else openAt(id, number);
    },
    translate: () => { if (!disabled && !complete) translate(); },
  }));

  useEffect(() => {
    container.current?.scrollTo(0, 0);
  }, [page]);

  function openAt(id, number) {
    pendingJump.current = id;
    setActive(id);
    onPage(number);
  }

  function jump(id) {
    const row = container.current?.querySelector('[data-pid="' + id + '"]');
    if (!row) return;
    setActive(id);
    row.focus({ preventScroll: true });
    const scroller = container.current;
    scroller.scrollTop = row.offsetTop - Math.max(0, (scroller.clientHeight - row.offsetHeight) / 2);
  }
  const restoreSelection = useEffectEvent(() => {
    if (image) {
      if (pendingJump.current || selected) jump(pendingJump.current || selected);
      pendingJump.current = '';
      return;
    }
    if (pendingJump.current) {
      container.current?.querySelector('[data-pid="' + pendingJump.current + '"]')?.focus();
      pendingJump.current = '';
    }
    container.current?.querySelector('.pair.active')?.scrollIntoView({ block: 'nearest' });
  });
  useEffect(() => {
    if (ready && !loading) restoreSelection();
  }, [mode, ready, page, image, loading]);

  // Work on the whole page can fail at a paragraph out of sight. Its error comes into view
  // once; the focus stays where it is. The dialog of one paragraph shows its own error.
  const showFailure = useEffectEvent(() => {
    if (!editor) container.current?.querySelector('.pair-error')?.scrollIntoView({ block: 'nearest' });
  });
  const failureShown = useRef(false);
  useEffect(() => {
    if (!error) failureShown.current = false;
    else if (failedId && !failureShown.current) {
      failureShown.current = true;
      showFailure();
    }
  }, [failedId, error]);

  function updateDraft(row, value, single = false) {
    setDrafts(old => {
      const next = { ...old };
      const key = draftKey(row);
      if (value === undefined) delete next[key];
      else next[key] = { revision: old[key]?.revision ?? row.revision, value,
        original: old[key]?.original ?? row.text,
        single: old[key]?.single ?? single };
      return next;
    });
  }

  // One save at a time: leaving the book waits for a save that is already running.
  function queueSave(work) {
    const result = savingRef.current.then(work);
    savingRef.current = result.catch(() => {});
    return result;
  }

  function finishDraft(key, submitted, revision) {
    setDrafts(old => {
      if (!old[key]) return old;
      const next = { ...old };
      if (old[key] === submitted) delete next[key];
      else next[key] = { ...old[key], revision, original: submitted.value };
      return next;
    });
  }

  // Edits can belong to other pages and languages, so this works from the drafts alone.
  function saveEdits() {
    return queueSave(async () => {
      let saved = false;
      try {
        for (const [key, submitted] of Object.entries(latestDraftsRef.current)) {
          if (!unsaved(submitted)) continue;
          if (!submitted.value.trim()) throw new Error('متن یکی از ویرایش‌ها خالی است.');
          const split = key.indexOf(':');
          const entry = await changeVersion(docId, key.slice(split + 1), {
            action: 'edit', text: submitted.value, revision: submitted.revision,
            target_lang: key.slice(0, split), model: props.model,
          });
          finishDraft(key, submitted, entry.revision);
          saved = true;
        }
      } finally {
        if (saved) retry();
      }
    });
  }

  const save = row => queueSave(() => saveDraft(row));

  async function saveDraft(row) {
    const key = draftKey(row);
    const submitted = latestDraftsRef.current[key];
    if (!submitted) return true;
    const { value, revision } = submitted;
    if (!value.trim()) return false;
    const entry = value === row.text ? row : await change({ ...row, revision }, 'edit', value);
    if (!entry) return false;
    finishDraft(key, submitted, entry.revision);
    return true;
  }

  async function savePage() {
    for (const row of rows) if (draft(row) && !await save(row)) break;
  }

  async function refinePage() {
    for (const row of prose) {
      if (row.kind === 'edited') continue;
      if (!await change(row, 'refine')) break;
    }
  }

  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      setNotice({ page, message: 'کپی شد', brief: true });
    } catch { setNotice({ page, message: 'متن را انتخاب و کپی کنید.' }); }
  }

  function selectText(event) {
    if (event.target.closest('button,textarea')) return;
    const selection = window.getSelection();
    const text = selection?.toString().trim();
    if (!text || !selection.rangeCount) return;
    // Text without a translation shows its source, also in the place of the translation.
    const row = rows.find(r => r.paragraph_id === event.target.closest('[data-pid]')?.dataset.pid);
    const shown = row?.text || (row?.block_kind !== 'table' && row?.partial);
    const translated = Boolean(shown && event.target.closest('.destination') && !event.target.closest('.reading-src'));
    onSelect(text, translated, row?.source);
  }

  function resume(row) {
    setActive(row.paragraph_id);
    translate(row.paragraph_id, 'resume', { [row.paragraph_id]: row.revision });
  }

  function activate(row) {
    setActive(row.paragraph_id);
    if (translatable(row) && !row.text && !busy && ['pending', 'queued', 'translating'].includes(row.state)) {
      translate(row.paragraph_id);
    }
  }

  function restart(row) {
    // Keep the versions the reader saw, even if a refresh finishes during confirmation.
    const revisions = Object.fromEntries((row ? [row] : targets).map(r => [r.paragraph_id, r.revision]));
    const request = { id: row?.paragraph_id, page, revisions };
    if (!row || row.text) setReplacement(request);
    else confirmRestart(request);
  }

  function confirmRestart(request) {
    if (request.page !== page) return;
    if (request.id) setActive(request.id);
    translate(request.id, 'restart', request.revisions);
  }

  // The focus comes with the mouse press. Selecting the paragraph then could move it from
  // under the pointer before the release, and the click would be lost.
  function press() {
    pressing.current = true;
    setTimeout(() => { pressing.current = false; });
  }

  // The pressed button may disappear with its work. The paragraph keeps the focus.
  function act(row, work) {
    container.current.querySelector('[data-pid="' + row.paragraph_id + '"]').focus({ preventScroll: true });
    work();
  }

  function toolsFor(row, inBar) {
    const translating = busy?.id === row.paragraph_id && !busy.action;
    if (!row.text || !readable(row) || draft(row) || translating) return null;
    return <ParagraphTools row={row} translatable={translatable(row)} busy={!!busy} inBar={inBar} actions={{
      undo: () => act(row, () => change(row, 'undo')),
      edit: () => act(row, () => updateDraft(row, row.text, true)),
      refine: () => act(row, () => change(row, 'refine')),
      copy: () => copy(row.text),
      restart: () => act(row, () => restart(row)),
    }} />;
  }

  // The status of a paragraph stands under it, selected or not.
  function stateView(row) {
    const id = row.paragraph_id;
    // A new translation under an open text box would make its typed text impossible to save.
    const interrupted = ['failed', 'stopped'].includes(row.state) && !draft(row);
    if (busy?.id === id) {
      if (row.partial && !busy.action) return null;
      return <div className="pair-state">{busy.action === 'refine' ? 'در حال روان‌سازی…' : busy.action ? 'در حال ذخیره…' :
        row.state === 'translating' ? 'در حال ترجمه…' : 'در صف ترجمه'}</div>;
    }
    const message = failedId === id && !editor ? error : '';
    const buttons = <>
      {interrupted && <button type="button" disabled={!!busy} onClick={() => act(row, () => resume(row))}>
        {row.partial ? 'ادامه' : 'تلاش دوباره'}</button>}
      {interrupted && <button type="button" disabled={!!busy} onClick={() => act(row, () => restart(row))}>از اول</button>}
      {!interrupted && message && <button type="button" onClick={() => act(row, retry)}>بازخوانی</button>}
    </>;
    if (message) return <div role="alert" className="pair-error">
      <b>{interrupted && row.state === 'failed' ? 'ترجمه کامل نشد.' : 'انجام نشد.'}</b>{' '}
      {message.split('ollama serve').flatMap((part, i) => i ? [<code key={i} dir="ltr">ollama serve</code>, part] : [part])}
      {interrupted && row.text && row.state === 'failed' && ' متن قبلی حفظ شد.'}
      <div className="pair-state">{buttons}</div>
    </div>;
    if (interrupted) return <div className={'pair-state' + (row.state === 'failed' ? ' bad' : '')}>
      {row.state === 'stopped' ? 'متوقف شد' : row.text ? 'ترجمهٔ این بند کامل نشد. متن قبلی حفظ شد.' : 'ترجمه کامل نشد'}
      {buttons}
    </div>;
    if (row.block_kind === 'table' && !row.text && translatable(row)) return <div className="pair-state">
      <button type="button" disabled={!!busy} onClick={() => act(row, () => activate(row))}>ترجمهٔ جدول</button></div>;
    return null;
  }

  function editView(row, i) {
    return <div>
      <label><span>بند {fa(i + 1)}</span>
        <textarea aria-label={'ویرایش بند ' + fa(i + 1)} dir="auto" rows={2} className="reading-fa"
          value={draft(row).value} onChange={e => updateDraft(row, e.target.value)} /></label>
      <div className="pair-state">
        <button type="button" disabled={!!busy || !draft(row).value.trim()} onClick={() => act(row, () => save(row))}>ذخیرهٔ ویرایش</button>
        <button type="button" onClick={() => act(row, () => updateDraft(row))}>انصراف</button>
      </div>
      {stateView(row)}
    </div>;
  }

  function translationView(row, originalTable) {
    const live = busy?.id === row.paragraph_id && !busy.action;
    if (row.block_kind === 'table') {
      if (row.translated_cells) return <PdfTable row={row} translationDir={translationDir} />;
      // Where the original is not beside or above it, the table keeps its own form.
      return (image || mode === 'only') && originalTable;
    }
    const partial = live || !row.text ? row.partial : '';
    if (!partial && (live || !row.text)) return <div role="img" aria-label="ترجمه نشده" className="ghost">
      <i /><i style={{ width: 35 + row.source.length % 50 + '%' }} /></div>;
    return <div dir={translationDir} className={'reading-fa ' + row.block_kind}>
      {partial || row.kind === 'edited' ?
        <span className={'whitespace-pre-wrap' + (live ? ' live' : '')}>{partial || row.text}</span>
        : <ReactMarkdown disallowedElements={['img']}>{row.text}</ReactMarkdown>}
    </div>;
  }

  function rowView(row, i) {
    const id = row.paragraph_id;
    const table = row.block_kind === 'table';
    const originalTable = table && <PdfTable row={row} image={pageData?.image} />;
    const before = row.pages.findLast(n => n < page);
    const after = row.pages.find(n => n > page);
    const link = (number, text) => number && <button type="button" className="shared"
      onClick={() => openAt(id, number)}>{text} صفحهٔ {fa(number)}</button>;
    const source = <div className="cell origin" key="source">
      {table ? originalTable :
        <div dir="auto" className={'reading-src whitespace-pre-wrap ' + row.block_kind}>{row.source}</div>}
    </div>;
    const destination = <div className="cell destination" key="translation">
      {link(before, 'ادامه از')}
      {!readable(row) ? originalTable || <pre dir="auto" className="reading-src whitespace-pre-wrap">{row.source}</pre> :
        draft(row) && !draft(row).single ? editView(row, i) : <>
          {translationView(row, originalTable)}
          {['failed', 'stopped'].includes(row.state) && row.text && row.partial && busy?.id !== id && <details>
            <summary>پیش‌نویس نیمه‌کاره</summary>{row.partial}</details>}
          {stateView(row)}
        </>}
      {link(after, 'ادامه در')}
    </div>;
    const single = image || mode === 'only' || (mode === 'inter' && table && !readable(row));
    return <section key={id} data-pid={id} tabIndex={0} aria-label={'بند ' + fa(i+1)}
      className={'pair' + (active === id ? ' active' : '') + (busy?.id === id ? ' running' : '')}
      onMouseDown={press}
      onFocus={() => { if (!pressing.current) setActive(id); }}
      onClick={e => {
        setActive(id);
        if (!e.target.closest('button,textarea,summary,a') && !window.getSelection()?.toString().trim()) activate(row);
      }}
      onKeyDown={e => {
        if (e.key === 'Enter' && e.target === e.currentTarget) { e.preventDefault(); activate(row); }
      }}>
      {single ? destination : swapped && mode === 'side' ? [destination, source] : [source, destination]}
      {active === id && toolsFor(row)}
    </section>;
  }

  const spread = mode === 'side' && !image;
  const translatedLabel = 'ترجمهٔ ' + props.languageLabel;
  const heads = mode === 'inter' ? ['متن اصلی و ' + translatedLabel] : !spread ? [translatedLabel] :
    swapped ? [translatedLabel, 'متن اصلی'] : ['متن اصلی', translatedLabel];

  // The bar: what the main button does now, and one short text about the page.
  const total = fa(targets.length);
  const received = ready && !loading;
  const saving = Boolean(busy?.action) && busy.action !== 'refine';
  const position = busy && !busy.action ? targets.findIndex(r => r.paragraph_id === busy.id) : -1;
  const finished = received && complete && !busy && !pageDrafts.length;
  const stoppable = busy && !saving;
  const translating = received && targets.length > 0 && !complete;
  let status = '';
  if (busy?.action) status = saving ? 'در حال ذخیره…' : 'در حال روان‌سازی…';
  else if (busy && busy.number !== page) status = 'صفحهٔ ' + fa(busy.number) + ' در حال ترجمه';
  else if (busy) status = position < 0 ? 'در صف ترجمه' : 'بند ' + fa(position + 1) + ' از ' + total + ' در حال ترجمه';
  else if (loading || (!ready && !error)) status = 'در حال دریافت…';
  else if (pageDrafts.length) status = fa(pageDrafts.length) + ' بند در حال ویرایش';
  else if (ready && targets.length && !complete) {
    const share = fa(count) + ' از ' + total + ' بند';
    status = !stopped ? share + ' ترجمه شده' : (targets.some(r => r.state === 'failed') ? 'ناتمام · ' : 'متوقف · ') + share;
  }

  const untouched = complete && !editing && !busy;
  const pageActions = [
    { label: 'کپی ترجمهٔ صفحه', icon: FiCopy, disabled: !count,
      onSelect: () => copy(rows.map(r => readable(r) ? r.text : r.source).filter(Boolean).join('\n\n')) },
    { label: 'ویرایش صفحه', icon: FiEdit3, disabled: !untouched || !prose.length,
      onSelect: () => prose.forEach(r => updateDraft(r, r.text)) },
    { label: 'روان‌سازی صفحه', hint: 'بندهای ویرایش‌شده حفظ می‌شوند', icon: Sparkle,
      disabled: !untouched || prose.every(r => r.kind === 'edited'), onSelect: refinePage },
    { label: 'ترجمهٔ دوبارهٔ صفحه…', icon: FiRotateCw, disabled: !untouched, separated: true, onSelect: () => restart() },
  ];
  const menuNote = !complete ? 'کارهای خاکستری پس از کامل شدن ترجمهٔ صفحه فعال می‌شوند.' :
    editing ? 'کارهای خاکستری پس از بستن ویرایش‌ها فعال می‌شوند.' :
    busy ? 'کارهای خاکستری پس از پایان کار فعلی فعال می‌شوند.' : '';
  const selectedRow = rows.find(r => r.paragraph_id === selected);

  return <div className="paragraph-reader">
    <div className="reader-top">
      <div>
        {props.modes}
        {mode === 'side' && hasImage && <Segmented label="متن اصلی به شکل" value={view} onChange={setView}
          options={[['image', 'تصویر صفحه'], ['text', 'متن']]} />}
      </div>
      <div>
        {image && <button type="button" aria-label="نمایش کل صفحه" aria-pressed={fitPage}
          title={fitPage ? 'عرض صفحه' : 'کل صفحه'} onClick={() => setFitPage(value => !value)}
          className="size-9 grid place-items-center rounded-lg text-ink-2 hover:bg-sunken aria-pressed:bg-sunken">
          <FiMaximize size={17} aria-hidden="true" /></button>}
        {props.tools}
        <PageMenu items={pageActions} note={menuNote} />
      </div>
    </div>
    {editor && <ReadingDialog
      title={'ویرایش ترجمه' + (editor.pages.length > 1 ?
        ' · مشترک بین صفحات ' + editor.pages.map(fa).join(' و ') : '')}
      onClose={() => updateDraft(editor)}>
      <div className="reading-excerpt" dir="auto">{editor.source}</div>
      <textarea className="reading-fa" aria-label="ویرایش ترجمه" rows={5} dir={translationDir}
        value={draft(editor).value} onChange={event => updateDraft(editor, event.target.value)} />
      {error && <div role="alert" className="text-danger">{error}</div>}
      <div className="flex gap-2">
        <button className="primary" disabled={!!busy || !draft(editor).value.trim()}
          onClick={() => save(editor)}>ذخیرهٔ ویرایش</button>
        <button onClick={() => updateDraft(editor)}>بستن</button>
      </div>
    </ReadingDialog>}
    <ConfirmDialog open={replacement !== null}
      title={replacement?.id ? 'ترجمهٔ دوبارهٔ بند' : 'ترجمهٔ دوبارهٔ صفحه'}
      body="ترجمهٔ تازه جای نسخهٔ فعلی و ویرایش‌های دستی را می‌گیرد. تغییر بند مشترک در هر دو صفحه دیده می‌شود."
      confirmLabel="ترجمهٔ دوباره" onCancel={() => setReplacement(null)}
      onConfirm={() => {
        confirmRestart(replacement);
        setReplacement(null);
      }} />
    {props.pageError && <div role="alert" className="reader-alert">
      {props.pageError} <button type="button" onClick={props.retryPage}>تلاش دوباره برای دریافت صفحه</button>
    </div>}
    {error && !editor && !failedId && <div role="alert" className="reader-alert">
      {error} <button type="button" onClick={retry}>بازخوانی</button></div>}
    <div className={'book-shell ' + (image ? 'image-view' : mode) + (swapped ? ' swap' : '')}>
      {image && <div className="sheet photo">
        {pageData && <PdfGuide key={page} src={pageData.image} label={'متن اصلی · صفحهٔ ' + fa(page)} rows={rows}
          fitPage={fitPage} reading={selected} running={runningId} jump={jump} />}
      </div>}
      <div className={'sheet' + (spread ? ' spread' : '')}>
        <div className="sheet-head">{heads.map(text => <span key={text} className={text === translatedLabel ? 'translated' : undefined}>{text}</span>)}</div>
        <article ref={container} className="book-rows" aria-label="مطالعهٔ دوزبانه" onMouseUp={selectText}>
          {!ready ? (error ? <p className="sheet-empty">صفحه دریافت نشد.</p> : <div className="sheet-loading">
            {[[100, 70], [100, 92, 40]].map((lines, i) => <div key={i} className="ghost" aria-hidden="true">
              {lines.map(width => <i key={width} style={{ width: width + '%' }} />)}</div>)}
            <span>در حال دریافت متن…</span></div>)
            : empty ? <p className="sheet-empty"><b>در این صفحه متنی پیدا نشد</b>
              {hasImage && 'شاید فقط عکس دارد. تصویر صفحه را ببینید.'}</p>
            : rows.map(rowView)}
        </article>
        {received && !busy && !stopped && !count && targets.length > 0 && <p className="sheet-hint">
          این صفحه هنوز ترجمه نشده است. «ترجمهٔ صفحه» را از نوار پایین بزنید، یا برای ترجمهٔ یک بند روی آن کلیک کنید.</p>}
        <div className="sheet-folio">{heads.map(text => <span key={text}>{fa(page)}</span>)}</div>
      </div>
    </div>
    <div className="dock" role="region" aria-label="نوار صفحه">
      {selectedRow && toolsFor(selectedRow, true)}
      <div className="dock-work">
        {/* One button element for all three, so the keyboard focus stays on it. */}
        {(stoppable || pageDrafts.length > 0 || translating) && <button type="button" className="primary"
          title={stoppable ? 'Esc' : pageDrafts.length ? undefined : 'T'}
          disabled={stoppable ? false : pageDrafts.length ? saving || pageDrafts.some(r => !draft(r).value.trim()) : disabled}
          onClick={() => { if (stoppable) stop(); else if (pageDrafts.length) savePage(); else translate(); }}>
          {stoppable ? <><FiSquare size={12} fill="currentColor" aria-hidden="true" />توقف</> :
            pageDrafts.length ? 'ذخیرهٔ همه' : stopped ? 'ادامهٔ صفحه' : 'ترجمهٔ صفحه'}</button>}
        <div role="status" className={'dock-text' + (finished ? ' finished' : '')}>
          {finished ? <span><FiCheck size={16} aria-hidden="true" /> ترجمه کامل شد</span>
            : runningId && position >= 0 ? <button type="button" className="locate-running" title="نمایش بند در حال ترجمه"
              onClick={() => jump(runningId)}>{status}</button> : status && <span>{status}</span>}
          {received && targets.length > 0 && !complete && !pageDrafts.length &&
            <progress max={targets.length} value={count} aria-label="پیشرفت ترجمهٔ صفحه" />}
          {notice?.page === page && <small title={notice.message}>{notice.message}</small>}
        </div>
      </div>
      {props.pill}
      <div className="dock-more">
        <button type="button" role="switch" aria-checked={preload} aria-label="پیش‌ترجمهٔ صفحهٔ بعد" className="preload"
          title="وقتی می‌خوانید، صفحهٔ بعد در پس‌زمینه ترجمه می‌شود"
          onClick={() => setPreload(value => !value)}>
          <span aria-hidden="true" dir="ltr" className="switch"><i /></span>
          <span className="preload-text">پیش‌ترجمهٔ صفحهٔ بعد
            {(prefetching || busy?.background) && <small>صفحهٔ {fa(prefetching || busy.number)} در حال ترجمه</small>}</span>
        </button>
        {props.chat}
      </div>
    </div>
  </div>;
}
