import { useState, useEffect, useCallback, useRef } from 'react';
import { FiColumns } from 'react-icons/fi';
import AppHeader from './components/AppHeader';
import SideNav from './components/SideNav';
import Welcome, { fileProblem } from './components/Welcome';
import SourcePane from './components/SourcePane';
import TranslationPane from './components/TranslationPane';
import PagePill from './components/PagePill';
import TextSettings, { DEFAULT_TEXT_SETTINGS, textSettingsStyle } from './components/TextSettings';
import ChatBox from './components/ChatBox';
import ErrorBar from './components/ErrorBar';
import ConfirmDialog from './components/ConfirmDialog';
import { useStoredState } from './lib/ui';
import {
  uploadFile,
  deleteDocument,
  getPageContent,
  streamTranslateText,
  refineTranslation,
  chatWithAI,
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

  const cacheKey = `${currentPage}_${targetLang}`;
  const activeEntry = translations[cacheKey];

  // ─── Chat ────────────────────────────────────────────────
  const [selectedText, setSelectedText] = useState('');
  const [chatLoading, setChatLoading] = useState(false);

  // ─── Effects ─────────────────────────────────────────────

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark);
    localStorage.setItem('dark', dark);
  }, [dark]);

  // Installed models from Ollama (again after "try again" on a connection error)
  const loadModels = useCallback(() => {
    setModelsState('loading');
    getModels()
      .then(({ models: installed, default: fallback }) => {
        setModels(installed);
        setDefaultModel(fallback);
        setModelsState('ok');
        // keep the remembered model if it is still installed; otherwise the
        // default from backend/.env (if that is missing too, the backend says
        // which model to pull when the user translates)
        setSelectedModel((saved) => (saved && installed.includes(saved) ? saved : fallback));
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

  // Load the current page
  const loadPage = useCallback(async (dId, page) => {
    if (!dId) return;
    setPageLoading(true);
    try {
      const data = await getPageContent(dId, page);
      if (docIdRef.current !== dId) return;
      setPageData(data);
      if (data?.text) {
        pageTextsRef.current[page] = data.text;
      }
    } catch (err) {
      if (docIdRef.current !== dId) return;
      setError('خطا در خواندن صفحه: ' + errorMessage(err));
      setPageData(null);
    } finally {
      if (docIdRef.current === dId) setPageLoading(false);
    }
  }, []);

  useEffect(() => {
    if (docId) loadPage(docId, currentPage);
  }, [docId, currentPage, loadPage]);

  // ─── Model status for the header chip ────────────────────
  let modelStatus = 'ready';
  if (modelsState === 'loading') modelStatus = 'loading';
  else if (modelsState === 'offline') modelStatus = 'offline';
  else if (selectedModel && !models.includes(selectedModel)) modelStatus = 'missing';
  else if (busy?.action === 'translate' && !translations[busy.key]?.text) modelStatus = 'preparing';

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
      setPageData(null);
      setCurrentPage(1);
      setTranslations({}); // the cache belongs to one document
      setPageErrors({});
      pageTextsRef.current = {};
      setSelectedText('');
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
    setSelectedText('');
  };

  const handlePageChange = (page) => {
    if (page >= 1 && page <= (docInfo?.total_pages || 1)) {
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
  const getBoundaryContext = async () => {
    const dId = docId;
    let prevContext = '';
    let nextContext = '';

    if (currentPage > 1) {
      let prevText = pageTextsRef.current[currentPage - 1];
      if (!prevText && docId) {
        try {
          const prevData = await getPageContent(docId, currentPage - 1, true);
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
          const nextData = await getPageContent(docId, currentPage + 1, true);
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
  const handleTranslate = async () => {
    if (!pageData?.text) return;

    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    // this run's own controller: the ref may be cleared (Stop) or replaced
    // (a refine started after Stop) while this run is still awaiting
    const controller = new AbortController();
    abortControllerRef.current = controller;

    const key = cacheKey;
    const before = translations[key]; // restored if this run fails
    setBusy({ key, action: 'translate' });
    setPageError(key, null);
    setEntry(key, { text: '', kind: 'raw', prev: null });

    try {
      const { prevContext, nextContext } = await getBoundaryContext();
      if (controller.signal.aborted) return; // Stop was pressed meanwhile

      await streamTranslateText({
        text: pageData.text,
        targetLang,
        model: selectedModel,
        prevContext,
        nextContext,
        signal: controller.signal,
        onChunk: (accumulated) => setEntry(key, { text: accumulated, kind: 'raw', prev: null }),
      });
    } catch (err) {
      if (!isAbort(err)) {
        // a half-finished translation that ended in an error is not kept;
        // the translation from before this run comes back
        setEntry(key, before);
        setPageError(key, { message: errorMessage(err), down: isOllamaDown(err), action: 'translate' });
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
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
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
      setEntry(key, {
        text: result.translated_text,
        kind: 'refined',
        prev: { text: current.text, kind: current.kind },
      });
    } catch (err) {
      if (!isAbort(err)) {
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
    if (err?.down) loadModels(); // Ollama may be back: read the model list again
    if (err?.action === 'refine') handleRefine();
    else handleTranslate();
  };

  // ─── Chat handlers ───────────────────────────────────────

  const handleTextSelect = (text) => {
    setSelectedText(text);
  };

  const handleChat = async (text, question) => {
    setChatLoading(true);
    try {
      const result = await chatWithAI(text, question, pageData?.text || '', selectedModel);
      return result.answer;
    } catch (err) {
      throw new Error(errorMessage(err), { cause: err });
    } finally {
      setChatLoading(false);
    }
  };

  // ─── Layout ──────────────────────────────────────────────

  const busyHere = busy?.key === cacheKey ? busy.action : null;
  const totalPages = docInfo?.total_pages || 0;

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
      onTranslate={handleTranslate}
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
      className="h-screen flex flex-col bg-page text-ink font-sans select-none"
      style={textSettingsStyle(textSettings)}
    >
      <AppHeader
        docInfo={docInfo}
        currentPage={currentPage}
        onOpenNew={() => fileInputRef.current?.click()}
        onDelete={() => setConfirmDelete(true)}
        languages={languages}
        targetLang={targetLang}
        onLangChange={setTargetLang}
        modelMenu={{ models, defaultModel, selectedModel, status: modelStatus, onSelect: setSelectedModel }}
        dark={dark}
        onToggleDark={() => setDark(!dark)}
      />

      <ErrorBar message={error} onClose={() => setError('')} />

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

          <main className="flex-1 min-w-0 flex flex-col gap-2.5 px-5 py-3 overflow-auto select-text">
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
                <TextSettings settings={textSettings} onChange={setTextSettings} />
              </div>
            </div>

            {readingMode === 'side' ? (
              <div className="flex-1 min-h-[420px] flex flex-wrap gap-3.5">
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

            <PagePill
              currentPage={currentPage}
              totalPages={totalPages}
              onPageChange={handlePageChange}
              disabled={pageLoading}
            />
          </main>

          <ChatBox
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
