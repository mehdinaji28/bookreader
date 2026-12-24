import ReactMarkdown from 'react-markdown';
import ReadingDialog from './ReadingDialog';

export default function QuickLook({ lookup, onClose, onContinue, onRetry }) {
  const { text, answer, error } = lookup;
  return (
    <ReadingDialog title="نگاه سریع · در این متن" onClose={onClose}>
      <div className="reading-excerpt" aria-live="polite">
        <p dir="auto" className="mb-3">{text}</p>
        {error ? (
          <div role="alert" className="text-danger">
            {error}
            <button type="button" className="block underline" onClick={onRetry}>دوباره امتحان کن</button>
          </div>
        ) : answer ? <ReactMarkdown disallowedElements={['img']}>{answer}</ReactMarkdown> : (
          <div aria-label="در حال آماده شدن پاسخ" className="space-y-2 animate-pulse-soft">
            <div className="h-3 rounded bg-sunken" /><div className="h-3 rounded bg-sunken w-2/3" />
          </div>
        )}
      </div>
      <div className="flex gap-2">
        <button type="button" onClick={onClose}>بستن</button>
        <button type="button" onClick={onContinue}>ادامه در گفتگو</button>
      </div>
    </ReadingDialog>
  );
}
