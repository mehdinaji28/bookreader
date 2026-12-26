import axios from 'axios';

// All frontend timeouts in one place (milliseconds).
// Calls that wait for Ollama wait longer than the backend does
// (backend/services/ollama_service.py: GENERATE_TIMEOUT = 180 s,
// STREAM_TIMEOUT = 240 s), so the backend's clear error message arrives
// before the browser gives up.
export const TIMEOUTS = {
  default: 60_000, // page, document info, models, languages
  upload: 120_000, // a large book: saving + reading it once
  generate: 200_000, // chat and refine: backend 180 s + margin
  streamSilence: 250_000, // longest silence in a stream: backend 240 s + margin
};

const API = axios.create({
  baseURL: '/api',
  timeout: TIMEOUTS.default,
});

// A readable message for the error bar: the backend's `detail` when there is one.
export function errorMessage(err) {
  const detail = err?.response?.data?.detail;
  if (detail) return typeof detail === 'string' ? detail : JSON.stringify(detail);
  if (err?.code === 'ECONNABORTED') {
    return 'زمان انتظار برای پاسخ تمام شد (Timeout). Ollama و Backend را بررسی کنید.';
  }
  return err?.message || String(err);
}

// Stream errors carry the backend's OLLAMA_DOWN message without an HTTP status.
export function isOllamaDown(err) {
  return err?.response?.status === 503 || errorMessage(err).includes('ollama serve');
}

// Whether the user cancelled the request (stop button), so no error is shown.
export function isAbort(err) {
  return err?.name === 'AbortError' || err?.name === 'CanceledError' || axios.isCancel(err);
}

// ─── Upload ──────────────────────────────────────────────────

export async function getLibrary(language, signal) {
  const { data } = await API.get('/library', { params: { language }, signal });
  return data;
}

export async function openBook(id) {
  const { data } = await API.post('/library/' + id + '/open', null, { timeout: TIMEOUTS.upload });
  return data;
}

export async function uploadFile(file, recover) {
  const form = new FormData();
  form.append('file', file);
  const { data } = await API.post('/upload', form, { params: { recover }, timeout: TIMEOUTS.upload });
  return data;
}

// ─── Document ────────────────────────────────────────────────

export async function getDocumentInfo(docId) {
  const { data } = await API.get(`/document/${docId}/info`);
  return data;
}

export async function getSubjects() {
  const { data } = await API.get('/subjects');
  return data.subjects;
}

// `key` is null for no subject.
export async function setSubject(docId, key) {
  const { data } = await API.post(`/document/${docId}/subject`, { subject: key });
  return data;
}

// A tab closing or switching books only releases its in-memory reader.
export function releaseDocument(docId) {
  return fetch(`/api/document/${docId}/release`, { method: 'POST', keepalive: true })
    .catch(() => { /* The backend may already be offline during pagehide. */ });
}

// Explicit deletion covers all registered copies and the book's local memory.
export async function deleteDocument(docId) {
  const { data } = await API.delete(`/document/${docId}`);
  return data;
}

export async function getPageContent(docId, pageNum, textOnly = false, signal) {
  const { data } = await API.get(`/document/${docId}/page/${pageNum}`, {
    signal,
    params: textOnly ? { text_only: true } : undefined,
  });
  return data;
}

// ─── Translate (Sync & Stream) ───────────────────────────────

export async function translateText(text, targetLang = 'fa', model, prevContext = '', nextContext = '') {
  const { data } = await API.post('/translate', {
    text,
    target_lang: targetLang,
    model,
    prev_context: prevContext,
    next_context: nextContext,
  }, { timeout: TIMEOUTS.generate });
  return data;
}

export async function streamTranslateText({
  text,
  targetLang = 'fa',
  model,
  prevContext = '',
  nextContext = '',
  partial,
  background = false,
  onChunk,
  signal,
}) {
  const controller = new AbortController();
  let timedOut = false;

  const onUserAbort = () => controller.abort();
  if (signal) {
    if (signal.aborted) {
      controller.abort();
    } else {
      signal.addEventListener('abort', onUserAbort, { once: true });
    }
  }

  let timeoutId;
  const resetInactivityTimer = () => {
    clearTimeout(timeoutId);
    timeoutId = setTimeout(() => {
      timedOut = true;
      controller.abort();
    }, TIMEOUTS.streamSilence);
  };

  resetInactivityTimer();

  try {
    const response = await fetch('/api/translate/stream', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({
        text,
        target_lang: targetLang,
        model,
        prev_context: prevContext,
        next_context: nextContext,
        partial,
        background,
      }),
      signal: controller.signal,
    });

    if (!response.ok) {
      const errText = await response.text();
      let detail = errText;
      try {
        detail = JSON.parse(errText).detail || errText;
      } catch {
        // not JSON: keep the raw text
      }
      throw new Error(detail || `خطای سرور: ${response.status}`);
    }

    // The body is NDJSON: one JSON event per line (token / error / done).
    // A network chunk can end in the middle of a line, so the unfinished
    // part waits in `pending` until the rest of it arrives.
    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let accumulated = '';
    let pending = '';
    let finished = false;

    const handleLine = (line) => {
      if (!line.trim()) return;
      const event = JSON.parse(line);
      if (event.type === 'token') {
        accumulated += event.text;
        if (onChunk) onChunk(accumulated, event.text);
      } else if (event.type === 'error') {
        throw new Error(event.message || 'خطای ناشناخته در ترجمه');
      } else if (event.type === 'done') {
        finished = true;
      }
    };

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      resetInactivityTimer();
      pending += decoder.decode(value, { stream: true });
      const lines = pending.split('\n');
      pending = lines.pop();
      lines.forEach(handleLine);
    }
    pending += decoder.decode();
    handleLine(pending);

    if (!finished) {
      throw new Error('ارتباط با سرور وسط ترجمه قطع شد؛ ترجمه کامل نیست.');
    }
    return accumulated;
  } catch (err) {
    if (timedOut) {
      throw new Error('زمان پاسخ‌دهی هوش مصنوعی به پایان رسید (Timeout). لطفاً مطمئن شوید Ollama و Backend هر دو در حال اجرا هستند.');
    }
    throw err;
  } finally {
    clearTimeout(timeoutId);
    if (signal) {
      signal.removeEventListener('abort', onUserAbort);
    }
  }
}

export async function refineTranslation(originalText, currentTranslation, targetLang = 'fa', model, signal) {
  const { data } = await API.post(
    '/translate/refine',
    {
      original_text: originalText,
      current_translation: currentTranslation,
      target_lang: targetLang,
      model,
    },
    { timeout: TIMEOUTS.generate, signal },
  );
  return data;
}

// ─── Chat ────────────────────────────────────────────────────

export const QUICK_LOOK_QUESTION =
  'فقط با توجه به متن همین صفحه، منظور از عبارت انتخاب‌شده را در یک یا دو جملهٔ کوتاه فارسی توضیح بده. نقش آن را در همین جمله روشن کن. اگر متن کافی نیست، صریح بگو. مقدمه و فهرست ننویس.';

export async function chatWithAI(selectedText, question, context = '', model, signal) {
  const { data } = await API.post(
    '/chat',
    {
      selected_text: selectedText,
      question,
      context,
      model,
    },
    { timeout: TIMEOUTS.generate, signal },
  );
  return data;
}

// ─── Meta (Models & Languages) ───────────────────────────────

// { models: [...installed names], default: DEFAULT_MODEL from backend/.env }
export async function getModels() {
  const { data } = await API.get('/models');
  return data;
}

// Names of the models that are in memory now.
export async function getLoadedModels(signal) {
  const { data } = await API.get('/models/loaded', { signal });
  return data.loaded;
}

// Loads the model into memory. No timeout here: the request may wait its turn in the
// backend's queue, and the backend limits the load itself (GENERATE_TIMEOUT).
export function warmModel(model, signal) {
  return API.post('/models/warm', { model }, { signal, timeout: 0 });
}

export async function getLanguages() {
  const { data } = await API.get('/languages');
  return data.languages;
}

export async function getParagraphs(docId, page, language, signal) {
  const { data } = await API.get(`/document/${docId}/page/${page}/paragraphs`, {
    signal, params: { target_lang: language },
  });
  return data.rows;
}

export function recordPosition(docId, page, paragraphId, signal) {
  return API.post(`/document/${docId}/position`, { page, paragraph_id: paragraphId }, { signal });
}

export async function changeVersion(docId, id, body, signal) {
  const { data } = await API.post(`/document/${docId}/paragraphs/${id}/versions`, body,
    { signal, timeout: TIMEOUTS.generate });
  return data;
}

export function stopParagraphJob(docId, jobId) {
  return API.post(`/document/${docId}/jobs/${jobId}/stop`);
}

export function streamParagraphs(docId, body, signal, receive) {
  return streamEvents(`/api/document/${docId}/translate/stream`, body, signal, receive, {
    start: 'شروع ترجمه ممکن نشد.', cut: 'ارتباط پیش از پایان ترجمه قطع شد.',
  });
}

// Reads one NDJSON stream to its last event and returns that event. `messages` says
// what to show when the work does not start, or when the connection is lost on the way.
async function streamEvents(url, body, signal, receive, messages) {
  const controller = new AbortController();
  const abort = () => controller.abort();
  if (signal.aborted) abort();
  signal.addEventListener('abort', abort);
  let timer;
  const reset = () => {
    clearTimeout(timer);
    timer = setTimeout(abort, TIMEOUTS.streamSilence);
  };
  reset();
  try {
    const response = await fetch(url, {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body), signal: controller.signal,
    });
    if (!response.ok) {
      const problem = await response.json().catch(() => ({}));
      throw new Error(typeof problem.detail === 'string' ? problem.detail : messages.start);
    }
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = '';
    while (true) {
      const { done, value } = await reader.read();
      if (done) throw new Error(messages.cut);
      reset();
      const lines = (buffer + value).split('\n');
      buffer = lines.pop();
      for (const line of lines) {
        if (!line.trim()) continue;
        const event = JSON.parse(line);
        receive(event);
        if (['done', 'error', 'stopped'].includes(event.type)) return event;
      }
    }
  } catch (error) {
    if (controller.signal.aborted && !signal.aborted) throw new Error('زمان پاسخ مدل تمام شد.');
    throw error;
  } finally {
    clearTimeout(timer);
    signal.removeEventListener('abort', abort);
  }
}

// ─── Glossary ────────────────────────────────────────────────

export async function getTerms(docId, language, signal) {
  const { data } = await API.get(`/document/${docId}/terms`, { params: { target_lang: language }, signal });
  return data.terms;
}

// { term id: { count, places } } of the translated paragraphs without the approved translation.
export async function getMismatches(docId, language, signal) {
  const { data } = await API.get(`/document/${docId}/terms/mismatches`, { params: { target_lang: language }, signal });
  return data.mismatches;
}

export async function addTerm(docId, language, source, target, state = 'approved') {
  const { data } = await API.post(`/document/${docId}/terms`, { source, target, target_lang: language, state });
  return data;
}

// `body` is { action, revision, target }. A 409 answer carries the term as it is now.
export async function changeTerm(docId, id, body) {
  const { data } = await API.post(`/document/${docId}/terms/${id}`, body);
  return data;
}

// `kind` is 'scan' (read the whole book, no model), 'suggest' (ask the model for every empty
// term) or 'translate' (ask it for one term, without saving).
export function streamTerms(docId, kind, body, signal, receive) {
  return streamEvents(`/api/document/${docId}/terms/${kind}`, body, signal, receive, {
    start: 'این کار شروع نشد.', cut: 'ارتباط با برنامه پیش از پایان کار قطع شد.',
  });
}
