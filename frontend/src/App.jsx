import { useState, useEffect, useCallback, useRef } from 'react';
import { flushSync } from 'react-dom';
import { FiColumns, FiHelpCircle, FiMessageSquare } from 'react-icons/fi';
import AppHeader from './components/AppHeader';
import SideNav from './components/SideNav';
import { fileProblem } from './lib/fileProblem';
import Library from './components/Library';
import ParagraphReader from './components/ParagraphReader';
import Glossary from './components/Glossary';
import PagePill from './components/PagePill';
import Segmented from './components/Segmented';
import TextSettings from './components/TextSettings';
import { DEFAULT_TEXT_SETTINGS, migrateTextSettings, textSettingsStyle } from './lib/reading';
import ChatDrawer from './components/ChatDrawer';
import QuickLook from './components/QuickLook';
import ShortcutsDialog from './components/ShortcutsDialog';
import ErrorBar from './components/ErrorBar';
import ConfirmDialog from './components/ConfirmDialog';
import { useStoredState } from './lib/ui';
import useSubject from './lib/useSubject';
import useWarmup from './lib/useWarmup';
import {
  uploadFile,
  openBook,
  releaseDocument,
  deleteDocument,
  getPageContent,
  chatWithAI,
  QUICK_LOOK_QUESTION,
  getModels,
  getLanguages,
  errorMessage,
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
  const [textSettings, setTextSettings] = useStoredState('textSettings', DEFAULT_TEXT_SETTINGS, migrateTextSettings);
  const [sourceView, setSourceView] = useState('image'); // 'text' | 'image'

  // ─── Document and pages ──────────────────────────────────
  const [docId, setDocId] = useState(null);
  const [docInfo, setDocInfo] = useState(null);
  const [currentPage, setCurrentPage] = useState(1);
  const [pageData, setPageData] = useState(null);
  const [pageLoading, setPageLoading] = useState(false);
  const [pageError, setPageError] = useState('');
  const [pageAttempt, setPageAttempt] = useState(0);
  const [uploading, setUploading] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleteError, setDeleteError] = useState(''); // shown inside the delete confirmation
  const [leaving, setLeaving] = useState(null); // unsaved edits: { file, error } while the user decides
  const [missing, setMissing] = useState(null);
  const [refresh, setRefresh] = useState(0);
  const recovery = useRef(null);
  const fileInputRef = useRef(null);

  const subject = useSubject(docId, docInfo?.subject);
  const savingSubject = subject.status === 'saving';

  const reader = useRef(null);
  const glossary = useRef(null);
  // Both sections stay mounted, so work and unsaved edits survive a visit to the other one.
  const [section, setSection] = useState('reading'); // 'reading' | 'glossary'
  const [suggesting, setSuggesting] = useState(false); // the model writes glossary suggestions
  const hasUnsavedEdits = () => [reader, glossary].some((part) => part.current?.hasUnsavedEdits());
  const totalPages = docInfo?.total_pages || 0;

  // ─── Chat ────────────────────────────────────────────────
  const [selectedText, setSelectedText] = useState('');
  const [narrow, setNarrow] = useState(() => window.matchMedia('(width < 1000px)').matches);
  useEffect(() => {
    const media = window.matchMedia('(width < 1000px)');
    const onChange = () => setNarrow(media.matches);
    media.addEventListener('change', onChange);
    return () => media.removeEventListener('change', onChange);
  }, []);
  const [chatOpen, setChatOpen] = useStoredState('chatOpen', false);
  const [shortcuts, setShortcuts] = useState(false);
  const [working, setWorking] = useState(false); // the reader is translating or refining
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
      })
      .catch((err) => {
        if (!signal.aborted) setPageError('خطا در خواندن صفحه: ' + errorMessage(err));
      })
      .finally(() => {
        if (!signal.aborted) setPageLoading(false);
      });
    return () => controller.abort();
  }, [docId, currentPage, pageAttempt]);

  function retryPage() {
    setPageError('');
    setPageLoading(true);
    setPageAttempt(n => n + 1);
  }

  // ─── Model status for the header chip ────────────────────
  let modelStatus = 'ready';
  if (modelsState === 'loading') modelStatus = 'loading';
  else if (modelsState === 'offline') modelStatus = 'offline';
  else if (selectedModel && !models.includes(selectedModel)) modelStatus = 'missing';

  const warming = useWarmup({
    docId,
    model: modelStatus === 'ready' ? selectedModel : '',
    idle: !working && !suggesting,
    onError: (err) => setError('مدل در حافظه بارگذاری نشد: ' + errorMessage(err)),
  });
  if (warming) modelStatus = 'preparing';

  // ─── Document handlers ───────────────────────────────────

  useEffect(() => {
    if (!docId) return;
    const release = event => {
      if (!event.persisted) releaseDocument(docId);
    };
    window.addEventListener('pagehide', release);
    return () => window.removeEventListener('pagehide', release);
  }, [docId]);

  // The browser's own warning before a tab with unsaved edits, or with a subject that is
  // still on its way, closes or reloads.
  useEffect(() => {
    if (!docId) return;
    const warn = event => {
      if (!savingSubject && ![reader, glossary].some((part) => part.current?.hasUnsavedEdits())) return;
      event.preventDefault();
      event.returnValue = true;
    };
    window.addEventListener('beforeunload', warn);
    return () => window.removeEventListener('beforeunload', warn);
  }, [docId, savingSubject]);

  const pickFile = (book = null) => {
    recovery.current = book;
    fileInputRef.current?.click();
  };

  // Both ways out of a book (the library, or `file` replacing it) ask here first.
  // `edits` is the user's answer: 'save' or 'discard'. False means stay in the book.
  const settleEdits = async (edits, file) => {
    if (!edits && hasUnsavedEdits()) {
      setLeaving({ file });
      return false;
    }
    if (edits === 'save') {
      setUploading(true);
      setLeaving({ file });
      try {
        await reader.current?.saveEdits();
        await glossary.current?.saveEdits();
      } catch (err) {
        setLeaving({ file, error: 'ویرایش ذخیره نشد: ' + errorMessage(err) });
        setUploading(false);
        return false;
      }
    }
    setLeaving(null);
    return true;
  };

  // The position and the subject of the book: a failure is reported but never blocks leaving.
  const saveState = async () => {
    const position = reader.current?.flushPosition()
      .catch((err) => 'آخرین موقعیت مطالعه ثبت نشد: ' + errorMessage(err));
    const problems = await Promise.all([position, subject.flush()]);
    return problems.filter((problem) => typeof problem === 'string' && problem).join(' ');
  };

  const enterBook = async (file, book, edits) => {
    if (uploading) return;
    const problem = file && fileProblem(file);
    if (problem) {
      setError(problem);
      return;
    }
    if (!await settleEdits(edits, file)) return;
    let stateProblem = '';
    try {
      setUploading(true);
      setError('');
      stateProblem = await saveState();
      const info = file ? await uploadFile(file, book?.document_id) : await openBook(book.document_id);
      if (docId) releaseDocument(docId);
      setError(stateProblem);
      setMissing(null);
      setSection('reading');
      setDocId(info.document_id);
      setDocInfo({ ...info, deleteId: book?.document_id ?? info.document_id });
      setPageError('');
      setPageLoading(true);
      setPageData(null);
      setCurrentPage(info.last_page >= 1 && info.last_page <= info.total_pages ? info.last_page : 1);
      resetConversation();
      setSourceView('image');
      if (info.file_type === 'pdf') setReadingMode('side');
    } catch (err) {
      const missingFile = err.response?.status === 410;
      if (missingFile) setMissing(book);
      setError([stateProblem, !missingFile && errorMessage(err)].filter(Boolean).join(' '));
      if (err.response?.status === 404) setRefresh(n => n + 1);
    } finally {
      setUploading(false);
    }
  };

  const closeDocument = () => {
    setDocId(null);
    setDocInfo(null);
    setPageData(null);
    setPageLoading(false);
    setCurrentPage(1);
    setError('');
    setMissing(null);
    resetConversation();
  };

  // Every way back to the library comes through here.
  const returnToLibrary = async (edits) => {
    if (uploading) return;
    if (!await settleEdits(edits)) return;
    setUploading(true);
    const stateProblem = await saveState();
    // Not awaited: the server may first finish a translation another window shares.
    releaseDocument(docId);
    closeDocument();
    setError(stateProblem);
    setUploading(false);
  };

  const leave = (edits) => (leaving.file ? enterBook(leaving.file, null, edits) : returnToLibrary(edits));

  const askDelete = (book) => {
    setDeleteError('');
    setConfirmDelete(book);
  };

  const handleDeleteDocument = async () => {
    if (uploading) return;
    const book = confirmDelete;
    setUploading(true);
    setDeleteError('');
    try {
      await deleteDocument(book.deleteId ?? book.document_id);
      setConfirmDelete(false);
      closeDocument();
      setRefresh(n => n + 1);
    } catch (err) {
      const message = 'خطا در حذف سند: ' + errorMessage(err);
      if (err.response?.status === 404) {
        // The book is already gone, so there is nothing to try again.
        setConfirmDelete(false);
        setRefresh(n => n + 1);
        setError(message);
      } else setDeleteError(message);
    } finally {
      setUploading(false);
    }
  };

  const handlePageChange = (page) => {
    if (page !== currentPage && page >= 1 && page <= (docInfo?.total_pages || 1)) {
      setPageData(null);
      setPageLoading(true);
      setPageError('');
      closeLookup();
      setSelectedText('');
      setCurrentPage(page);
    }
  };

  const showSection = (name) => {
    closeLookup();
    setShortcuts(false);
    setSection(name);
  };

  // Each section must be on the screen before something in it can get the focus.
  const showPlace = ({ paragraph_id: id, page }) => {
    flushSync(() => showSection('reading'));
    reader.current.show(id, page);
  };

  const addToGlossary = ({ text, translated, paragraph }) => {
    flushSync(() => showSection('glossary'));
    glossary.current.compose(translated ? { target: text } : { source: text, paragraph });
  };

  // ─── Chat handlers ───────────────────────────────────────

  const closeLookup = () => {
    lookupRequest.current?.abort();
    setLookup(null);
  };

  const cancelChat = () => {
    chatRequest.current?.abort();
    chatRequest.current = null;
    setChatLoading(false);
  };

  const resetConversation = () => {
    closeLookup();
    cancelChat();
    setSelectedText('');
    setShortcuts(false);
  };

  const handleTextSelect = async (text, translated, paragraph) => {
    if (!text) return;
    lookupRequest.current?.abort();
    const controller = new AbortController();
    lookupRequest.current = controller;
    const selected = { text, translated, paragraph };
    setLookup(selected);
    try {
      const result = await chatWithAI(text, QUICK_LOOK_QUESTION, pageData?.text || '', selectedModel, controller.signal);
      if (!result.answer?.trim()) throw new Error('پاسخی دریافت نشد.');
      if (!controller.signal.aborted) setLookup({ ...selected, answer: result.answer });
    } catch (err) {
      if (!controller.signal.aborted) setLookup({ ...selected, error: errorMessage(err) });
    }
  };

  const handleChat = async (text, question) => {
    if (!text && !pageData?.text) throw new Error('متنی برای پرسش در این صفحه نیست.');
    const controller = new AbortController();
    chatRequest.current = controller;
    setChatLoading(true);
    try {
      const result = await chatWithAI(text || pageData.text, question, text ? pageData?.text : '', selectedModel, controller.signal);
      if (controller.signal.aborted) return null;
      if (!result.answer?.trim()) throw new Error('پاسخی دریافت نشد.');
      return result.answer;
    } catch (err) {
      if (controller.signal.aborted) return null;
      throw new Error(errorMessage(err), { cause: err });
    } finally {
      if (chatRequest.current === controller) {
        chatRequest.current = null;
        setChatLoading(false);
      }
    }
  };

  useEffect(() => {
    // The keys belong to reading: T must not start a translation from the glossary.
    if (!docId || section !== 'reading' || uploading || confirmDelete || leaving || shortcuts) return;
    const onKey = (event) => {
      if (document.querySelector('[role="alertdialog"]')) return;
      if (event.defaultPrevented || event.isComposing || event.altKey || event.metaKey) return;
      const { code, target } = event;
      if (code === 'Escape') {
        if (lookup) closeLookup();
        else if (chatOpen) setChatOpen(false);
        else reader.current?.stop();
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
        else if (code === 'KeyT') {
          reader.current?.translate();
        } else if (code === 'Slash' && event.shiftKey) setShortcuts(true);
        else return;
        event.preventDefault();
      }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  });

  const chatVisible = chatOpen && section === 'reading';

  return (
    <div
      className="h-dvh flex flex-col bg-page text-ink font-sans select-none"
      style={textSettingsStyle(textSettings)}
    >
      <div inert={uploading || Boolean(docId && narrow && chatVisible)}>
        <AppHeader
          docInfo={docInfo}
          currentPage={currentPage}
          section={section}
          onSection={showSection}
          subject={subject}
          onSubjectError={(message) => {
            setError(message);
            subject.settle();
          }}
          onLibrary={() => returnToLibrary()}
          onOpenNew={() => pickFile()}
          onDelete={() => askDelete(docInfo)}
          languages={languages}
          targetLang={targetLang}
          onLangChange={(lang) => {
            closeLookup();
            setTargetLang(lang);
          }}
          modelMenu={{
            models, defaultModel, selectedModel, status: modelStatus, onSelect: setSelectedModel,
            onError: (err) => setError('مدل‌های داخل حافظه مشخص نشد: ' + errorMessage(err)),
          }}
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
          if (e.target.files?.[0]) enterBook(e.target.files[0], recovery.current);
          recovery.current = null;
          e.target.value = '';
        }}
      />

      {docInfo ? (
        <div inert={uploading} className="flex-1 flex min-h-0">
          <SideNav current={section} onLibrary={() => returnToLibrary()} onSection={showSection} />

          <main hidden={section !== 'reading'} inert={narrow && chatVisible} className="@container flex-1 min-w-0 flex flex-col px-5 max-sm:px-2.5 pt-2.5 pb-3 overflow-auto">
            <ParagraphReader
              key={docId} ref={reader} docId={docId} page={currentPage} pdf={docInfo.file_type === 'pdf'}
              initialParagraph={currentPage === docInfo.last_page ? docInfo.last_paragraph_id : null}
              totalPages={totalPages} pageData={pageData} loading={pageLoading}
              pageError={pageError} retryPage={retryPage}
              view={sourceView} setView={setSourceView} mode={readingMode} swapped={panesSwapped}
              language={targetLang} model={selectedModel} onSelect={handleTextSelect}
              languageLabel={languages[targetLang]?.name?.split(' (')[0] || targetLang}
              onPage={handlePageChange} onWorking={setWorking} paused={chatLoading || Boolean(lookup && !lookup.answer && !lookup.error)}
              modes={<Segmented label="حالت خواندن" options={READING_MODES} value={readingMode} onChange={setReadingMode} />}
              tools={<>
                {readingMode === 'side' && (
                  <button
                    type="button"
                    onClick={() => setPanesSwapped((s) => !s)}
                    aria-label="جابه‌جایی برگه‌ها"
                    aria-pressed={panesSwapped}
                    title="جابه‌جایی جای متن اصلی و ترجمه"
                    className="size-9 rounded-lg grid place-items-center text-ink-2 hover:bg-sunken"
                  >
                    <FiColumns size={17} aria-hidden="true" />
                  </button>
                )}
                <button type="button" onClick={() => setShortcuts(true)} aria-label="میان‌بُرهای صفحه‌کلید"
                  title="میان‌بُرها (?)" className="size-9 grid place-items-center rounded-lg hover:bg-sunken text-ink-2">
                  <FiHelpCircle size={17} />
                </button>
                <TextSettings settings={textSettings} onChange={setTextSettings} />
              </>}
              pill={<PagePill
                key={currentPage}
                currentPage={currentPage}
                totalPages={totalPages}
                onPageChange={handlePageChange}
                disabled={pageLoading}
              />}
              chat={!chatOpen && (
                <button id="open-chat" type="button" onClick={() => { closeLookup(); setChatOpen(true); }}
                  className="flex items-center gap-2 h-11 px-3.5 rounded-xl border border-line-strong bg-surface text-[13.5px] font-semibold hover:bg-sunken"
                  aria-label="گفتگو با متن" title="گفتگو با متن (Ctrl+K)">
                  <FiMessageSquare size={17} className="text-accent" /><span>گفتگو</span>
                </button>
              )}
            />
          </main>

          <Glossary
            key={'glossary-' + docId} ref={glossary} docId={docId} visible={section === 'glossary'}
            language={targetLang} languageLabel={languages[targetLang]?.name?.split(' (')[0] || targetLang}
            model={selectedModel} onSuggesting={setSuggesting} onPlace={showPlace}
          />

          {lookup && (
            <QuickLook lookup={lookup} onClose={closeLookup}
              onRetry={() => handleTextSelect(lookup.text, lookup.translated, lookup.paragraph)}
              onGlossary={() => addToGlossary(lookup)}
              onContinue={() => {
                setSelectedText(lookup.text);
                closeLookup();
                setChatOpen(true);
              }} />
          )}
          {shortcuts && <ShortcutsDialog onClose={() => setShortcuts(false)} />}
          <ChatDrawer
            key={docId}
            open={chatVisible}
            onClose={() => setChatOpen(false)}
            selectedText={selectedText}
            onClearSelectedText={() => setSelectedText('')}
            onChat={handleChat}
            onCancelChat={cancelChat}
            loading={chatLoading}
          />
        </div>
      ) : (
        <Library language={targetLang} languageName={languages[targetLang]?.name?.split(' (')[0] || targetLang}
          refresh={refresh} busy={uploading} missing={missing}
          onPick={pickFile} onFile={file => enterBook(file)} onOpen={book => enterBook(null, book)}
          onDelete={askDelete} />
      )}

      <ConfirmDialog
        open={Boolean(leaving)}
        title="ویرایش‌های ذخیره‌نشده"
        body="در این کتاب ویرایش‌هایی دارید که هنوز ذخیره نشده‌اند. اگر بدون ذخیره ادامه دهید، از بین می‌روند."
        safe
        busy={uploading}
        error={leaving?.error}
        confirmLabel={leaving?.file ? 'ذخیره و باز کردن' : 'ذخیره و بازگشت'}
        onConfirm={() => leave('save')}
        other={{ label: leaving?.file ? 'باز کردن بدون ذخیره' : 'بازگشت بدون ذخیره', onClick: () => leave('discard') }}
        onCancel={() => setLeaving(null)}
      />

      <ConfirmDialog
        open={Boolean(confirmDelete)}
        title={`«${confirmDelete?.filename ?? ''}» حذف شود؟`}
        body="همهٔ کپی‌های ثبت‌شدهٔ این کتاب در برنامه، متن، ترجمه‌ها، ویرایش‌ها و واژه‌نامهٔ همهٔ زبان‌ها، پیش‌نویس‌ها و پیشرفت مطالعه حذف می‌شوند. فایل اصلی شما حفظ می‌شود. این کار برگشت‌پذیر نیست."
        busy={uploading}
        error={deleteError}
        confirmLabel={deleteError ? 'تلاش دوباره' : 'حذف کن'}
        onConfirm={handleDeleteDocument}
        onCancel={() => setConfirmDelete(false)}
      />
    </div>
  );
}
