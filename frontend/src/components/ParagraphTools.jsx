import { useLayoutEffect, useRef } from 'react';
import { FiCopy, FiCornerUpLeft, FiEdit3, FiRotateCw } from 'react-icons/fi';

export function Sparkle({ size = 16, ...props }) {
  return (
    <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor"
      strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" {...props}>
      <path d="M12 3l1.8 5.2L19 10l-5.2 1.8L12 17l-1.8-5.2L5 10l5.2-1.8z" />
    </svg>
  );
}

// What the reader can do with one translated paragraph. In the page margin the
// buttons stand under each other; in a narrow window the bottom bar shows them.
export default function ParagraphTools({ row, translatable, busy, inBar, actions }) {
  const strip = useRef(null);
  const table = row.block_kind === 'table';

  // Beside a short or half-visible paragraph the strip moves up or down along it,
  // so all its buttons stay inside the visible part of the sheet.
  useLayoutEffect(() => {
    if (inBar) return undefined;
    const node = strip.current;
    const pair = node.parentElement;
    const scroller = pair.parentElement;
    const place = () => {
      const top = pair.offsetTop - scroller.scrollTop;
      const spare = pair.offsetHeight - node.offsetHeight;
      const inView = Math.max(4, Math.min(top, scroller.clientHeight - node.offsetHeight - 4));
      node.style.top = Math.max(Math.min(0, spare), Math.min(Math.max(0, spare), inView - top)) + 'px';
    };
    const observer = new ResizeObserver(place);
    [node, pair, scroller].forEach(item => observer.observe(item));
    scroller.addEventListener('scroll', place, { passive: true });
    place();
    return () => {
      observer.disconnect();
      scroller.removeEventListener('scroll', place);
    };
  }, [inBar]);

  const tool = (Icon, text, name, onClick, disabled = busy) => (
    <button type="button" aria-label={name} title={name} disabled={disabled} onClick={onClick}>
      <Icon size={16} aria-hidden="true" /><span>{text}</span>
    </button>
  );
  const changed = { edited: 'ویرایش‌شده', refined: 'روان‌شده' }[row.kind];
  return (
    <div ref={strip} role="toolbar" aria-label={table ? 'ابزارهای جدول' : 'ابزارهای بند'}
      className={'pair-tools ' + (inBar ? 'in-bar' : 'in-margin')}>
      {changed && <strong>{changed}</strong>}
      {row.can_undo && tool(FiCornerUpLeft, 'برگردان', 'برگردان به نسخهٔ قبل', actions.undo)}
      {!table && tool(FiEdit3, 'ویرایش', 'ویرایش', actions.edit)}
      {!table && translatable && tool(Sparkle, inBar ? 'روان‌تر کن' : 'روان‌تر', 'روان‌تر کن', actions.refine)}
      {tool(FiCopy, 'کپی', table ? 'کپی ترجمهٔ جدول' : 'کپی ترجمهٔ بند', actions.copy, false)}
      {/* An interrupted paragraph has this button next to its status. */}
      {translatable && !['failed', 'stopped'].includes(row.state) &&
        tool(FiRotateCw, 'از اول', 'ترجمه از اول', actions.restart)}
    </div>
  );
}
