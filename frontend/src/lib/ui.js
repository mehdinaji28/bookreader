import { useEffect, useState } from 'react';

// Numbers in Persian digits: fa(12) → "۱۲"
export function fa(n) {
  return Number(n).toLocaleString('fa-IR', { useGrouping: false });
}

// "۱۲" or "12" → 12 (the page box accepts both keyboards)
export function parseNumber(text) {
  const latin = String(text).replace(/[۰-۹]/g, (d) => '۰۱۲۳۴۵۶۷۸۹'.indexOf(d));
  return parseInt(latin, 10);
}

// useState that survives a page refresh (localStorage, JSON).
export function useStoredState(key, initial, migrate) {
  const [value, setValue] = useState(() => {
    try {
      const saved = localStorage.getItem(key);
      if (saved === null) return initial;
      const parsed = JSON.parse(saved);
      return migrate ? migrate(parsed) : parsed;
    } catch {
      return initial;
    }
  });
  useEffect(() => {
    localStorage.setItem(key, JSON.stringify(value));
  }, [key, value]);
  return [value, setValue];
}

// Closes a menu or popover on Escape or on a click outside `ref`.
export function useDismiss(ref, open, onClose) {
  useEffect(() => {
    if (!open) return undefined;
    const onPointer = (e) => {
      if (ref.current && !ref.current.contains(e.target)) onClose();
    };
    const onKey = (e) => {
      if (e.key === 'Escape') {
        e.stopPropagation();
        onClose();
      }
    };
    document.addEventListener('mousedown', onPointer);
    document.addEventListener('keydown', onKey);
    return () => {
      document.removeEventListener('mousedown', onPointer);
      document.removeEventListener('keydown', onKey);
    };
  }, [ref, open, onClose]);
}
