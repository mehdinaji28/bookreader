import { useState, useEffect, useCallback, useRef } from 'react';
import { FiTrash2 } from 'react-icons/fi';
import Toolbar from './components/Toolbar';
import DocumentViewer from './components/DocumentViewer';
import TranslationPanel from './components/TranslationPanel';
import ChatBox from './components/ChatBox';
import ErrorBar from './components/ErrorBar';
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
} from './services/api';

export default function App() {
  // ─── تم و تنظیمات پایه ───────────────────────────────────
  const [dark, setDark] = useState(() => localStorage.getItem('dark') === 'true');
  const [error, setError] = useState('');
  const [models, setModels] = useState([]);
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

  // ─── وضعیت سند و صفحات ──────────────────────────────────
  const [docId, setDocId] = useState(null);
  // The open document's id, readable inside async code. A reply that arrives
  // for another id (the document was deleted or replaced meanwhile) is ignored.
  const docIdRef = useRef(null);
  const [docInfo, setDocInfo] = useState(null);
  const [currentPage, setCurrentPage] = useState(1);
  const [pageData, setPageData] = useState(null);
  const [pageLoading, setPageLoading] = useState(false);

  // حافظه متن صفحات اصلی برای استخراج کانتکست مرز صفحات
  const pageTextsRef = useRef({});

  // ─── حافظه کش ترجمه صفحات (ماندگاری بین صفحات) ────────────
  const [translationsCache, setTranslationsCache] = useState({});
  const [translateLoading, setTranslateLoading] = useState(false);
  const [actionType, setActionType] = useState(null); // 'translate' | 'refine' | null
  const abortControllerRef = useRef(null);

  // ترجمه فعال برای صفحه و زبان جاری
  const activeTranslation = translationsCache[`${currentPage}_${targetLang}`] || '';

  // ─── وضعیت گفتگو (Chat) ──────────────────────────────────
  const [selectedText, setSelectedText] = useState('');
  const [chatLoading, setChatLoading] = useState(false);

  // ─── Effects ─────────────────────────────────────────────

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark);
    localStorage.setItem('dark', dark);
  }, [dark]);

  // دریافت مدل‌ها و زبان‌های فعال از سرور
  useEffect(() => {
    getModels()
      .then(({ models: installed, default: defaultModel }) => {
        setModels(installed);
        // keep the remembered model if it is still installed; otherwise the
        // default from backend/.env (if that is missing too, the backend says
        // which model to pull when the user translates)
        setSelectedModel((saved) => (saved && installed.includes(saved) ? saved : defaultModel));
        if (installed.length === 0) {
          setError('هیچ مدلی در Ollama نصب نیست. یک مدل نصب کنید: ollama pull ' + defaultModel);
        }
      })
      .catch((err) => setError('فهرست مدل‌ها گرفته نشد: ' + errorMessage(err)));

    getLanguages()
      .then((langs) => {
        if (langs && Object.keys(langs).length > 0) {
          setLanguages(langs);
        }
      })
      .catch((err) => console.error('Error fetching languages:', err));
  }, []);

  useEffect(() => {
    if (selectedModel) localStorage.setItem('model', selectedModel);
  }, [selectedModel]);

  // بارگذاری صفحه جاری
  const loadPage = useCallback(async (dId, page) => {
    if (!dId) return;
    setPageLoading(true);
    setActionType(null);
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

  // ─── Handlers ────────────────────────────────────────────

  const handleFileSelect = async (file) => {
    try {
      setPageLoading(true);
      const info = await uploadFile(file);
      docIdRef.current = info.document_id;
      setDocId(info.document_id);
      setDocInfo(info);
      setCurrentPage(1);
      setTranslationsCache({}); // پاک‌سازی کش فقط برای سند جدید
      pageTextsRef.current = {};
      setSelectedText('');
    } catch (err) {
      setError('خطا در بارگذاری فایل: ' + errorMessage(err));
    } finally {
      setPageLoading(false);
    }
  };

  // حذف سند فعلی از سرور (فایل و رکورد)، فقط با تأیید کاربر
  const handleDeleteDocument = async () => {
    if (!docId) return;
    const ok = window.confirm(
      `«${docInfo?.filename}» از سرور پاک شود؟\nفایل آپلودشده و ترجمه‌های این جلسه از بین می‌روند.`
    );
    if (!ok) return;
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
    docIdRef.current = null;
    setDocId(null);
    setDocInfo(null);
    setPageData(null);
    setPageLoading(false); // a page that was still loading will be ignored
    setCurrentPage(1);
    setTranslationsCache({});
    pageTextsRef.current = {};
    setSelectedText('');
  };

  const handlePageChange = (page) => {
    if (page >= 1 && page <= (docInfo?.total_pages || 1)) {
      setCurrentPage(page);
    }
  };

  // دریافت کانتکست انتهای صفحه قبل و ابتدای صفحه بعد
  const getBoundaryContext = async () => {
    const dId = docId;
    let prevContext = '';
    let nextContext = '';

    // متن انتهای صفحه قبل (فقط متن، بدون رندر تصویر)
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

    // متن ابتدای صفحه بعد (فقط متن، بدون رندر تصویر)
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

  // استریم زنده ترجمه (کلمه‌به‌کلمه و با درک جملات شکسته بین صفحات)
  const handleTranslate = async () => {
    if (!pageData?.text) return;

    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    // this run's own controller: the ref may be cleared (Stop) or replaced
    // (a refine started after Stop) while this run is still awaiting
    const controller = new AbortController();
    abortControllerRef.current = controller;

    setTranslateLoading(true);
    setActionType('translate');
    setError('');

    // پاک کردن موقت ترجمه صفحه جاری برای شروع استریم نو
    const cacheKey = `${currentPage}_${targetLang}`;
    setTranslationsCache((prev) => ({
      ...prev,
      [cacheKey]: '',
    }));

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
        onChunk: (accumulated) => {
          setTranslationsCache((prev) => ({
            ...prev,
            [cacheKey]: accumulated,
          }));
        },
      });
    } catch (err) {
      if (!isAbort(err)) {
        // a half-finished translation that ended in an error is not kept
        setTranslationsCache((prev) => {
          const next = { ...prev };
          delete next[cacheKey];
          return next;
        });
        setError('خطا در ترجمه: ' + errorMessage(err));
      }
    } finally {
      if (abortControllerRef.current === controller) {
        setTranslateLoading(false);
        setActionType(null);
        abortControllerRef.current = null;
      }
    }
  };

  const handleStopTranslation = () => {
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
      abortControllerRef.current = null;
      setTranslateLoading(false);
      setActionType(null);
    }
  };

  // ویرایش و بازنویسی پیشرفته ترجمه (Refine)
  const handleRefine = async () => {
    if (!pageData?.text || !activeTranslation) return;
    if (abortControllerRef.current) {
      abortControllerRef.current.abort();
    }
    // the same stop button cancels a refine too
    const controller = new AbortController();
    abortControllerRef.current = controller;
    setTranslateLoading(true);
    setActionType('refine');
    setError('');
    try {
      const result = await refineTranslation(
        pageData.text,
        activeTranslation,
        targetLang,
        selectedModel,
        controller.signal
      );
      setTranslationsCache((prev) => ({
        ...prev,
        [`${currentPage}_${targetLang}`]: result.translated_text,
      }));
    } catch (err) {
      if (!isAbort(err)) {
        setError('خطا در ویرایش ترجمه: ' + errorMessage(err));
      }
    } finally {
      if (abortControllerRef.current === controller) {
        setTranslateLoading(false);
        setActionType(null);
        abortControllerRef.current = null;
      }
    }
  };

  const handleTextSelect = (text) => {
    setSelectedText(text);
  };

  const handleClearSelectedText = () => {
    setSelectedText('');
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

  return (
    <div className="h-screen flex flex-col bg-gray-100 dark:bg-gray-900 transition-colors font-sans select-none">
      {/* نوار ابزار بالا */}
      <Toolbar
        onFileSelect={handleFileSelect}
        models={models}
        selectedModel={selectedModel}
        onModelChange={setSelectedModel}
        languages={languages}
        selectedLang={targetLang}
        onLangChange={setTargetLang}
        dark={dark}
        onToggleDark={() => setDark(!dark)}
      />

      <ErrorBar message={error} onClose={() => setError('')} />

      {/* محیط اصلی ۳ ستونه */}
      <main className="flex-1 flex gap-3 p-3 overflow-hidden select-text">
        {/* ستون ۱: نمایش سند اصلی با کنترل متمرکز شماره صفحه در بالا */}
        <section className="flex-1 min-w-0 h-full">
          <DocumentViewer
            pageData={pageData}
            currentPage={currentPage}
            totalPages={docInfo?.total_pages || 0}
            onPageChange={handlePageChange}
            onTextSelect={handleTextSelect}
            loading={pageLoading}
          />
        </section>

        {/* ستون ۲: پنل ترجمه استریم زنده با حافظه کش صفحات */}
        <section className="flex-1 min-w-0 h-full">
          <TranslationPanel
            translatedText={activeTranslation}
            loading={translateLoading}
            actionType={actionType}
            onTranslate={handleTranslate}
            onRefine={handleRefine}
            onStop={handleStopTranslation}
            onTextSelect={handleTextSelect}
            targetLang={targetLang}
          />
        </section>

        {/* ستون ۳: چت‌باکس با هوش مصنوعی */}
        <section className="w-84 flex-shrink-0 h-full">
          <ChatBox
            selectedText={selectedText}
            onClearSelectedText={handleClearSelectedText}
            onChat={handleChat}
            loading={chatLoading}
          />
        </section>
      </main>

      {/* پاورقی وضعیت سند */}
      {docInfo && (
        <footer className="px-5 py-1.5 text-xs text-gray-500 dark:text-gray-400 border-t border-gray-200 dark:border-gray-700 bg-white dark:bg-gray-800 flex items-center justify-between">
          <div className="flex items-center gap-3">
            <span>📄 {docInfo.filename}</span>
            <span>• نوع: {docInfo.file_type.toUpperCase()}</span>
            <span>• تعداد کل صفحات: {docInfo.total_pages}</span>
          </div>
          <div className="flex items-center gap-2">
            <button
              onClick={handleDeleteDocument}
              className="flex items-center gap-1 px-2 py-0.5 rounded text-red-600 hover:bg-red-50 dark:text-red-400 dark:hover:bg-red-900/30"
              title="فایل این سند از سرور پاک می‌شود"
            >
              <FiTrash2 size={12} />
              حذف این سند
            </button>
            <span>|</span>
            <span>مدل: <strong className="text-gray-700 dark:text-gray-200">{selectedModel}</strong></span>
            <span>|</span>
            <span>زبان مقصد: <strong className="text-blue-600 dark:text-blue-400">{languages[targetLang]?.name || targetLang}</strong></span>
          </div>
        </footer>
      )}
    </div>
  );
}
