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
  const [lists, showLists] = useState({}); // language → terms
  const latestLists = useRef(lists);
  const [loadError, setLoadError] = useState('');
  const [attempt, setAttempt] = useState(0);
  // The refs are the current truth between renders.
  const [drafts, showDrafts] = useState({}); // term id → typed translation
  const latestDrafts = useRef(drafts);
  const bases = useRef(new Map()); // term id → the version its draft was started from
  const [forms, showForms] = useState({}); // language → the text of the "add a term" form
  const latestForms = useRef(forms);
  const latestLanguage = useRef(language);
  useEffect(() => { latestLanguage.current = language; }, [language]);
  const known = useRef(new Map()); // term id → the newest version seen, in any language
  const additions = useRef(0); // how many times a row was put in a list, to know a list read before it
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

  const setLists = useCallback(update => {
    latestLists.current = update(latestLists.current);
    showLists(latestLists.current);
  }, []);
  // Without a value the draft is gone. `base` is the version the user saw when the draft began.
  const setDraft = useCallback((id, value, base) => {
    const next = { ...latestDrafts.current };
    if (value === undefined) {
      delete next[id];
      bases.current.delete(id);
    } else {
      next[id] = value;
      if (!bases.current.has(id)) bases.current.set(id, base);
    }
    latestDrafts.current = next;
    showDrafts(next);
  }, []);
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
  // Another row takes the place of one that the backend no longer has. Its draft moves along.
  const moveDraft = useCallback((id, term) => {
    const draft = latestDrafts.current[id];
    setDraft(id, undefined);
    if (draft !== undefined && !(term.id in latestDrafts.current)) setDraft(term.id, draft, term);
  }, [setDraft]);
  // A search deletes the candidates it no longer finds, but never the text typed for them.
  const replaceList = useCallback((lang, terms) => {
    const list = terms.map(remember);
    const ids = new Set(list.map(term => term.id));
    const kept = (latestLists.current[lang] ?? []).filter(term => {
      if (ids.has(term.id) || !(term.id in latestDrafts.current)) return false;
      const twin = list.find(other => sameTerm(other.source, term.source));
      if (twin) moveDraft(term.id, twin);
      return !twin;
    });
    setLists(old => ({ ...old, [lang]: [...kept, ...list] }));
  }, [remember, moveDraft, setLists]);
  const put = useCallback(terms => {
    const fresh = new Map(terms.map(term => [term.id, remember(term)]));
    setLists(old => Object.fromEntries(Object.entries(old).map(
      ([lang, list]) => [lang, list.map(term => fresh.get(term.id) ?? term)])));
  }, [remember, setLists]);

  // A list that was read before a term was added does not have it, so it is read again.
  // Returns nothing when the request was dropped.
  const readList = useCallback(async (lang, signal) => {
    for (;;) {
      const before = additions.current;
      const terms = await getTerms(docId, lang, signal);
      if (signal.aborted) return undefined;
      if (before === additions.current) {
        replaceList(lang, terms);
        return terms;
      }
    }
  }, [docId, replaceList]);
  // The added term goes first. A list that arrived earlier may hold it already.
  const putFirst = (lang, term) => {
    additions.current += 1;
    const newest = remember(term);
    setLists(old => ({ ...old, [lang]: [newest, ...(old[lang] ?? []).filter(t => t.id !== term.id)] }));
  };

  // Read again at every visit: another window may have changed the list.
  useEffect(() => {
    if (!visible) return undefined;
    const controller = new AbortController();
    const { signal } = controller;
    readList(language, signal).then(terms => {
      if (terms) setLoadError('');
    }).catch(err => {
      if (!signal.aborted) setLoadError(errorMessage(err));
    });
    return () => controller.abort();
  }, [language, visible, attempt, readList]);

  // ─── Changes ─────────────────────────────────────────────

  // One change at a time, in the order of the user's clicks.
  function enqueue(job) {
    const result = queue.current.then(job);
    queue.current = result.catch(() => {});
    inFlight.current.add(result);
    queue.current.then(() => inFlight.current.delete(result));
    return result;
  }

  // What the backend has now. The user's text goes on from this version.
  function accept(term) {
    put([term]);
    if (bases.current.has(term.id)) bases.current.set(term.id, term);
    return term.id;
  }

  // Returns the id of the saved term: another one when a search had deleted the old row.
  async function send(id, action, target, lang) {
    // The version the user was looking at. A newer one must not be overwritten unseen.
    const term = bases.current.get(id) ?? known.current.get(id);
    try {
      return accept(await changeTerm(docId, id, { action, target, revision: term.revision }));
    } catch (err) {
      if (err.response?.status === 404) return addAgain(term, action, target, lang);
      const now = err.response?.data?.term;
      if (!now) throw err;
      accept(now);
      // Not a real conflict: a suggestion arrived in the empty row the user was writing in.
      const suggested = now.suggested && now.state === 'candidate' && term.state === 'candidate' && !term.target;
      if (!suggested) throw err;
      return accept(await changeTerm(docId, id, { action, target, revision: now.revision }));
    }
  }

  async function addAgain(term, action, target, lang) {
    const state = { approve: 'approved', reject: 'rejected' }[action] ?? term.state;
    const replace = now => {
      additions.current += 1;
      remember(now);
      moveDraft(term.id, now);
      setLists(old => {
        const rows = old[lang].filter(t => t.id !== now.id);
        const place = rows.findIndex(t => t.id === term.id);
        return { ...old, [lang]: place < 0 ? [now, ...rows] : rows.with(place, now) };
      });
      return now.id;
    };
    try {
      return replace(await addTerm(docId, lang, term.source, target ?? term.target, state));
    } catch (err) {
      if (err.response?.data?.term) replace(err.response.data.term); // found again meanwhile
      throw err;
    }
  }

  function clearDraft(id, submitted) {
    // Otherwise the user typed on while the request ran.
    if (latestDrafts.current[id] === submitted) setDraft(id, undefined);
  }

  function act(term, action) {
    const { id } = term;
    const draft = latestDrafts.current[id];
    const target = action === 'approve' || action === 'save' ? draft ?? term.target : undefined;
    setBusy(old => [...old, id]);
    setProblem(null);
    enqueue(async () => {
      clearDraft(await send(id, action, target, language), draft);
    }).catch(err => setProblem({ id, message: errorMessage(err) }))
      .finally(() => setBusy(old => old.filter(other => other !== id)));
  }

  function type(term, value) {
    const now = known.current.get(term.id);
    setDraft(term.id, value === now.target ? undefined : value, now);
  }

  // True when the term was added and the form has nothing newer in it: the user may have typed
  // the next term meanwhile. A term that exists already is shown by the form itself.
  async function add() {
    const submitted = latestForms.current[language];
    setProblem(null);
    setBusy(old => [...old, 'form']);
    try {
      await enqueue(() => sendForm(language, submitted));
      return !typed().some(([lang]) => lang === latestLanguage.current);
    } catch (err) {
      setProblem({ id: 'form', message: errorMessage(err) });
      return false;
    } finally {
      setBusy(old => old.filter(id => id !== 'form'));
    }
  }

  async function sendForm(lang, submitted) {
    try {
      putFirst(lang, await addTerm(docId, lang, submitted.source, submitted.target));
      if (latestForms.current[lang] === submitted) setForm(EMPTY_FORM, lang);
    } catch (err) {
      const twin = err.response?.data?.term; // added in another window
      if (twin) putFirst(lang, twin);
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
        // The list of its language holds every term with typed text.
        const lang = Object.keys(latestLists.current).find(key => latestLists.current[key].some(t => t.id === term.id));
        clearDraft(await send(term.id, 'save', value, lang), value);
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
          const terms = await readList(language, signal);
          if (!terms) return;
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
    return () => {
      controller.abort();
      // A batch may be saved without the news of it, so the list is read again at every end.
      if (work === 'suggest') setAttempt(n => n + 1);
    };
  }, [work, using, docId, language, put, readList]);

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
