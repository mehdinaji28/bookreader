import { useEffect, useRef } from 'react';
import { FiX } from 'react-icons/fi';

const shortcuts = [
  ['←', 'صفحهٔ بعد'], ['→', 'صفحهٔ قبل'], ['T', 'ترجمهٔ این صفحه'],
  ['Esc', 'توقف یا بستن'], ['Ctrl + K', 'گفتگو با متن'], ['?', 'میان‌بُرها'],
];

export default function ShortcutsDialog({ onClose }) {
  const ref = useRef(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return (
    <dialog ref={ref} aria-label="میان‌بُرها" onCancel={onClose}
      className="m-auto w-96 max-w-[92vw] bg-surface text-ink border border-line-strong rounded-2xl p-5 shadow-pop backdrop:bg-black/35">
      <div className="flex items-center justify-between mb-3">
        <h2 className="font-semibold">میان‌بُرهای صفحه‌کلید</h2>
        <button type="button" aria-label="بستن" className="p-2 rounded-lg hover:bg-sunken" onClick={onClose}><FiX /></button>
      </div>
      {shortcuts.map(([code, label]) => (
        <div key={code} className="flex justify-between items-center py-2 text-sm border-t border-line-soft">
          {label}<kbd dir="ltr" className="rounded-md border border-line-strong bg-bar px-2 py-1">{code}</kbd>
        </div>
      ))}
    </dialog>
  );
}
