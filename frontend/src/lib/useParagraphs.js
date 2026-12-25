import { useCallback, useEffect, useRef, useState } from 'react';
import { changeVersion, getParagraphs, streamParagraphs, stopParagraphJob, errorMessage } from '../services/api';

export const translatable = row => row.translatable === true;
// Text without letters is never sent to the model, but the reader's own edit of it is shown.
export const readable = row => translatable(row) || row.kind === 'edited';

const NO_PROBLEM = { message: '', id: null };

// One instance per open document and language. Page changes keep the active stream.
export default function useParagraphs({ docId, language, page, totalPages, model, paused, preload }) {
  const [snapshot, setSnapshot] = useState(null);
  const [busy, setBusy] = useState(null);
  // `id` is the paragraph whose work failed; a page that did not load has none.
  const [problem, setProblem] = useState(NO_PROBLEM);
  const [reload, setReload] = useState(0);
  const current = useRef(null);
  const scheduled = useRef(new Set());
  // A language remount can inherit enabled preloading and a fully cached page.
  // Wait for navigation, an explicit toggle or newly completed work in that case.
  const inheritedPreloadPage = useRef(preload ? page : null);
  const rows = snapshot?.page === page ? snapshot.rows : [];
  const targets = rows.filter(translatable);
  const count = targets.filter(r => r.text).length;
  const complete = targets.length > 0 && count === targets.length;
  // A loaded page with only numbers or symbols has nothing to wait for.
  const ready = rows.length > 0 && count === targets.length;
  const refresh = () => setReload(x => x + 1);

  useEffect(() => {
    const controller = new AbortController();
    getParagraphs(docId, page, language, controller.signal).then(result => {
      if (!controller.signal.aborted) setSnapshot({ page, rows: result });
    }).catch(err => {
      if (!controller.signal.aborted) setProblem({ message: errorMessage(err), id: null });
    });
    return () => controller.abort();
  }, [docId, page, language, reload]);

  const patch = (id, fields) => setSnapshot(old => old && ({
    ...old, rows: old.rows.map(r => r.paragraph_id === id ? { ...r, ...fields } : r),
  }));

  const stop = useCallback(() => {
    const work = current.current;
    if (!work) return;
    if (work.job && !work.stopping) {
      work.stopping = true;
      stopParagraphJob(docId, work.job).catch(() => work.controller.abort());
    } else if (!work.job) work.controller.abort();
  }, [docId]);

  useEffect(() => () => {
    current.current?.controller.abort();
    current.current = null;
  }, []);

  const yieldBackground = useCallback(async () => {
    const work = current.current;
    if (work?.background) {
      stop();
      await work.finished;
    }
  }, [stop]);

  const translate = useCallback(async (number, id, action = 'resume', background = false, revisions) => {
    if (!background) await yieldBackground();
    if (current.current) return;
    const controller = new AbortController();
    const work = { number, background, controller, id };
    work.finished = new Promise(resolve => { work.finish = resolve; });
    current.current = work;
    setBusy({ ...work });
    setProblem(NO_PROBLEM);
    try {
      const result = await streamParagraphs(docId, {
        ...(id ? { paragraph_id: id } : { page: number }),
        target_lang: language, model, action, background,
        expected_revisions: revisions,
      }, controller.signal, event => {
        if (controller.signal.aborted) return;
        work.job = event.job_id;
        const pid = event.paragraph_id;
        if (event.type === 'start') {
          work.id = pid;
          setBusy({ ...work });
        }
        if (pid && event.entry) patch(pid, event.entry);
        if (event.type === 'token') patch(pid, { partial: event.partial, state: 'translating' });
      });
      if (result.type === 'error') setProblem({ message: result.message, id: result.paragraph_id });
    } catch (err) {
      if (!controller.signal.aborted) setProblem({ message: errorMessage(err), id: work.id });
    } finally {
      work.finish();
      if (current.current === work) {
        current.current = null;
        setBusy(null);
        refresh();
      }
    }
  }, [docId, language, model, yieldBackground]);

  useEffect(() => {
    const work = current.current;
    if (work?.background && (!preload || paused || ![page, page + 1].includes(work.number))) {
      scheduled.current.delete(work.number);
      stop();
    }
    const next = page + 1;
    if (!preload || page !== inheritedPreloadPage.current || (rows.length && !ready)) {
      inheritedPreloadPage.current = null;
    }
    if (page === inheritedPreloadPage.current) return;
    if (!preload || paused || !ready || busy || next > totalPages || scheduled.current.has(next)) return;
    const controller = new AbortController();
    getParagraphs(docId, next, language, controller.signal).then(result => {
      if (controller.signal.aborted || current.current) return;
      scheduled.current.add(next);
      if (result.some(r => translatable(r) && !r.text && r.state === 'pending')) {
        translate(next, null, 'start', true);
      }
    }).catch(err => {
      if (!controller.signal.aborted) setProblem({ message: errorMessage(err), id: null });
    });
    return () => controller.abort();
  }, [docId, language, page, totalPages, paused, ready, rows.length, busy, preload, translate, stop]);

  const change = async (row, action, text) => {
    await yieldBackground();
    if (current.current) return false;
    const controller = new AbortController();
    const work = { controller, id: row.paragraph_id, number: page, action };
    current.current = work;
    setBusy(work);
    setProblem(NO_PROBLEM);
    try {
      const entry = await changeVersion(docId, work.id, {
        action, text, revision: row.revision, target_lang: language, model,
      }, controller.signal);
      patch(work.id, entry);
      return entry;
    } catch (err) {
      if (!controller.signal.aborted) setProblem({ message: errorMessage(err), id: work.id });
      refresh();
      return false;
    } finally {
      if (current.current === work) {
        current.current = null;
        setBusy(null);
      }
    }
  };

  const away = busy?.background && busy.number !== page;
  return { rows, targets, count, complete, busy: away ? null : busy,
    prefetching: away ? busy.number : null, error: problem.message, errorId: problem.id, stop, change,
    ready: snapshot?.page === page, retry: () => { setProblem(NO_PROBLEM); refresh(); },
    translate: (id, action, revisions) => translate(page, id, action, false, revisions) };
}
