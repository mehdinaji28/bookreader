import { ACCEPTED, MAX_MB } from '../lib/fileProblem';
import { fa } from '../lib/ui';

export default function Welcome() {
  return (
    <div className="library-notice">
      <strong>هنوز کتابی ندارید</strong>
      <p className="mt-2 text-ink-2">
        برای شروع، یک فایل <bdi>{ACCEPTED.map(ext => ext.slice(1).toUpperCase()).join(' / ')}</bdi> اضافه کنید یا اینجا رها کنید.
      </p>
      <p className="mt-2 text-sm text-ink-2">حداکثر {fa(MAX_MB)} مگابایت ‌ · ‌ کتاب‌ها روی همین دستگاه ذخیره می‌شوند.</p>
    </div>
  );
}
