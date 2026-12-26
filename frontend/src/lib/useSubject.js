import { useCallback, useEffect, useRef, useState } from 'react';
import { errorMessage, getDocumentInfo, getSubjects, setSubject } from '../services/api';

const NONE = { key: null, name: 'نامشخص' };

// What the open book is about. `initial` is the subject the book was opened with.
//
// One request runs at a time. A pick made meanwhile waits for its answer, and only the
// last one is sent then, so an older request can never overwrite a newer pick.
export default function useSubject(docId, initial) {
  const [list, setList] = useState([]); // empty until the server has sent it
  const [listError, setListError] = useState('');
  const [state, setState] = useState({});
  const current = useRef(null); // the saving of the last book with a pick

  const load = useCallback(() => {
    getSubjects()
      .then((subjects) => {
        setList([NONE, ...subjects]);
        setListError('');
      })
      .catch((err) => setListError('فهرست موضوع‌ها گرفته نشد: ' + errorMessage(err)));
  }, []);
  useEffect(load, [load]);

  // The state of another book, or an answer that comes after leaving it, is not shown here.
  const { saved, wanted, status, message } = state.docId === docId
    ? state : { saved: initial ?? null, wanted: null, status: 'idle', message: '' };
  const nameOf = (key) => list.find((s) => s.key === key)?.name ?? '';

  async function save(job) {
    let message;
    let key;
    do {
      key = job.wanted;
      message = '';
      try {
        job.saved = (await setSubject(job.docId, key)).subject;
        job.unsure = false;
      } catch (err) {
        // The request may have reached the database all the same, so ask what is there now.
        try {
          job.saved = (await getDocumentInfo(job.docId)).subject;
          job.unsure = false;
          if (job.saved !== key) {
            message = `موضوع «${nameOf(key)}» ذخیره نشد. موضوع کتاب همان «${nameOf(job.saved)}» است.`;
          }
        } catch {
          job.unsure = true; // `saved` may be out of date until the server answers again
          message = `ذخیرهٔ موضوع «${nameOf(key)}» تأیید نشد: ${errorMessage(err)}`;
        }
      }
    } while (job.wanted !== key);
    job.running = null;
    if (current.current === job) {
      setState({ docId: job.docId, saved: job.saved, wanted: key, status: message ? 'error' : 'saved', message });
    }
    return message;
  }

  function pick(key) {
    let job = current.current;
    if (job?.docId !== docId) job = current.current = { docId, saved, running: null };
    if (!job.running && !job.unsure && status !== 'error' && key === job.saved) return;
    job.wanted = key;
    setState({ docId, saved: job.saved, wanted: key, status: 'saving', message: '' });
    job.running ??= save(job);
  }

  return {
    list, listError, load, saved, wanted, status, message, pick,
    name: saved ? nameOf(saved) : '',
    // The user has seen how the last save ended.
    settle: () => setState((s) => (s.status === 'saving' ? s : { ...s, status: 'idle', message: '' })),
    // Before leaving the book: waits for a running save and returns its problem, or ''.
    flush: async () => (current.current?.docId === docId && await current.current.running) || '',
  };
}
