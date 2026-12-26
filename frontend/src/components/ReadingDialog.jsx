import { useId, useLayoutEffect, useRef } from 'react';

export default function ReadingDialog({ title, className = '', onClose, children }) {
  const ref = useRef(null);
  const titleId = useId();
  useLayoutEffect(() => {
    const dialog = ref.current;
    dialog.showModal();
    return () => dialog.close();
  }, []);

  return <dialog ref={ref} className={('reading-dialog ' + className).trim()} aria-labelledby={titleId}
    onCancel={event => { event.preventDefault(); onClose(); }}
    onKeyDown={event => event.stopPropagation()}>
    <h3 id={titleId}>{title}</h3>
    {children}
  </dialog>;
}
