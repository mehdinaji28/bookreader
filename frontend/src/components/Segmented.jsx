// A row of buttons where exactly one is on, such as the reading mode.
export default function Segmented({ label, options, value, onChange }) {
  return (
    <div role="group" aria-label={label} className="flex p-[3px] rounded-[10px] bg-segment">
      {options.map(([key, text]) => (
        <button
          key={key}
          type="button"
          aria-pressed={value === key}
          onClick={() => onChange(key)}
          className={`h-8 px-3.5 rounded-lg text-[13px] ${
            value === key ? 'bg-surface text-ink shadow-sm' : 'text-ink-2'
          }`}
        >
          {text}
        </button>
      ))}
    </div>
  );
}
