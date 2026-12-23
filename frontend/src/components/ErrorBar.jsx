import { FiAlertTriangle, FiX } from 'react-icons/fi';

// A red bar under the toolbar. Errors appear here, never inside the translation.
export default function ErrorBar({ message, onClose }) {
  if (!message) return null;
  return (
    <div
      role="alert"
      className="flex items-start gap-2 px-5 py-2 text-xs text-red-800 bg-red-50 border-b border-red-200 dark:text-red-200 dark:bg-red-900/40 dark:border-red-800"
    >
      <FiAlertTriangle size={14} className="mt-0.5 flex-shrink-0" />
      <span className="flex-1 whitespace-pre-wrap">{message}</span>
      <button
        onClick={onClose}
        className="p-0.5 rounded hover:bg-red-100 dark:hover:bg-red-800/60"
        title="بستن"
      >
        <FiX size={14} />
      </button>
    </div>
  );
}
