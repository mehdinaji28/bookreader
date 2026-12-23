import axios from 'axios';

const API = axios.create({
  baseURL: '/api',
  timeout: 60_000,
});

// ─── Upload ──────────────────────────────────────────────────

export async function uploadFile(file) {
  const form = new FormData();
  form.append('file', file);
  const { data } = await API.post('/upload', form);
  return data;
}

// ─── Document ────────────────────────────────────────────────

export async function getDocumentInfo(docId) {
  const { data } = await API.get(`/document/${docId}/info`);
  return data;
}

export async function getPageContent(docId, pageNum, textOnly = false) {
  const { data } = await API.get(`/document/${docId}/page/${pageNum}`, {
    params: textOnly ? { text_only: true } : undefined,
  });
  return data;
}

// ─── Translate (Sync & Stream) ───────────────────────────────

export async function translateText(text, targetLang = 'fa', model = 'gemma4:latest', prevContext = '', nextContext = '') {
  const { data } = await API.post('/translate', {
    text,
    target_lang: targetLang,
    model,
    prev_context: prevContext,
    next_context: nextContext,
  });
  return data;
}

export async function streamTranslateText({
  text,
  targetLang = 'fa',
  model = 'gemma4:latest',
  prevContext = '',
  nextContext = '',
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
    }, 45_000);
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
      }),
      signal: controller.signal,
    });

    if (!response.ok) {
      const errText = await response.text();
      throw new Error(errText || `خطای سرور: ${response.status}`);
    }

    const reader = response.body.getReader();
    const decoder = new TextDecoder('utf-8');
    let accumulated = '';

    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      resetInactivityTimer();
      const chunk = decoder.decode(value, { stream: true });
      accumulated += chunk;
      if (onChunk) {
        onChunk(accumulated, chunk);
      }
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

export async function refineTranslation(originalText, currentTranslation, targetLang = 'fa', model = 'gemma4:latest') {
  const { data } = await API.post('/translate/refine', {
    original_text: originalText,
    current_translation: currentTranslation,
    target_lang: targetLang,
    model,
  });
  return data;
}

// ─── Chat ────────────────────────────────────────────────────

export async function chatWithAI(selectedText, question, context = '', model = 'gemma4:latest') {
  const { data } = await API.post('/chat', {
    selected_text: selectedText,
    question,
    context,
    model,
  });
  return data;
}

// ─── Meta (Models & Languages) ───────────────────────────────

export async function getModels() {
  const { data } = await API.get('/models');
  return data.models;
}

export async function getLanguages() {
  const { data } = await API.get('/languages');
  return data.languages;
}
