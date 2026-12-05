import { useEffect, useReducer } from 'react';
import { on } from './core.js';

/** Перерисовать компонент, когда в ядре произошло одно из событий (только нужные — без лишних рендеров). */
export function useCoreEvents(...events) {
  const [tick, bump] = useReducer(x => x + 1, 0);
  useEffect(() => {
    const offs = events.map(e => on(e, bump));
    return () => offs.forEach(off => off());
  }, [events.join('|')]); // eslint-disable-line react-hooks/exhaustive-deps
  return tick;
}

/** Подписка на событие с обработчиком. */
export function useCoreEvent(event, handler) {
  useEffect(() => on(event, handler), [event, handler]);
}
