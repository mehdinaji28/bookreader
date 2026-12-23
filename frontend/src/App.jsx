import { useState, useEffect, useCallback, useRef } from 'react';
import Toolbar from './components/Toolbar';
import DocumentViewer from './components/DocumentViewer';
import TranslationPanel from './components/TranslationPanel';
import ChatBox from './components/ChatBox';
import {
  uploadFile,
  getPageContent,
  streamTranslateText,
  refineTranslation,
  chatWithAI,
  getModels,
  getLanguages
} from './services/api';

export default function App() {
  // ─── تم و تنظیمات پایه ───────────────────────────────────
  const [dark, setDark] = useState(() => localStorage.getItem('dark') === 'true');
  const [models, setModels] = useState([]);
  const [selectedModel, setSelectedModel] = useState('gemma4:latest');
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
      .then((m) => {
        if (m && m.length > 0) {
          setModels(m);
          setSelectedModel(m[0]);
        }
      })
      .catch(() => setModels(['gemma4:latest']));

    getLanguages()
      .then((langs) => {
        if (langs && Object.keys(langs).length > 0) {
          setLanguages(langs);
        }
      })
      .catch((err) => console.error('Error fetching languages:', err));
  }, []);

  // بارگذاری صفحه جاری
  const loadPage = useCallback(async (dId, page) => {
    if (!dId) return;
    setPageLoading(true);
    setActionType(null);
    try {
      const data = await getPageContent(dId, page);
      setPageData(data);
      if (data?.text) {
        pageTextsRef.current[page] = data.text;
      }
    } catch (err) {
      console.error('Error loading page:', err);
      setPageData(null);
    } finally {
      setPageLoading(false);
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
      setDocId(info.document_id);
      setDocInfo(info);
      setCurrentPage(1);
      setTranslationsCache({}); // پاک‌سازی کش فقط برای سند جدید
      pageTextsRef.current = {};
      setSelectedText('');
    } catch (err) {
      alert('خطا در بارگذاری فایل: ' + (err.response?.data?.detail || err.message));
    } finally {
      setPageLoading(false);
    }
  };

  const handlePageChange = (page) => {
    if (page >= 1 && page <= (docInfo?.total_pages || 1)) {
      setCurrentPage(page);
    }
  };

  // دریافت کانتکست انتهای صفحه قبل و ابتدای صفحه بعد
  const getBoundaryContext = async () => {
    let prevContext = '';
    let nextContext = '';

    // متن انتهای صفحه قبل (فقط متن، بدون رندر تصویر)
    if (currentPage > 1) {
      let prevText = pageTextsRef.current[currentPage - 1];
      if (!prevText && docId) {
        try {
          const prevData = await getPageContent(docId, currentPage - 1, true);
          prevText = prevData?.text || '';
          pageTextsRef.current[currentPage - 1] = prevText;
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
          pageTextsRef.current[currentPage + 1] = nextText;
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
    abortControllerRef.current = new AbortController();

    setTranslateLoading(true);
    setActionType('translate');

    // پاک کردن موقت ترجمه صفحه جاری برای شروع استریم نو
    const cacheKey = `${currentPage}_${targetLang}`;
    setTranslationsCache((prev) => ({
      ...prev,
      [cacheKey]: '',
    }));

    try {
      const { prevContext, nextContext } = await getBoundaryContext();

      await streamTranslateText({
        text: pageData.text,
        targetLang,
        model: selectedModel,
        prevContext,
        nextContext,
        signal: abortControllerRef.current.signal,
        onChunk: (accumulated) => {
          setTranslationsCache((prev) => ({
            ...prev,
            [cacheKey]: accumulated,
          }));
        },
      });
    } catch (err) {
      if (err.name !== 'AbortError') {
        alert('خطا در ترجمه: ' + (err.message || err));
      }
    } finally {
      setTranslateLoading(false);
      setActionType(null);
      abortControllerRef.current = null;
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
    setTranslateLoading(true);
    setActionType('refine');
    try {
      const result = await refineTranslation(
        pageData.text,
        activeTranslation,
        targetLang,
        selectedModel
      );
      setTranslationsCache((prev) => ({
        ...prev,
        [`${currentPage}_${targetLang}`]: result.translated_text,
      }));
    } catch (err) {
      alert('خطا در ویرایش ترجمه: ' + (err.response?.data?.detail || err.message));
    } finally {
      setTranslateLoading(false);
      setActionType(null);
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
            <span>مدل: <strong className="text-gray-700 dark:text-gray-200">{selectedModel}</strong></span>
            <span>|</span>
            <span>زبان مقصد: <strong className="text-blue-600 dark:text-blue-400">{languages[targetLang]?.name || targetLang}</strong></span>
          </div>
        </footer>
      )}
    </div>
  );
}
