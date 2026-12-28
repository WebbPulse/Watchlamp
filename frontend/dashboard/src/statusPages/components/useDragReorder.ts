/**
 * Reordering by dragging a row's handle, with a mouse, a pen or a finger.
 */

import {
  useEffect,
  useRef,
  useState,
  type PointerEvent as ReactPointerEvent,
  type RefObject,
} from 'react';

/** A drag in progress. */
export interface Drag {
  /** The dragged row's key. */
  readonly key: string;
  /** Where the row started. */
  readonly from: number;
  /** The index the row would land at if dropped now. */
  readonly to: number;
}

/** What {@link useDragReorder} returns. */
export interface DragReorder {
  /** Goes on the list whose items are the rows, in order. */
  readonly listRef: RefObject<HTMLOListElement | null>;
  /** The drag in progress, or null. */
  readonly drag: Drag | null;
  /** Starts dragging a row from a press on its handle. */
  readonly start: (event: ReactPointerEvent, key: string, from: number) => void;
}

/**
 * Finds where a dragged row would land: after every other row whose middle
 * is above the pointer.
 *
 * @param middles - The vertical middle of each row, in order.
 * @param from - The dragged row's index.
 * @param y - The pointer's vertical position.
 * @returns The index the row would have after the drop.
 */
export function dropIndex(
  middles: readonly number[],
  from: number,
  y: number
): number {
  return middles.filter((middle, index) => index !== from && middle < y).length;
}

/**
 * Tracks a handle drag and reports the move once it is dropped. Escape or an
 * interrupted touch leaves the order alone.
 *
 * @param onDrop - Moves the row with the given key to the given index.
 * @returns The list ref, the drag and its starter.
 */
export function useDragReorder(
  onDrop: (key: string, to: number) => void
): DragReorder {
  const listRef = useRef<HTMLOListElement>(null);
  const [drag, setDrag] = useState<Drag | null>(null);
  const dropRef = useRef(onDrop);
  useEffect(() => {
    dropRef.current = onDrop;
  });

  const key = drag?.key ?? null;
  const from = drag?.from ?? 0;
  useEffect(() => {
    if (key === null) {
      return;
    }
    const controller = new AbortController();
    const { signal } = controller;

    /**
     * Where the row would land for a pointer position.
     *
     * @param event - The pointer event.
     * @returns The index.
     */
    function targetOf(event: PointerEvent): number {
      const middles = [...(listRef.current?.children ?? [])].map((row) => {
        const box = row.getBoundingClientRect();
        return box.top + box.height / 2;
      });
      return dropIndex(middles, from, event.clientY);
    }

    /** Ends the drag without moving anything. */
    function cancel() {
      setDrag(null);
    }

    window.addEventListener(
      'pointermove',
      (event) => {
        setDrag({ key, from, to: targetOf(event) });
      },
      { signal }
    );
    window.addEventListener(
      'pointerup',
      (event) => {
        setDrag(null);
        const to = targetOf(event);
        if (to !== from) {
          dropRef.current(key, to);
        }
      },
      { signal }
    );
    window.addEventListener('pointercancel', cancel, { signal });
    window.addEventListener(
      'keydown',
      (event) => {
        if (event.key === 'Escape') {
          cancel();
        }
      },
      { signal }
    );
    return () => {
      controller.abort();
    };
  }, [key, from]);

  return {
    listRef,
    drag,
    start: (event, rowKey, index) => {
      if (event.button === 0) {
        event.preventDefault();
        setDrag({ key: rowKey, from: index, to: index });
      }
    },
  };
}
