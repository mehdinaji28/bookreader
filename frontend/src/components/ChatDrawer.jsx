import { useState, useRef, useEffect } from 'react';
import ReactMarkdown from 'react-markdown';
import { FiSend, FiTrash2, FiX } from 'react-icons/fi';
import { fa } from '../lib/ui';

export default function ChatDrawer({ open, onClose, selectedText, onClearSelectedText, onChat, onCancelChat, loading }) {
  const [question, setQuestion] = useState('');
  const [messages, setMessages] = useState([]);
  const inputRef = useRef(null);
  useEffect(() => {
    if (!open) return;
    inputRef.current?.focus();
    return () => document.getElementById('open-chat')?.focus();
  }, [open]);
  const messagesEndRef = useRef(null);

  useEffect(() => {
    if (open) messagesEndRef.current?.scrollIntoView({ block: 'nearest' });
  }, [messages, loading, open]);

  const handleSend = async () => {
    if (!question.trim() || loading) return;

    const userMsg = { role: 'user', content: question };
    setMessages((prev) => [...prev, userMsg]);
    const currentQ = question;
    setQuestion('');

    try {
      const answer = await onChat(selectedText || '', currentQ);
      if (answer === null) return; // Cleared while waiting for a reply.
      setMessages((prev) => [...prev, { role: 'ai', content: answer }]);
    } catch (err) {
      // the error stays inside the chat, never in a translation
      setMessages((prev) => [
        ...prev,
        { role: 'ai', content: 'پاسخی نیامد: ' + (err?.message || 'خطای نامشخص'), error: true },
      ]);
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSend();
    }
  };

  if (!open) return null;

  return (
    <aside aria-label="گفتگو با متن" className="w-[360px] shrink-0 flex flex-col bg-bar border-r border-line max-[1000px]:fixed max-[1000px]:inset-0 max-[1000px]:z-40 max-[1000px]:w-full">
      <div className="flex items-center justify-between py-2.5 pr-4 pl-2.5 border-b border-line min-h-[52px]">
        <h2 className="m-0 text-sm font-semibold">گفتگو با متن</h2>
        <button type="button" aria-label="بستن گفتگو" onClick={onClose}
          className="ms-auto flex size-9 items-center justify-center rounded-lg hover:bg-sunken">
          <FiX aria-hidden="true" />
        </button>
        {messages.length > 0 && (
          <button
            type="button"
            onClick={() => {
              onCancelChat();
              setMessages([]);
            }}
            aria-label="پاک کردن گفتگو"
            title="پاک کردن گفتگو"
            className="w-9 h-9 rounded-lg flex items-center justify-center text-ink-2 hover:bg-sunken"
          >
            <FiTrash2 size={14} aria-hidden="true" />
          </button>
        )}
      </div>

      <div className="flex-1 overflow-auto p-4 flex flex-col gap-3">
        {selectedText ? (
          <div className="p-3 rounded-xl bg-honey-soft border border-honey-line">
            <div className="flex items-center justify-between mb-1">
              <span className="text-xs text-honey-ink">دربارهٔ این بخش · {fa(selectedText.length)} نویسه</span>
              <button
                type="button"
                onClick={onClearSelectedText}
                aria-label="حذف متن انتخاب‌شده"
                className="w-7 h-7 -my-1 rounded-md flex items-center justify-center text-honey-ink hover:bg-surface"
              >
                <FiX size={13} aria-hidden="true" />
              </button>
            </div>
            <p dir="auto" className="m-0 text-sm text-ink-body line-clamp-3 leading-relaxed">
              «{selectedText}»
            </p>
          </div>
        ) : (
          messages.length === 0 && (
            <p className="m-auto text-center text-[13px] leading-[1.9] text-muted max-w-[220px]">
              متنی را انتخاب کنید یا مستقیم دربارهٔ این صفحه بپرسید.
            </p>
          )
        )}

        {messages.map((msg, i) => (
          <div
            key={i}
            dir="auto"
            className={
              msg.role === 'user'
                ? 'self-start max-w-[88%] px-3.5 py-2.5 rounded-[14px] rounded-bl-[4px] bg-ink text-page text-[13.5px] leading-[1.8]'
                : msg.error
                  ? 'self-end max-w-[92%] wrap-anywhere px-3.5 py-3 rounded-[14px] rounded-br-[4px] bg-danger-soft border border-danger-line text-danger-ink text-[13.5px] leading-[1.9]'
                  : 'self-end max-w-[92%] wrap-anywhere px-3.5 py-3 rounded-[14px] rounded-br-[4px] bg-surface border border-line text-ink-body text-[13.5px] leading-[1.9]'
            }
            role={msg.error ? 'alert' : undefined}
          >
            {msg.role === 'user' || msg.error ? msg.content : <ReactMarkdown disallowedElements={['img']}>{msg.content}</ReactMarkdown>}
          </div>
        ))}

        {loading && (
          <div className="self-end flex flex-col gap-1.5 w-3/4" aria-label="در حال آماده شدن پاسخ">
            <span className="block h-2.5 w-[92%] rounded-md bg-sunken animate-pulse-soft" />
            <span className="block h-2.5 w-[64%] rounded-md bg-sunken animate-pulse-soft" />
          </div>
        )}
        <div ref={messagesEndRef} />
      </div>

      <div className="px-4 pt-3 pb-4">
        <div className="flex items-end gap-2 p-1.5 rounded-[14px] bg-surface border border-field">
          <label htmlFor="chat-question" className="sr-only">پرسش</label>
          <textarea
            ref={inputRef}
            id="chat-question"
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder={selectedText ? 'دربارهٔ این بخش بپرسید…' : 'دربارهٔ این صفحه بپرسید…'}
            disabled={loading}
            rows={2}
            dir="auto"
            className="flex-1 resize-none bg-transparent border-0 px-2 py-1.5 text-[13.5px] leading-[1.8] text-ink placeholder:text-muted min-w-0 disabled:opacity-50"
          />
          <button
            type="button"
            onClick={handleSend}
            disabled={!question.trim() || loading}
            aria-label="فرستادن"
            className="w-10 h-10 rounded-[10px] bg-accent text-on-accent flex items-center justify-center disabled:opacity-40"
          >
            <FiSend size={16} className="-scale-x-100" aria-hidden="true" />
          </button>
        </div>
      </div>
    </aside>
  );
}
