import { useState, useRef, useEffect } from 'react';
import ReactMarkdown from 'react-markdown';
import { FiSend, FiLoader, FiTrash2, FiMessageSquare, FiX } from 'react-icons/fi';

export default function ChatBox({ selectedText, onClearSelectedText, onChat, loading }) {
  const [question, setQuestion] = useState('');
  const [messages, setMessages] = useState([]);
  const messagesEndRef = useRef(null);

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [messages, loading]);

  const handleSend = async () => {
    if (!question.trim() || loading) return;

    const userMsg = { role: 'user', content: question };
    setMessages((prev) => [...prev, userMsg]);
    const currentQ = question;
    setQuestion('');

    try {
      const answer = await onChat(selectedText || '', currentQ);
      setMessages((prev) => [...prev, { role: 'ai', content: answer }]);
    } catch (err) {
      setMessages((prev) => [
        ...prev,
        { role: 'ai', content: '❌ خطا در دریافت پاسخ: ' + (err?.message || 'نامشخص'), error: true },
      ]);
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  return (
    <div className="flex flex-col h-full bg-white dark:bg-gray-800 rounded-xl shadow-sm border border-gray-200 dark:border-gray-700 overflow-hidden">
      {/* هدر */}
      <div className="flex items-center justify-between px-3.5 py-2.5 border-b border-gray-200 dark:border-gray-700 bg-gray-50/50 dark:bg-gray-800/80">
        <div className="flex items-center gap-1.5">
          <FiMessageSquare className="text-blue-500" size={15} />
          <h2 className="text-xs font-bold text-gray-700 dark:text-gray-200">
            گفتگو با هوش مصنوعی
          </h2>
        </div>
        {messages.length > 0 && (
          <button
            onClick={() => setMessages([])}
            className="p-1 rounded hover:bg-gray-200 dark:hover:bg-gray-700 text-gray-400 hover:text-red-500 transition-colors"
            title="پاک کردن تاریخچه چت"
          >
            <FiTrash2 size={13} />
          </button>
        )}
      </div>

      {/* بخش نمایش متن انتخابی کاربر + دکمه حذف */}
      {selectedText ? (
        <div className="mx-3 mt-3 p-2.5 bg-blue-50/80 dark:bg-blue-900/30 rounded-lg border border-blue-200 dark:border-blue-800/60 shadow-xs relative">
          <div className="flex items-center justify-between mb-1">
            <span className="text-[11px] font-semibold text-blue-700 dark:text-blue-300">
              📌 متن انتخاب‌شده:
            </span>
            <div className="flex items-center gap-2">
              <span className="text-[10px] text-blue-500 dark:text-blue-400">
                {selectedText.length} کاراکتر
              </span>
              <button
                onClick={onClearSelectedText}
                className="p-0.5 rounded-full hover:bg-blue-200 dark:hover:bg-blue-800 text-blue-700 dark:text-blue-300 transition-colors"
                title="حذف متن انتخابی"
              >
                <FiX size={13} />
              </button>
            </div>
          </div>
          <p className="text-xs text-gray-700 dark:text-gray-300 line-clamp-3 leading-relaxed" dir="auto">
            "{selectedText}"
          </p>
        </div>
      ) : (
        <div className="mx-3 mt-3 p-2 bg-gray-50 dark:bg-gray-700/40 rounded-lg border border-dashed border-gray-300 dark:border-gray-600 text-center">
          <p className="text-[11px] text-gray-500 dark:text-gray-400">
            می‌توانید متنی را انتخاب کنید یا مستقیماً درباره صفحه سوال بپرسید.
          </p>
        </div>
      )}

      {/* پیام‌ها */}
      <div className="flex-1 overflow-auto p-3 space-y-3">
        {messages.length === 0 && (
          <div className="flex flex-col items-center justify-center h-full text-gray-400 dark:text-gray-500 text-center gap-2">
            <span className="text-3xl">💬</span>
            <p className="text-xs font-medium text-gray-600 dark:text-gray-400">
              دستیار تحلیل متن و اصطلاحات
            </p>
            <p className="text-[11px] max-w-[200px] text-gray-400">
              درباره مفهوم متن یا اصطلاحات این صفحه سوال بپرسید.
            </p>
          </div>
        )}

        {messages.map((msg, i) => (
          <div
            key={i}
            className={`flex ${msg.role === 'user' ? 'justify-end' : 'justify-start'}`}
          >
            <div
              className={`max-w-[90%] px-3 py-2 rounded-2xl text-xs leading-relaxed ${
                msg.role === 'user'
                  ? 'bg-blue-600 text-white rounded-br-xs'
                  : 'bg-gray-100 dark:bg-gray-700/80 text-gray-800 dark:text-gray-200 rounded-bl-xs shadow-xs'
              }`}
              dir="auto"
            >
              {msg.role === 'user' ? (
                <span>{msg.content}</span>
              ) : (
                <div className="prose prose-xs dark:prose-invert max-w-none">
                  <ReactMarkdown>{msg.content}</ReactMarkdown>
                </div>
              )}
            </div>
          </div>
        ))}

        {loading && (
          <div className="flex justify-start">
            <div className="flex items-center gap-2 px-3 py-2 rounded-2xl bg-gray-100 dark:bg-gray-700/80 text-gray-500 text-xs">
              <FiLoader size={13} className="animate-spin text-blue-500" />
              <span>در حال اندیشیدن...</span>
            </div>
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      {/* ورودی سوال */}
      <div className="p-2.5 border-t border-gray-200 dark:border-gray-700 bg-gray-50/50 dark:bg-gray-800/80">
        <div className="flex items-end gap-1.5">
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={
              selectedText
                ? 'سوال درباره متن انتخاب‌شده...'
                : 'سوال درباره محتوای این صفحه...'
            }
            disabled={loading}
            rows={1}
            dir="auto"
            className="flex-1 resize-none px-3 py-2 text-xs rounded-lg border border-gray-300 dark:border-gray-600 bg-white dark:bg-gray-700 text-gray-800 dark:text-gray-200 placeholder-gray-400 focus:outline-none focus:ring-2 focus:ring-blue-500 disabled:opacity-50 max-h-24"
          />
          <button
            onClick={handleSend}
            disabled={!question.trim() || loading}
            className="p-2 rounded-lg bg-blue-600 hover:bg-blue-700 disabled:bg-gray-400 text-white transition-colors shadow-xs"
            title="ارسال سوال"
          >
            <FiSend size={14} />
          </button>
        </div>
      </div>
    </div>
  );
}
