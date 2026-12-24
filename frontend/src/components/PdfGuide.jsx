import { useLayoutEffect, useRef } from 'react';
import { fa } from '../lib/ui';

function paragraphBounds(boxes) {
  const left = Math.min(...boxes.map(b => b[0]));
  const top = Math.min(...boxes.map(b => b[1]));
  const right = Math.max(...boxes.map(b => b[2]));
  const bottom = Math.max(...boxes.map(b => b[3]));
  return {
    left: left * 100 + '%', top: top * 100 + '%',
    width: (right - left) * 100 + '%', height: (bottom - top) * 100 + '%',
  };
}

// Scroll to a selection only when it is outside the visible part of the PDF.
export default function PdfGuide({ src, label, rows, reading, running, jump, swapped, fitPage }) {
  const frame = useRef(null);
  const sheet = useRef(null);
  const boxes = rows.find(row => row.paragraph_id === reading)?.boxes;
  const first = boxes?.length ? Math.min(...boxes.map(b => b[1])) : null;
  const last = boxes?.length ? Math.max(...boxes.map(b => b[3])) : null;

  useLayoutEffect(() => {
    const pane = frame.current;
    const paper = sheet.current;
    const img = paper.querySelector('img');
    function align() {
      if (!img.naturalHeight) return;
      const height = pane.clientHeight;
      paper.style.maxWidth = fitPage ? height * img.naturalWidth / img.naturalHeight + 'px' : '';
      if (fitPage || first === null) return;
      const size = paper.offsetHeight;
      const top = first * size;
      const bottom = last * size;
      if (top < pane.scrollTop || bottom > pane.scrollTop + height) {
        pane.scrollTop = Math.min(top - 12, (top + bottom - height) / 2);
      }
    }
    const observer = new ResizeObserver(align);
    observer.observe(pane);
    observer.observe(paper);
    img.addEventListener('load', align);
    align();
    return () => {
      observer.disconnect();
      img.removeEventListener('load', align);
    };
  }, [first, last, fitPage]);

  return <div ref={frame} role="region" aria-label={label} tabIndex={0}
    className={'pdf-frame' + (swapped ? ' order-last' : '')}>
    <div ref={sheet} className="pdf-sheet">
      <img src={'data:image/png;base64,' + src} alt={label} draggable={false} />
      {rows.map(({ paragraph_id: id, boxes }, index) => boxes?.length > 0 &&
        <button key={id} type="button" className="pdf-hit" aria-label={'رفتن به بند ' + fa(index + 1)}
          data-mark={running === id ? 'running' : reading === id ? 'reading' : ''}
          onClick={() => jump(id)}>
          {reading === id &&
            <i aria-hidden="true" className="pdf-boundary" style={paragraphBounds(boxes)} />}
          {boxes.map(([x, y, right, bottom], i) => <span key={i} style={{
            left: x * 100 + '%', top: y * 100 + '%',
            width: (right - x) * 100 + '%', height: (bottom - y) * 100 + '%',
          }} />)}
        </button>)}
    </div>
  </div>;
}
