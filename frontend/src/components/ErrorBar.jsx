import { FiAlertTriangle, FiX } from 'react-icons/fi';

// Document-level errors (upload, delete, model list) appear here, under the header.
// Translation, refine and chat errors appear inside their own pane instead.
export default function ErrorBar({ message, onClose }) {
  if (!message) return null;
  return (
    <div
      role="alert"
      className="flex items-start gap-2.5 px-5 py-2.5 text-[13px] leading-[1.8] text-danger-ink bg-danger-soft border-b border-danger-line"
    >
      <FiAlertTriangle size={16} className="mt-1 shrink-0 text-danger" aria-hidden="true" />
      <span className="flex-1 whitespace-pre-wrap">{message}</span>
      <button
        type="button"
        onClick={onClose}
        aria-label="بستن پیام خطا"
        className="w-8 h-8 -my-1 rounded-lg flex items-center justify-center text-danger hover:bg-surface"
      >
        <FiX size={15} aria-hidden="true" />
      </button>
    </div>
  );
}
