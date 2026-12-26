import { useCallback, useEffect, useEffectEvent, useRef, useState } from 'react';
import { addTerm, changeTerm, errorMessage, getMismatches, getTerms, streamTerms } from '../services/api';

const EMPTY_FORM = { source: '', target: '' };

const plain = text => text.trim().replace(/\s+/g, ' ').replace(/[’‘ʼ]/g, "'");

// The rule of `term_key` in backend/services/glossary.py: the case of a single word matters.
export function sameTerm(a, b) {
  const [x, y] = [plain(a), plain(b)];
  return x === y || (x.includes(' ') && x.toLowerCase() === y.toLowerCase());
}

// The translated paragraphs that lack an approved translation. They are only read while the
// approved terms are on the screen: at every visit, and after every change of a term.
export function useMismatches({ docId, language, terms, shown }) {
  const [answer, setAnswer] = useState(null); // { versions, mismatches }
  const [error, setError] = useState('');
  const [attempt, setAttempt] = useState(0);
  const versions = (terms ?? []).filter(term => term.state === 'approved').map(term => term.id + ':' + term.revision).join();
  useEffect(() => {
    if (!shown || !versions) return undefined;
    const controller = new AbortController();
    const { signal } = controller;
    getMismatches(docId, language, signal).then(mismatches => {
      if (signal.aborted) return;
      setAnswer({ versions: new Set(versions.split(',')), mismatches });
      setError('');
    }).catch(err => {
      if (!signal.aborted) setError(errorMessage(err));
    });
    return () => controller.abort();
  }, [docId, language, shown, versions, attempt]);
  return {
    // An answer says nothing about a term that has changed since.
    of: term => (answer?.versions.has(term.id + ':' + term.revision) ? answer.mismatches[term.id] : undefined),
    error: versions ? error : '',
    retry: () => setAttempt(n => n + 1),
  };
}

// The model's suggestion for the term in the form. It goes into the field and is not saved.
// Leaving the book, stopping, another language or any typing drops the request, and the
// backend frees the model with it. Another model is asked again.
export function useSuggestion({ docId, language, model, onAnswer }) {
  const [ask, setAsk] = useState(null); // { source, text, state: 'asking' | 'arrived' | 'failed', target, message }
  const [shown, setShown] = useState(language);
  if (shown !== language) {
    setShown(language);
    setAsk(null);
  }
  const deliver = useEffectEvent(onAnswer);
  const asking = ask?.state === 'asking' ? ask : null;
  useEffect(() => {
    if (!asking) return undefined;
    const controller = new AbortController();
    const { signal } = controller;
    const { source, text } = asking;
    streamTerms(docId, 'translate', { source, text, target_lang: language, model }, signal, () => {}).then(last => {
      if (signal.aborted) return;
      if (last.type === 'error') throw new Error(last.message);
      if (!last.target) throw new Error('پیشنهادی نیامد. خودتان بنویسید یا دوباره تلاش کنید.');
      deliver(last.target, () => setAsk({ source, state: 'arrived', target: last.target }));
    }).catch(err => {
      if (!signal.aborted) setAsk({ source, state: 'failed', message: errorMessage(err) });
    });
    return () => controller.abort();
  }, [asking, docId, language, model]);
  return {
    ask,
    start: (source, text = '') => setAsk({ source, text, state: 'asking' }),
    cancel: () => setAsk(null),
  };
}

// The glossary of one open book. Typed text and the lists of every language live here, so
// they survive a visit to the reading section and a change of the target language.
export default function useGlossary({ docId, language, model, visible }) {
  const [lists, setLists] = useState({}); // language → terms
  const [loadError, setLoadError] = useState('');
  const [attempt, setAttempt] = useState(0);
  // The refs are the current truth between renders.
  const [drafts, showDrafts] = useState({}); // term id → typed translation
  const latestDrafts = useRef(drafts);
  const [forms, showForms] = useState({}); // language → the text of the "add a term" form
  const latestForms = useRef(forms);
  const known = useRef(new Map()); // term id → the newest version seen, in any language
  const queue = useRef(Promise.resolve());
  const inFlight = useRef(new Set());
  const [busy, setBusy] = useState([]); // ids whose change is on its way
  const [problem, setProblem] = useState(null); // { id, message }: a change that failed
  const [work, setWork] = useState(null); // 'scan' | 'suggest'
  const [progress, setProgress] = useState(null);
  const [outcome, setOutcome] = useState(null); // how the last work ended: { work, result, message }
  const [listed, setListed] = useState(null); // { found, shown } of the last search
  const [missing, setMissing] = useState([]); // ids the model had no usable suggestion for

  // The lists of two languages have nothing in common, so the work stops with its language.
  const [shown, setShown] = useState(language);
  if (shown !== language) {
    setShown(language);
    setWork(null);
    setProgress(null);
    setOutcome(null);
    setListed(null);
    setProblem(null);
    setLoadError('');
  }

  const setDrafts = update => {
    latestDrafts.current = update(latestDrafts.current);
    showDrafts(latestDrafts.current);
  };
  const setForm = (value, lang = language) => {
    latestForms.current = { ...latestForms.current, [lang]: value };
    showForms(latestForms.current);
  };

  // An older answer that arrives late never replaces a newer version.
  const remember = useCallback(term => {
    const old = known.current.get(term.id);
    const newest = old && old.revision > term.revision ? old : term;
    known.current.set(term.id, newest);
    return newest;
  }, []);
  const replaceList = useCallback((lang, terms) => {
    const list = terms.map(remember);
    setLists(old => ({ ...old, [lang]: list }));
  }, [remember]);
  const put = useCallback(terms => {
    const fresh = new Map(terms.map(term => [term.id, remember(term)]));
    setLists(old => Object.fromEntries(Object.entries(old).map(
      ([lang, list]) => [lang, list.map(term => fresh.get(term.id) ?? term)])));
  }, [remember]);

  // Read again at every visit: another window may have changed the list.
  useEffect(() => {
    if (!visible) return undefined;
    const controller = new AbortController();
    const { signal } = controller;
    getTerms(docId, language, signal).then(terms => {
      if (signal.aborted) return;
      setLoadError('');
      replaceList(language, terms);
    }).catch(err => {
      if (!signal.aborted) setLoadError(errorMessage(err));
    });
    return () => controller.abort();
  }, [docId, language, visible, attempt, replaceList]);

  // ─── Changes ─────────────────────────────────────────────

  // One change at a time, in the order of the user's clicks.
  function enqueue(job) {
    const result = queue.current.then(job);
    queue.current = result.catch(() => {});
    inFlight.current.add(result);
    queue.current.then(() => inFlight.current.delete(result));
    return result;
  }

  async function send(id, action, target) {
    const term = known.current.get(id);
    try {
      const saved = await changeTerm(docId, id, { action, target, revision: term.revision });
      put([saved]);
    } catch (err) {
      const now = err.response?.data?.term;
      if (!now) throw err;
      put([now]);
      // Not a real conflict: a suggestion arrived in the empty row the user was writing in.
      const suggested = now.suggested && now.state === 'candidate' && term.state === 'candidate' && !term.target;
      if (!suggested) throw err;
      put([await changeTerm(docId, id, { action, target, revision: now.revision })]);
    }
  }

  function clearDraft(id, submitted) {
    setDrafts(old => {
      if (old[id] !== submitted) return old; // typed on while the request ran
      const next = { ...old };
      delete next[id];
      return next;
    });
  }

  function act(term, action) {
    const { id } = term;
    const draft = latestDrafts.current[id];
    const target = action === 'approve' || action === 'save' ? draft ?? term.target : undefined;
    setBusy(old => [...old, id]);
    setProblem(null);
    enqueue(async () => {
      await send(id, action, target);
      clearDraft(id, draft);
    }).catch(err => setProblem({ id, message: errorMessage(err) }))
      .finally(() => setBusy(old => old.filter(other => other !== id)));
  }

  function type(term, value) {
    setDrafts(old => {
      const next = { ...old };
      if (value === undefined || value === known.current.get(term.id).target) delete next[term.id];
      else next[term.id] = value;
      return next;
    });
  }

  // True when the term was added. A term that exists already is shown by the form itself.
  async function add() {
    const submitted = latestForms.current[language];
    setProblem(null);
    try {
      await enqueue(() => sendForm(language, submitted));
      return true;
    } catch (err) {
      setProblem({ id: 'form', message: errorMessage(err) });
      return false;
    }
  }

  async function sendForm(lang, submitted) {
    try {
      const term = await addTerm(docId, lang, submitted.source, submitted.target);
      known.current.set(term.id, term);
      setLists(old => ({ ...old, [lang]: [term, ...(old[lang] ?? [])] }));
      if (latestForms.current[lang] === submitted) setForm(EMPTY_FORM, lang);
    } catch (err) {
      const twin = err.response?.data?.term; // added in another window
      if (twin) {
        remember(twin);
        setLists(old => ({ ...old, [lang]: [twin, ...(old[lang] ?? []).filter(t => t.id !== twin.id)] }));
      }
      throw err;
    }
  }

  const unsaved = () => Object.entries(latestDrafts.current)
    .filter(([id, value]) => value !== known.current.get(Number(id))?.target);
  const typed = () => Object.entries(latestForms.current)
    .filter(([, form]) => form.source.trim() || form.target.trim());

  async function saveEdits() {
    // A change the user already asked for must arrive before the book closes.
    await Promise.all([...inFlight.current]);
    for (const [key, value] of unsaved()) {
      const term = known.current.get(Number(key));
      if (term.state === 'approved' && !value.trim()) throw new Error(`معادل «${term.source}» خالی است.`);
      await enqueue(async () => {
        await send(term.id, 'save', value);
        clearDraft(term.id, value);
      });
    }
    for (const [lang, submitted] of typed()) {
      if (!submitted.source.trim() || !submitted.target.trim()) throw new Error('فرم افزودن اصطلاح کامل نیست.');
      await enqueue(() => sendForm(lang, submitted));
    }
  }

  // ─── Work on the whole book ──────────────────────────────

  // Stopping, leaving the book or picking another model drops the request, and the backend
  // frees the model with it. With another model the suggestions start again for the rest.
  const using = work === 'suggest' ? model : undefined;
  useEffect(() => {
    if (!work) return undefined;
    const controller = new AbortController();
    const { signal } = controller;
    const receive = event => {
      if (signal.aborted || event.type !== 'progress') return;
      setProgress(event);
      if (event.terms?.length) put(event.terms);
      if (event.missing?.length) setMissing(old => [...old, ...event.missing]);
    };
    const run = async () => {
      let result = { work, result: 'done' };
      try {
        const last = await streamTerms(docId, work, { target_lang: language, model: using }, signal, receive);
        if (last.type === 'error') throw new Error(last.message);
        if (work === 'scan') {
          const terms = await getTerms(docId, language, signal);
          if (signal.aborted) return;
          replaceList(language, terms);
          setListed(last);
          if (!terms.length) result = { work, result: 'none' };
        }
      } catch (err) {
        result = { work, result: 'failed', message: errorMessage(err) };
      }
      if (signal.aborted) return;
      setOutcome(result);
      setProgress(null);
      setWork(null);
    };
    run();
    return () => controller.abort();
  }, [work, using, docId, language, put, replaceList]);

  function start(kind) {
    setOutcome(null);
    setProgress(null);
    setProblem(null);
    if (kind === 'suggest') setMissing([]);
    setWork(kind);
  }

  function stop() {
    setOutcome({ work, result: 'stopped' });
    setProgress(null);
    setWork(null);
  }

  return {
    terms: lists[language], loadError, reload: () => setAttempt(n => n + 1),
    drafts, type, form: forms[language] ?? EMPTY_FORM, setForm, busy, problem, act, add,
    clearFormProblem: () => setProblem(old => (old?.id === 'form' ? null : old)),
    work, progress, outcome, listed, missing, start, stop,
    hasUnsavedEdits: () => inFlight.current.size + typed().length + unsaved().length > 0,
    saveEdits,
  };
}
