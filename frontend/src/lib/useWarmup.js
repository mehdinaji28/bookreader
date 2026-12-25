import { useEffect, useEffectEvent, useState } from 'react';
import { warmModel } from '../services/api';

// A short pause before loading. Refining a page is a series of requests with tiny
// gaps between them, and a user can pass over several models quickly.
const IDLE_MS = 300;

// Loads `model` into memory once for each open book and model, while the user is
// still looking at the page. Pass no model when it cannot be loaded.
//
// `idle` is false while a translation runs. The page translation takes the GPU
// paragraph by paragraph, so loading another model then would push the working one
// out of memory between two paragraphs. A load that has started is not dropped when
// a translation begins: the translation needs the same model.
//
// Returns true while the model is loading.
export default function useWarmup({ docId, model, idle, onError }) {
  const key = docId && model ? docId + ' ' + model : '';
  const [started, setStarted] = useState('');
  const [finished, setFinished] = useState(false);
  const due = key !== '' && started === key;
  const report = useEffectEvent(onError);

  // Another book or model starts from the beginning. Without this, going back to an
  // earlier model would skip the wait below.
  useEffect(() => () => setStarted(''), [key]);

  useEffect(() => {
    if (!key || !idle) return undefined;
    const timer = setTimeout(() => setStarted(key), IDLE_MS);
    return () => clearTimeout(timer);
  }, [key, idle]);

  useEffect(() => {
    if (!due) return undefined;
    // Leaving the book or picking another model makes the answer irrelevant.
    const controller = new AbortController();
    warmModel(model, controller.signal)
      .catch((err) => {
        if (!controller.signal.aborted) report(err);
      })
      .finally(() => {
        if (!controller.signal.aborted) setFinished(true);
      });
    return () => {
      controller.abort();
      setFinished(false);
    };
  }, [due, key, model]);

  return due && !finished;
}
