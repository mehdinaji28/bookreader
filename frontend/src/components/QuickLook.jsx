import ReactMarkdown from 'react-markdown';
import { FiX } from 'react-icons/fi';
import ReadingDialog from './ReadingDialog';

// One line with at most this many characters can be a term. More is a sentence.
const TERM_LENGTH = 80;

export default function QuickLook({ lookup, onClose, onContinue, onRetry, onGlossary }) {
  const { text, answer, error } = lookup;
  const long = text.length > TERM_LENGTH || text.includes('\n');
  return (
    <ReadingDialog className="quick-look" title="نگاه سریع · در این متن" onClose={onClose}>
      <button type="button" className="icon" aria-label="بستن" onClick={onClose}><FiX size={16} aria-hidden="true" /></button>
      <div className="reading-excerpt" aria-live="polite">
        <p dir="auto" className="quoted">{text}</p>
        {error ? (
          <div role="alert" className="text-danger">
            {error}
            <button type="button" className="block underline" onClick={onRetry}>دوباره امتحان کن</button>
          </div>
        ) : answer ? <div className="answered"><ReactMarkdown disallowedElements={['img']}>{answer}</ReactMarkdown></div> : (
          <div aria-label="در حال آماده شدن پاسخ" className="space-y-2 animate-pulse-soft">
            <div className="h-3 rounded bg-sunken" /><div className="h-3 rounded bg-sunken w-2/3" />
          </div>
        )}
      </div>
      {long && <p id="too-long" className="too-long">برای واژه‌نامه یک نام یا عبارت کوتاه انتخاب کنید، نه یک جملهٔ کامل.</p>}
      <div className="actions">
        <button type="button" className="primary" onClick={onContinue}>ادامه در گفتگو</button>
        <button type="button" className="outlined" disabled={long} aria-describedby={long ? 'too-long' : undefined}
          onClick={onGlossary}>به واژه‌نامه</button>
        <button type="button" className="plain" onClick={onClose}>بستن</button>
      </div>
    </ReadingDialog>
  );
}
