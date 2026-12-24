import { useEffect, useRef } from 'react';

function TableCrop({ image, box, source }) {
  const canvas = useRef(null);
  useEffect(() => {
    const img = new Image();
    img.onload = () => {
      const [left, top, right, bottom] = box;
      const x = Math.max(0, Math.floor(left * img.width) - 2);
      const y = Math.max(0, Math.floor(top * img.height) - 2);
      const width = Math.min(img.width, Math.ceil(right * img.width) + 2) - x;
      const height = Math.min(img.height, Math.ceil(bottom * img.height) + 2) - y;
      const node = canvas.current;
      node.width = width;
      node.height = height;
      node.getContext('2d').drawImage(img, x, y, width, height, 0, 0, width, height);
    };
    img.src = 'data:image/png;base64,' + image;
    return () => { img.onload = null; };
  }, [image, box]);
  return <canvas ref={canvas} role="img" aria-label={source} className="max-w-full mx-auto" />;
}

export default function PdfTable({ row, image, translationDir }) {
  const translated = Boolean(translationDir);
  const cells = translated ? row.translated_cells : row.cells;
  const label = translated ? 'ترجمهٔ جدول' : 'جدول اصلی';
  return <div className="pdf-table">
    <small>{label}</small>
    {row.estimated_grid && <small> · چیدمان تقریبی</small>}
    {cells ? <table dir={translationDir || 'ltr'} className={translated ? 'reading-fa' : undefined} aria-label={label}>
      <tbody>{cells.map((values, i) => <tr key={i}>
        {values.map((text, j) => {
          const [height, width] = row.spans?.['r' + i + 'c' + j] ?? [1, 1];
          return height ? <td key={j} dir={translated ? undefined : 'auto'} rowSpan={height} colSpan={width}>
            <bdi>{text}</bdi>
          </td> : null;
        })}
      </tr>)}</tbody>
    </table> : image && row.boxes?.length ?
      <TableCrop image={image} box={row.boxes[0]} source={row.source} /> :
      <pre dir="auto" className="whitespace-pre-wrap">{row.source}</pre>}
    {!cells && <small>ساختار سلول‌ها مشخص نیست. فقط تصویر جدول نمایش داده می‌شود.</small>}
  </div>;
}
