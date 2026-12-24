export const ACCEPTED = ['.pdf', '.docx', '.epub'];
export const MAX_MB = 100; // the backend's MAX_UPLOAD_BYTES

// Empty means the file passes the client checks.
export function fileProblem(file) {
  const name = file.name.toLowerCase();
  if (!ACCEPTED.some((ext) => name.endsWith(ext))) {
    return `«${file.name}» باز نمی‌شود: فقط فایل PDF، DOCX یا EPUB.`;
  }
  if (file.size > MAX_MB * 1024 * 1024) {
    return `«${file.name}» بزرگ‌تر از ${MAX_MB.toLocaleString('fa-IR')} مگابایت است.`;
  }
  return '';
}
