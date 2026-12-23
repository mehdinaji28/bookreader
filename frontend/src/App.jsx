import { useState, useEffect, useCallback, useRef } from 'react';
import { FiColumns, FiHelpCircle, FiMessageSquare } from 'react-icons/fi';
import AppHeader from './components/AppHeader';
import SideNav from './components/SideNav';
import { fileProblem } from './lib/fileProblem';
import Welcome from './components/Welcome';
import SourcePane from './components/SourcePane';
import TranslationPane from './components/TranslationPane';
import PagePill from './components/PagePill';
import TextSettings from './components/TextSettings';
import { DEFAULT_TEXT_SETTINGS, textSettingsStyle } from './lib/reading';
import ChatDrawer from './components/ChatDrawer';
import QuickLook from './components/QuickLook';
import ShortcutsDialog from './components/ShortcutsDialog';
import ErrorBar from './components/ErrorBar';
import ConfirmDialog from './components/ConfirmDialog';
import { fa, useStoredState } from './lib/ui';
import {
  uploadFile,
  deleteDocument,
  getPageContent,
  streamTranslateText,
  refineTranslation,
  chatWithAI,
  QUICK_LOOK_QUESTION,
  getModels,
  getLanguages,
  errorMessage,
  isAbort,
  isOllamaDown,
} from './services/api';

const READING_MODES = [
  ['side', 'کنار هم'],
  ['inter', 'یک‌درمیان'],
  ['only', 'فقط ترجمه'],
];

function joinContinuation(partial, suffix) {
  if (!partial) return suffix;
  // Some models omit the space at the beginning of a new response.
  const space = /[\p{L}\p{N}]$/u.test(partial) && /^[\p{L}\p{N}]/u.test(suffix);
  return partial + (space ? ' ' : '') + suffix;
}

export default function App() {
  // ─── Theme and settings ──────────────────────────────────
  const [dark, setDark] = useState(() => localStorage.getItem('dark') === 'true');
  const [error, setError] = useState(''); // document-level errors (ErrorBar)
  const [models, setModels] = useState([]);
  const [defaultModel, setDefaultModel] = useState('');
  const [modelsState, setModelsState] = useState('loading'); // 'loading' | 'ok' | 'offline'
  // the last model the user picked survives a page refresh
  const [selectedModel, setSelectedModel] = useState(() => localStorage.getItem('model') || '');
  const [languages, setLanguages] = useState({
    fa: { name: 'فارسی (Persian)', target_name: 'Persian (Farsi)' },
    en: { name: 'English', target_name: 'English' },
    ar: { name: 'العربية (Arabic)', target_name: 'Arabic' },
    fr: { name: 'Français (French)', target_name: 'French' },
    de: { name: 'Deutsch (German)', target_name: 'German' },
  });
  const [targetLang, setTargetLang] = useState('fa');

  // Reading preferences, kept across refreshes
  const [readingMode, setReadingMode] = useStoredState('readingMode', 'side');
  const [panesSwapped, setPanesSwapped] = useStoredState('panesSwapped', false);
  const [textSettings, setTextSettings] = useStoredState('textSettings', DEFAULT_TEXT_SETTINGS);
  const [sourceView, setSourceView] = useState('text'); // 'text' | 'image'

  // ─── Document and pages ──────────────────────────────────
  const [docId, setDocId] = useState(null);
  // The open document's id, readable inside async code. A reply that arrives
  // for another id (the document was deleted or replaced meanwhile) is ignored.
  const docIdRef = useRef(null);
  const [docInfo, setDocInfo] = useState(null);
  const [currentPage, setCurrentPage] = useState(1);
  const [pageData, setPageData] = useState(null);
  const [pageLoading, setPageLoading] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const fileInputRef = useRef(null);

  // Source text of pages already read, for the context across page borders
  const pageTextsRef = useRef({});

  // ─── Translations, per "<page>_<lang>" ───────────────────
  // { text, kind: 'raw' | 'refined' | 'edited', prev: { text, kind } | null }
  const [translations, setTranslations] = useState({});
  // Errors shown inside the translation pane: { message, down, action }
  const [pageErrors, setPageErrors] = useState({});
  // The one job using the model: { key, action: 'translate' | 'refine' } or null
  const [busy, setBusy] = useState(null);
  const abortControllerRef = useRef(null);

  const [preTranslate, setPreTranslate] = useStoredState('preTranslate', false);
  const background = useRef(null);
  const cacheKey = `${currentPage}_${targetLang}`;
  const busyHere = busy?.key === cacheKey ? busy.action : null;
  const activeEntry = translations[cacheKey];

  // ─── Chat ────────────────────────────────────────────────
  const [selectedText, setSelectedText] = useState('');
  const [narrow, setNarrow] = useState(() => window.matchMedia('(width < 1000px)').matches);
  useEffect(() => {
    const media = window.matchMedia('(width < 1000px)');
    const onChange = () => setNarrow(media.matches);
    media.addEventListener('change', onChange);
    return () => media.removeEventListener('change', onChange);
  }, []);
  const [chatOpen, setChatOpen] = useState(false);
  const [shortcuts, setShortcuts] = useState(false);
  const [lookup, setLookup] = useState(null);
  const lookupRequest = useRef(null);
  const chatRequest = useRef(null);
  const [chatLoading, setChatLoading] = useState(false);

  // ─── Effects ─────────────────────────────────────────────

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark);
    localStorage.setItem('dark', dark);
  }, [dark]);

  // Installed models from Ollama (again after "try again" on a connection error)
  const loadModels = useCallback(() => {
    getModels()
      .then(({ models: installed, default: fallback }) => {
        setModels(installed);
        setDefaultModel(fallback);
        setModelsState('ok');
        // A missing saved model stays visible until the user picks another.
        setSelectedModel((saved) => saved || fallback);
        if (installed.length === 0) {
          setError('هیچ مدلی در Ollama نصب نیست. یک مدل نصب کنید: ollama pull ' + fallback);
        }
      })
      .catch((err) => {
        setModelsState('offline');
        setError('فهرست مدل‌ها گرفته نشد: ' + errorMessage(err));
      });
  }, []);

  useEffect(() => {
    loadModels();
    getLanguages()
      .then((langs) => {
        if (langs && Object.keys(langs).length > 0) {
          setLanguages(langs);
        }
      })
      .catch((err) => console.error('Error fetching languages:', err));
  }, [loadModels]);

  useEffect(() => {
    if (selectedModel) localStorage.setItem('model', selectedModel);
  }, [selectedModel]);

  // Loading starts in the upload/navigation handler. Ignore late replies
  // after the user has switched pages or replaced the document.
  useEffect(() => {
    if (!docId) return;
    const controller = new AbortController();
    const { signal } = controller;
    getPageContent(docId, currentPage, false, signal)
      .then((data) => {
        if (signal.aborted) return;
        setPageData(data);
        if (data?.text) pageTextsRef.current[currentPage] = data.text;
      })
      .catch((err) => {
        if (!signal.aborted) setError('خطا در خواندن صفحه: ' + errorMessage(err));
      })
      .finally(() => {
        if (!signal.aborted) setPageLoading(false);
      });
    return () => controller.abort();
  }, [docId, currentPage]);

  // ─── Model status for the header chip ────────────────────
  let modelStatus = 'ready';
  if (modelsState === 'loading') modelStatus = 'loading';
  else if (modelsState === 'offline') modelStatus = 'offline';
  else if (selectedModel && !models.includes(selectedModel)) modelStatus = 'missing';
  else if (busy?.preparing) modelStatus = 'preparing';

  // ─── Document handlers ───────────────────────────────────

  const handleFileSelect = async (file) => {
    const problem = fileProblem(file);
    if (problem) {
      setError(problem);
      return;
    }
    try {
      setUploading(true);
      setError('');
      const info = await uploadFile(file);
      abortControllerRef.current?.abort(); // a job for the previous document stops
      abortControllerRef.current = null;
      setBusy(null);
      docIdRef.current = info.document_id;
      setDocId(info.document_id);
      setDocInfo(info);
      setPageLoading(true);
      setPageData(null);
      setCurrentPage(1);
      setTranslations({}); // the cache belongs to one document
      setPageErrors({});
      pageTextsRef.current = {};
      resetConversation();
      setSourceView('text');
    } catch (err) {
      setError('خطا در بارگذاری فایل: ' + errorMessage(err));
    } finally {
      setUploading(false);
    }
  };

  // Delete the open document from the server (file and record), after the dialog
  const handleDeleteDocument = async () => {
    setConfirmDelete(false);
    if (!docId) return;
    try {
      await deleteDocument(docId);
    } catch (err) {
      // 404: the server no longer knows it (e.g. it restarted), so it is gone already
      if (err?.response?.status !== 404) {
        setError('خطا در حذف سند: ' + errorMessage(err));
        return;
      }
    }
    closeDocument();
  };

  // Back to the empty state. Only after the delete worked, so a failed delete
  // (409) leaves the translation running.
  const closeDocument = () => {
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    setBusy(null);
    docIdRef.current = null;
    setDocId(null);
    setDocInfo(null);
    setPageData(null);
    setPageLoading(false); // a page that was still loading will be ignored
    setCurrentPage(1);
    setTranslations({});
    setPageErrors({});
    pageTextsRef.current = {};
    resetConversation();
  };

  const handlePageChange = (page) => {
    if (page !== currentPage && page >= 1 && page <= (docInfo?.total_pages || 1)) {
      setPageData(null);
      setPageLoading(true);
      closeLookup();
      setSelectedText('');
      setCurrentPage(page);
    }
  };

  // ─── Translation handlers ────────────────────────────────

  const setEntry = (key, entry) =>
    setTranslations((prev) => {
      const next = { ...prev };
      if (entry) next[key] = entry;
      else delete next[key];
      return next;
    });

  const setPageError = (key, value) =>
    setPageErrors((prev) => {
      const next = { ...prev };
      if (value) next[key] = value;
      else delete next[key];
      return next;
    });

  // End of the previous page and start of the next one, for split sentences
  const getBoundaryContext = async (signal) => {
    const dId = docId;
    let prevContext = '';
    let nextContext = '';

    if (currentPage > 1) {
      let prevText = pageTextsRef.current[currentPage - 1];
      if (!prevText && docId) {
        try {
          const prevData = await getPageContent(docId, currentPage - 1, true, signal);
          prevText = prevData?.text || '';
          if (docIdRef.current === dId) pageTextsRef.current[currentPage - 1] = prevText;
        } catch {}
      }
      if (prevText) {
        prevContext = prevText.slice(-350);
      }
    }

    if (docInfo && currentPage < docInfo.total_pages) {
      let nextText = pageTextsRef.current[currentPage + 1];
      if (!nextText && docId) {
        try {
          const nextData = await getPageContent(docId, currentPage + 1, true, signal);
          nextText = nextData?.text || '';
          if (docIdRef.current === dId) pageTextsRef.current[currentPage + 1] = nextText;
        } catch {}
      }
      if (nextText) {
        nextContext = nextText.slice(0, 350);
      }
    }

    return { prevContext, nextContext };
  };

  // Live stream of the page's translation
  const handleTranslate = async (resume = false) => {
    if (!pageData?.text) return;

    background.current?.abort();
    abortControllerRef.current?.abort();
    // this run's own controller: the ref may be cleared (Stop) or replaced
    // (a refine started after Stop) while this run is still awaiting
    const controller = new AbortController();
    abortControllerRef.current = controller;

    const key = cacheKey;
    const before = translations[key]; // restored if this run fails
    const partial = resume === true ? before?.text : undefined;
    let text = partial || '';
    let preparing = true;
    const raw = () => ({ text, kind: 'raw', prev: null });
    controller.signal.addEventListener('abort', () => {
      setEntry(key, text.trim() ? { ...raw(), stopped: true } : before);
    }, { once: true });
    setBusy({ key, action: 'translate', preparing: true });
    setPageError(key, null);
    setEntry(key, raw());

    try {
      const { prevContext, nextContext } = await getBoundaryContext(controller.signal);
      if (controller.signal.aborted) return; // Stop was pressed meanwhile

      const result = await streamTranslateText({
        partial,
        text: pageData.text,
        targetLang,
        model: selectedModel,
        prevContext,
        nextContext,
        signal: controller.signal,
        onChunk: (accumulated) => {
          if (controller.signal.aborted) return;
          if (preparing) {
            preparing = false;
            setBusy({ key, action: 'translate' });
          }
          // Model tokens may split a word. Keep the final fragment pending
          // so a stopped page ends at a boundary the model can resume from.
          const complete = accumulated.replace(/[^\s]+$/u, '');
          if (!complete) return;
          const visible = joinContinuation(partial, complete);
          if (visible === text) return;
          text = visible;
          setEntry(key, raw());
        },
      });
      if (controller.signal.aborted) return;
      if (!result.trim()) throw new Error('مدل ترجمه‌ای برنگرداند.');
      text = joinContinuation(partial, result);
      setEntry(key, raw());
    } catch (err) {
      if (!controller.signal.aborted && !isAbort(err)) {
        // a half-finished translation that ended in an error is not kept;
        // the translation from before this run comes back
        setEntry(key, before);
        setPageError(key, { message: errorMessage(err), down: isOllamaDown(err), action: 'translate', resume: Boolean(partial) });
      }
    } finally {
      if (abortControllerRef.current === controller) {
        setBusy(null);
        abortControllerRef.current = null;
      }
    }
  };

  const handleStopTranslation = () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
      setBusy(null);
    }
  };

  // "Make it smoother": the model rewrites the translation; the old one is kept
  const handleRefine = async () => {
    const current = translations[cacheKey];
    if (!pageData?.text || !current?.text) return;
    background.current?.abort();
    abortControllerRef.current?.abort();
    // the same stop button cancels a refine too
    const controller = new AbortController();
    abortControllerRef.current = controller;
    const key = cacheKey;
    setBusy({ key, action: 'refine' });
    setPageError(key, null);
    try {
      const result = await refineTranslation(
        pageData.text,
        current.text,
        targetLang,
        selectedModel,
        controller.signal
      );
      if (controller.signal.aborted) return;
      if (!result.translated_text?.trim()) throw new Error('مدل متنی برنگرداند.');
      setEntry(key, {
        text: result.translated_text,
        kind: 'refined',
        prev: { text: current.text, kind: current.kind },
      });
    } catch (err) {
      if (!controller.signal.aborted && !isAbort(err)) {
        setPageError(key, { message: errorMessage(err), down: isOllamaDown(err), action: 'refine' });
      }
    } finally {
      if (abortControllerRef.current === controller) {
        setBusy(null);
        abortControllerRef.current = null;
      }
    }
  };

  // Back to the version before the last refine or manual edit
  const handleUndo = () => {
    const current = translations[cacheKey];
    if (current?.prev) setEntry(cacheKey, { ...current.prev, prev: null });
  };

  const handleSaveEdit = (text) => {
    const current = translations[cacheKey];
    setEntry(cacheKey, {
      text,
      kind: 'edited',
      prev: current ? { text: current.text, kind: current.kind } : null,
    });
  };

  const handleRetry = () => {
    const err = pageErrors[cacheKey];
    if (err?.down) {
      setModelsState('loading');
      loadModels();
    }
    if (err?.action === 'refine') handleRefine();
    else handleTranslate(err?.resume);
  };

  // ─── Chat handlers ───────────────────────────────────────

  const closeLookup = () => {
    lookupRequest.current?.abort();
    setLookup(null);
  };

  const resetConversation = () => {
    closeLookup();
    chatRequest.current?.abort();
    setChatOpen(false);
    setChatLoading(false);
    setSelectedText('');
    setShortcuts(false);
  };

  const handleTextSelect = async (text, rect = window.getSelection()?.getRangeAt(0).getBoundingClientRect()) => {
    if (!rect || !text) return;
    background.current?.abort();
    lookupRequest.current?.abort();
    const controller = new AbortController();
    lookupRequest.current = controller;
    setLookup({ text, rect });
    try {
      const result = await chatWithAI(text, QUICK_LOOK_QUESTION, pageData?.text || '', selectedModel, controller.signal);
      if (!result.answer?.trim()) throw new Error('پاسخی دریافت نشد.');
      if (!controller.signal.aborted) setLookup({ text, rect, answer: result.answer });
    } catch (err) {
      if (!controller.signal.aborted) setLookup({ text, rect, error: errorMessage(err) });
    }
  };

  const handleChat = async (text, question) => {
    if (!text && !pageData?.text) throw new Error('متنی برای پرسش در این صفحه نیست.');
    background.current?.abort();
    const controller = new AbortController();
    chatRequest.current = controller;
    setChatLoading(true);
    try {
      const result = await chatWithAI(text || pageData.text, question, text ? pageData?.text : '', selectedModel, controller.signal);
      return result.answer;
    } catch (err) {
      throw new Error(errorMessage(err), { cause: err });
    } finally {
      if (!controller.signal.aborted) setChatLoading(false);
    }
  };

  useEffect(() => {
    if (!docId || confirmDelete || shortcuts) return;
    const onKey = (event) => {
      if (event.defaultPrevented || event.isComposing || event.altKey || event.metaKey) return;
      const { code, target } = event;
      if (code === 'Escape') {
        if (lookup) closeLookup();
        else if (chatOpen) setChatOpen(false);
        else if (busy) handleStopTranslation();
        return;
      }
      if (narrow && chatOpen && !event.ctrlKey) return;
      if (target.closest('input, textarea, select, [contenteditable], [role="dialog"], [role="listbox"], [role="menu"]')) return;
      if (event.ctrlKey && code === 'KeyK') {
        event.preventDefault();
        closeLookup();
        setChatOpen((open) => !open);
      } else if (!event.ctrlKey && !lookup) {
        if (code === 'ArrowLeft') handlePageChange(currentPage + 1);
        else if (code === 'ArrowRight') handlePageChange(currentPage - 1);
        else if (code === 'KeyT' && !busyHere && !document.querySelector('#edit-translation')) {
          handleTranslate(Boolean(activeEntry?.stopped));
        } else if (code === 'Slash' && event.shiftKey) setShortcuts(true);
        else return;
        event.preventDefault();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  // ─── Layout ──────────────────────────────────────────────

  const totalPages = docInfo?.total_pages || 0;

  const nextKey = `${currentPage + 1}_${targetLang}`;
  const nextReady = translations[nextKey]?.text && !translations[nextKey].stopped && busy?.key !== nextKey;
  const shouldQueue = Boolean(preTranslate && currentPage < totalPages &&
    activeEntry?.text && !activeEntry.stopped && !translations[nextKey] && !pageErrors[nextKey]);

  const lookingUp = Boolean(lookup && !lookup.answer && !lookup.error);
  // A background job never publishes partial text. Foreground actions abort
  // it immediately, then the effect can retry when the model is idle.
  useEffect(() => {
    if (!shouldQueue || busy || chatLoading || lookingUp || !pageData?.text) return;
    const controller = new AbortController();
    background.current = controller;
    const { signal } = controller;
    const page = currentPage + 1;
    const readText = async (n) => {
      if (n > totalPages) return '';
      return pageTextsRef.current[n] || (await getPageContent(docId, n, true, signal)).text;
    };
    async function run() {
      try {
        const text = await readText(page);
        if (signal.aborted) return;
        if (!text?.trim()) throw new Error('متنی برای ترجمه در این صفحه نیست.');
        const next = await readText(page + 1);
        if (signal.aborted) return;
        const translated = await streamTranslateText({
          text, targetLang, model: selectedModel, signal,
          prevContext: pageData.text.slice(-350), nextContext: next?.slice(0, 350),
        });
        if (!translated.trim()) throw new Error('مدل ترجمه‌ای برنگرداند.');
        if (!signal.aborted) setEntry(nextKey, { text: translated, kind: 'raw', prev: null });
      } catch (err) {
        if (!signal.aborted) setPageError(nextKey, {
          message: errorMessage(err), down: isOllamaDown(err), action: 'translate',
        });
      }
    }
    run();
    return () => controller.abort();
  }, [shouldQueue, busy, chatLoading, lookingUp, currentPage, docId, nextKey, pageData, selectedModel, targetLang, totalPages]);

  const translationPane = (layout) => (
    <TranslationPane
      key={cacheKey} // a page's edit box does not follow the user to another page
      entry={activeEntry}
      busy={busyHere}
      error={pageErrors[cacheKey]}
      sourceText={pageData?.text || ''}
      showSource={readingMode === 'inter'}
      layout={layout}
      targetLang={targetLang}
      canGoNext={currentPage < totalPages}
      pageLoading={pageLoading}
      onTranslate={() => handleTranslate()}
      onContinue={() => handleTranslate(true)}
      prefetch={{
        enabled: preTranslate,
        toggle: () => setPreTranslate((value) => !value),
        status: !preTranslate ? '' : nextReady ? `صفحهٔ ${fa(currentPage + 1)} آماده است`
          : shouldQueue ? 'در صف · منتظر کارت گرافیک' : '',
      }}
      onRefine={handleRefine}
      onStop={handleStopTranslation}
      onUndo={handleUndo}
      onSaveEdit={handleSaveEdit}
      onRetry={handleRetry}
      onDismissError={() => setPageError(cacheKey, null)}
      onNext={() => handlePageChange(currentPage + 1)}
      onTextSelect={handleTextSelect}
    />
  );

  const sourcePane = (
    <SourcePane
      pageData={pageData}
      currentPage={currentPage}
      loading={pageLoading}
      view={sourceView}
      onViewChange={setSourceView}
      onTextSelect={handleTextSelect}
    />
  );

  return (
    <div
      className="h-dvh flex flex-col bg-page text-ink font-sans select-none"
      style={textSettingsStyle(textSettings)}
    >
      <div inert={narrow && chatOpen}>
        <AppHeader
          docInfo={docInfo}
          currentPage={currentPage}
          onOpenNew={() => fileInputRef.current?.click()}
          onDelete={() => setConfirmDelete(true)}
          languages={languages}
          targetLang={targetLang}
          onLangChange={(lang) => { closeLookup(); setTargetLang(lang); }}
          modelMenu={{ models, defaultModel, selectedModel, status: modelStatus, onSelect: setSelectedModel }}
          dark={dark}
          onToggleDark={() => setDark(!dark)}
        />

        <ErrorBar message={error} onClose={() => setError('')} />
      </div>

      {/* "Open a new document…" in the document menu */}
      <input
        ref={fileInputRef}
        type="file"
        accept=".pdf,.docx,.epub"
        className="hidden"
        tabIndex={-1}
        aria-hidden="true"
        onChange={(e) => {
          if (e.target.files?.[0]) handleFileSelect(e.target.files[0]);
          e.target.value = '';
        }}
      />

      {docInfo ? (
        <div className="flex-1 flex min-h-0">
          <SideNav current="reading" />

          <main inert={narrow && chatOpen} className="@container flex-1 min-w-0 flex flex-col gap-2.5 px-5 max-sm:px-3 py-3 overflow-auto select-text">
            <div className="flex flex-wrap items-center justify-between gap-3">
              <div role="group" aria-label="حالت خواندن" className="flex p-[3px] rounded-[10px] bg-segment">
                {READING_MODES.map(([mode, label]) => (
                  <button
                    key={mode}
                    type="button"
                    aria-pressed={readingMode === mode}
                    onClick={() => setReadingMode(mode)}
                    className={`h-[34px] px-3.5 rounded-lg text-[13px] ${
                      readingMode === mode ? 'bg-surface text-ink shadow-sm' : 'text-ink-2'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
              <div className="flex items-center gap-1.5">
                {readingMode === 'side' && (
                  <button
                    type="button"
                    onClick={() => setPanesSwapped((s) => !s)}
                    aria-label="جابه‌جایی پنل‌ها"
                    aria-pressed={panesSwapped}
                    title="جابه‌جایی جای متن اصلی و ترجمه"
                    className="w-9 h-9 rounded-lg flex items-center justify-center text-ink-2 hover:bg-sunken"
                  >
                    <FiColumns size={17} aria-hidden="true" />
                  </button>
                )}
                <button type="button" onClick={() => setShortcuts(true)} aria-label="میان‌بُرهای صفحه‌کلید"
                  title="میان‌بُرها (?)" className="size-9 grid place-items-center rounded-lg hover:bg-sunken text-ink-2">
                  <FiHelpCircle size={17} />
                </button>
                <TextSettings settings={textSettings} onChange={setTextSettings} />
              </div>
            </div>

            {readingMode === 'side' ? (
              <div className="flex-1 min-h-[420px] flex gap-3.5 @max-[694px]:flex-col @max-[694px]:min-h-[780px] @max-[694px]:[&>section]:basis-0">
                {panesSwapped ? (
                  <>
                    {translationPane('pane')}
                    {sourcePane}
                  </>
                ) : (
                  <>
                    {sourcePane}
                    {translationPane('pane')}
                  </>
                )}
              </div>
            ) : (
              <div className="flex-1 min-h-[420px] flex">{translationPane('column')}</div>
            )}

            <div className="relative shrink-0">
              <PagePill
                key={currentPage}
                currentPage={currentPage}
                totalPages={totalPages}
                onPageChange={handlePageChange}
                disabled={pageLoading}
              />
              {!chatOpen && (
                <button id="open-chat" type="button" onClick={() => { closeLookup(); setChatOpen(true); }}
                  className="absolute bottom-1 left-1 flex items-center gap-2 h-11 px-4 rounded-xl border border-line-strong bg-surface shadow-card text-sm font-semibold hover:bg-sunken max-sm:px-3 max-sm:left-0"
                  aria-label="گفتگو با متن">
                  <FiMessageSquare size={17} /><span className="max-sm:hidden">گفتگو با متن</span>
                </button>
              )}
            </div>
          </main>

          {lookup && (
            <QuickLook lookup={lookup} onClose={closeLookup}
              onRetry={() => handleTextSelect(lookup.text, lookup.rect)}
              onContinue={() => {
                setSelectedText(lookup.text);
                closeLookup();
                setChatOpen(true);
              }} />
          )}
          {shortcuts && <ShortcutsDialog onClose={() => setShortcuts(false)} />}
          <ChatDrawer
            key={docId}
            open={chatOpen}
            onClose={() => setChatOpen(false)}
            selectedText={selectedText}
            onClearSelectedText={() => setSelectedText('')}
            onChat={handleChat}
            loading={chatLoading}
          />
        </div>
      ) : (
        <Welcome
          onFile={handleFileSelect}
          uploading={uploading}
          modelName={selectedModel}
          modelStatus={modelStatus}
          targetName={languages[targetLang]?.name || targetLang}
        />
      )}

      <ConfirmDialog
        open={confirmDelete}
        title={`«${docInfo?.filename ?? ''}» حذف شود؟`}
        body="فایل آپلودشده و ترجمه‌های این جلسه پاک می‌شوند و برگشت‌پذیر نیست."
        confirmLabel="حذف کن"
        onConfirm={handleDeleteDocument}
        onCancel={() => setConfirmDelete(false)}
      />
    </div>
  );
}
