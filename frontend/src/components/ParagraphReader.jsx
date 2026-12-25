import { useCallback, useEffect, useEffectEvent, useImperativeHandle, useRef, useState } from 'react';
import ReactMarkdown from 'react-markdown';
import { FiCopy, FiEdit3, FiSquare } from 'react-icons/fi';
import useParagraphs, { readable, translatable } from '../lib/useParagraphs';
import { fa } from '../lib/ui';
import { changeVersion, recordPosition, errorMessage } from '../services/api';
import ConfirmDialog from './ConfirmDialog';
import ReadingDialog from './ReadingDialog';
import PdfGuide from './PdfGuide';
import PdfTable from './PdfTable';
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
  const { rows, targets, count, complete, busy, error, stop, change, prefetching,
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
  const container = useRef(null);
  const [fitPage, setFitPage] = useState(false);
  const pendingJump = useRef('');
  const image = mode === 'side' && pageData?.image && view === 'image';
  const empty = !loading && ready && !rows.length;
  const draftKey = row => language + ':' + row.paragraph_id;
  const draft = row => drafts[draftKey(row)];
  const editing = rows.some(r => draft(r));
  const editor = rows.find(row => draft(row)?.single);
  const prose = targets.filter(r => r.block_kind !== 'table');
  const stopped = targets.some(r => r.state === 'stopped' || r.state === 'failed');
  const disabled = busy || !targets.length || editing || loading;
  const selected = rows.find(row => row.paragraph_id === active)?.paragraph_id;
  const runningId = !busy?.action && !busy?.background ? busy?.id : null;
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
    translate: () => { if (!disabled && !complete) translate(); },
  }));

  useEffect(() => {
    container.current?.scrollTo(0, 0);
  }, [page]);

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

  async function refinePage() {
    for (const row of prose) {
      if (row.kind === 'edited') continue;
      if (!await change(row, 'refine')) break;
    }
  }

  async function copy(text) {
    try {
      await navigator.clipboard.writeText(text);
      setNotice({ page, message: 'کپی شد' });
    } catch { setNotice({ page, message: 'متن را انتخاب و کپی کنید.' }); }
  }

  function selectText(event) {
    if (event.target.closest('button,textarea')) return;
    const selection = window.getSelection();
    const text = selection?.toString().trim();
    if (text && selection.rangeCount) onSelect(text);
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

  function rowView(row, i) {
    const id = row.paragraph_id;
    const running = busy?.id === id;
    const shared = row.pages.length > 1;
    const canTranslate = translatable(row);
    const table = row.block_kind === 'table';
    const originalTable = table && <PdfTable row={row} image={pageData?.image} />;
    const interrupted = ['failed', 'stopped'].includes(row.state);
    const live = running && !busy.action;
    const source = <div className="cell origin" key="source">
      {shared && <small>{row.pages[0] === page ? 'ادامه در صفحهٔ ' + fa(row.pages[1]) : 'ادامه از صفحهٔ ' + fa(row.pages[0])}</small>}
      {table ? originalTable :
        <div dir="auto" className={'reading-src whitespace-pre-wrap ' + row.block_kind}>{row.source}</div>}
    </div>;
    const destination = <div className="cell destination" key="translation">
      {shared && <div className="pair-tools">
        <span>ترجمهٔ مشترک</span>
        {row.pages.map(n => <button key={n} disabled={n === page} aria-label={'رفتن به صفحهٔ ' + fa(n)}
          onClick={() => { pendingJump.current = id; setActive(id); onPage(n); }}>{fa(n)}</button>)}
      </div>}
      {!readable(row) ? <pre dir="auto" className="whitespace-pre-wrap">{row.source}</pre> :
        draft(row) && !draft(row).single ? <div>
          <textarea aria-label={'ویرایش بند ' + fa(i+1)} dir="auto" rows={4} className="reading-fa"
            value={draft(row).value} onChange={e => updateDraft(row, e.target.value)} />
          <div className="pair-tools">
            <button disabled={!!busy || !draft(row).value.trim()} onClick={() => save(row)}>ذخیرهٔ ویرایش</button>
            <button onClick={() => updateDraft(row)}>انصراف</button>
          </div>
        </div> : <>
          {table ? (row.translated_cells ? <PdfTable row={row} translationDir={translationDir} /> :
            (image || mode === 'only') && originalTable) :
          <div dir={translationDir} className={'reading-fa ' + row.block_kind}>
            {live || (!row.text && row.partial) ? <span className="whitespace-pre-wrap">{row.partial}</span>
              : row.kind === 'edited' ? <span className="whitespace-pre-wrap">{row.text}</span>
              : <ReactMarkdown disallowedElements={['img']}>{row.text}</ReactMarkdown>}
          </div>}
          {interrupted && row.text && row.partial && !running && <details>
            <summary>پیش‌نویس نیمه‌کاره</summary>{row.partial}</details>}
          <div className="pair-tools">
            {running ? <>
              <span>{busy.action === 'refine' ? 'در حال روان‌سازی…' : busy.action ? 'در حال ذخیره…' :
                row.state === 'translating' ? 'در حال ترجمه…' : 'در صف ترجمه'}</span>
              {!busy.action && <button onClick={stop}>توقف</button>}
            </> : <>
              {interrupted && <><span className={row.state === 'failed' ? 'text-danger' : ''}>
                {row.state === 'failed' ? 'ترجمه کامل نشد' : 'متوقف شد'}</span>
                <button disabled={!!busy} onClick={() => resume(row)}>{row.partial ? 'ادامه' : 'تلاش دوباره'}</button>
              </>}
              {!row.text && !interrupted && <button disabled={!!busy} onClick={() => activate(row)}>
                {busy?.number === page && !busy.id ? 'در صف ترجمه' : table ? 'ترجمهٔ جدول' : row.block_kind === 'heading' ? 'ترجمهٔ تیتر' : 'ترجمهٔ این پاراگراف'}
              </button>}
              {row.text && <>
                {row.kind !== 'raw' && <strong>{row.kind === 'edited' ? 'ویرایش‌شده' : 'روان‌شده'}</strong>}
                {!table && <button disabled={!!busy} onClick={() => updateDraft(row, row.text, true)}><FiEdit3/> ویرایش</button>}
                {canTranslate && !table && <button disabled={!!busy} onClick={() => change(row, 'refine')}>روان‌تر کن</button>}
                {row.can_undo && <button disabled={!!busy} onClick={() => change(row, 'undo')}>برگرداندن</button>}
                <button aria-label="کپی ترجمهٔ بند" onClick={() => copy(row.text)}><FiCopy/></button>
              </>}
              {canTranslate && (row.text || interrupted) && <button disabled={!!busy} onClick={() => restart(row)}>از اول</button>}
            </>}
          </div>
        </>}
    </div>;
    return <section key={id} data-pid={id} tabIndex={0} aria-label={'بند ' + fa(i+1)}
      className={'pair' + (active === id ? ' active' : '')}
      data-mark={image ? runningId === id ? 'running' : selected === id ? 'reading' : '' : undefined}
      onFocus={image ? undefined : () => setActive(id)}
      onClick={e => {
        if (!e.target.closest('button,textarea,summary,a') && !window.getSelection()?.toString().trim()) activate(row);
      }}
      onKeyDown={e => {
        if (e.key === 'Enter' && e.target === e.currentTarget) { e.preventDefault(); activate(row); }
      }}>
      {table && !readable(row) ? <div className="cell col-span-full">{originalTable}</div> :
        image || mode === 'only' ? destination : swapped && mode === 'side' ? [destination,source] : [source,destination]}
    </section>;
  }

  const originalFirst = !swapped || mode !== 'side';
  const originLabel = 'متن اصلی · صفحهٔ ' + fa(page);
  const translatedLabel = 'ترجمهٔ ' + props.languageLabel;
  return <div className={'paragraph-reader flex flex-col flex-1 gap-2 ' + (image ? 'min-h-0' : 'min-h-[360px]')}>
    <div className="flex items-center flex-wrap justify-between gap-2 text-sm">
      <div className="flex items-center flex-wrap gap-2">
        {mode === 'side' && pageData?.image && <button onClick={() => setView(image ? 'text' : 'image')}>
          {image ? 'متن' : 'تصویر صفحه'}</button>}
        {image && <button aria-pressed={fitPage} onClick={() => setFitPage(value => !value)}>
          {fitPage ? 'عرض صفحه' : 'کل صفحه'}
        </button>}
        <button type="button" role="switch" aria-checked={preload}
          title="وقتی می‌خوانید، صفحهٔ بعد در پس‌زمینه ترجمه می‌شود"
          onClick={() => setPreload(value => !value)}>
          <span aria-hidden="true" dir="ltr"
            className={'flex items-center w-[34px] h-5 p-[3px] rounded-full ' + (preload ? 'bg-accent justify-end' : 'bg-muted')}>
            <span className="size-3.5 rounded-full bg-surface" />
          </span>
          پیش‌ترجمهٔ صفحهٔ بعد
        </button>
        {(prefetching || busy?.background) && <small>پیش‌ترجمهٔ صفحهٔ {fa(prefetching || busy.number)}</small>}
      </div>
      <div className="flex flex-wrap gap-2 items-center">
        {count > 0 && <button onClick={() => copy(rows.map(r => readable(r) ? r.text : r.source).filter(Boolean).join('\n\n'))}>
          <FiCopy/> کپی صفحه</button>}
        {complete && !editing && prose.length > 0 && <button disabled={!!busy} onClick={() => prose.forEach(r => updateDraft(r, r.text))}>ویرایش صفحه</button>}
        {complete && !editing && prose.some(r => r.kind !== 'edited') &&
          <button disabled={!!busy} title="بندهای ویرایش‌شده حفظ می‌شوند" onClick={refinePage}>روان‌سازی صفحه</button>}
        {complete && !editing && <button disabled={!!busy} onClick={() => restart()}>ترجمهٔ دوباره</button>}
        {editing && <button disabled={!!busy || rows.some(r => draft(r) && !draft(r).value.trim())}
          onClick={async () => { for (const r of rows) if (draft(r) && !await save(r)) break; }}>ذخیرهٔ همه</button>}
        {busy ? <button className="primary" onClick={stop}><FiSquare/> توقف</button>
          : <button className="primary" disabled={!!disabled || complete} onClick={() => translate()}>
            {complete ? 'ترجمه کامل شد' : stopped ? 'ادامهٔ صفحه' : 'ترجمهٔ صفحه'}</button>}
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
    {props.pageError && <div role="alert" className="bg-danger-soft text-danger rounded-lg px-3 py-2 text-sm">
      {props.pageError} <button type="button" onClick={props.retryPage}>تلاش دوباره برای دریافت صفحه</button>
    </div>}
    {error && !editor && <div role="alert" className="bg-danger-soft text-danger rounded-lg px-3 py-2 text-sm">
      {error} <button onClick={retry}>بازخوانی</button></div>}
    <div className={'book-shell ' + (image ? 'image-view' : mode)}>
      {image && <PdfGuide key={page} src={pageData.image} label={originLabel} rows={rows} fitPage={fitPage}
        reading={selected} running={runningId} jump={jump} swapped={swapped} />}
      <article ref={container} className="book-rows" aria-label="مطالعهٔ دوزبانه" onMouseUp={selectText}>
        {mode === 'only' && <div className="pair heads"><div>{translatedLabel}</div></div>}
        {mode === 'side' && !image && <div className="pair heads">
          <div>{originalFirst ? originLabel : translatedLabel}</div>
          <div>{originalFirst ? translatedLabel : originLabel}</div>
        </div>}
        {!ready ? <div className="p-6">{error ? 'صفحه دریافت نشد.' : 'در حال دریافت متن…'}</div>
          : empty ? <div className="p-6">در این صفحه متنی پیدا نشد.</div> : rows.map(rowView)}
      </article>
    </div>
    <div role="status" className="flex items-center gap-2 text-muted text-[13px] min-h-7">
      <progress className="accent-accent w-[110px] h-1.5" max={targets.length || 1} value={count} />
      {fa(count)} از {fa(targets.length)} بخش این صفحه ترجمه شده
      {image && runningId && rows.some(r => r.paragraph_id === runningId) &&
        <button className="locate-running" onClick={() => jump(runningId)}>نمایش بند در حال ترجمه</button>}
      {notice?.page === page && <span> · {notice.message}</span>}
    </div>
  </div>;
}
