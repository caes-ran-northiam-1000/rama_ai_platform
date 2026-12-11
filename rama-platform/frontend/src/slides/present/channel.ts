import { createId } from '../core/factories';

export type Blackout = 'black' | 'white' | null;

/** Everything two windows must agree on. Indices are deck slide indices. */
export interface ShowState {
  index: number;
  step: number;
  blackout: Blackout;
  finished: boolean;
  paused: boolean;
  startedAt: number;
}

type Message =
  | { type: 'hello'; from: string }
  | { type: 'state'; from: string; state: ShowState };

export interface ShowChannel {
  readonly id: string;
  readonly supported: boolean;
  publish(state: ShowState): void;
  /** Called for state from OTHER windows only. */
  subscribe(listener: (state: ShowState, from: string) => void): () => void;
  /** Called when another window joins and wants the current state. */
  onPeerJoin(listener: () => void): () => void;
  /** Ask the other windows to publish their state. */
  requestState(): void;
  close(): void;
}

/** Same-origin sync between the audience window and the presenter console. */
export function createShowChannel(deckId: string): ShowChannel {
  const id = createId();
  if (typeof BroadcastChannel === 'undefined') {
    return {
      id,
      supported: false,
      publish: () => undefined,
      subscribe: () => () => undefined,
      onPeerJoin: () => () => undefined,
      requestState: () => undefined,
      close: () => undefined,
    };
  }

  const bc = new BroadcastChannel(`slides:show:${deckId}`);
  const stateListeners = new Set<(s: ShowState, from: string) => void>();
  const joinListeners = new Set<() => void>();

  bc.onmessage = (e: MessageEvent<Message>) => {
    const m = e.data;
    if (!m || m.from === id) return;
    if (m.type === 'state') stateListeners.forEach((l) => l(m.state, m.from));
    else if (m.type === 'hello') joinListeners.forEach((l) => l());
  };

  const post = (m: Message) => {
    try {
      bc.postMessage(m);
    } catch {
      /* channel closed */
    }
  };

  return {
    id,
    supported: true,
    publish: (state) => post({ type: 'state', from: id, state }),
    subscribe(listener) {
      stateListeners.add(listener);
      return () => {
        stateListeners.delete(listener);
      };
    },
    onPeerJoin(listener) {
      joinListeners.add(listener);
      return () => {
        joinListeners.delete(listener);
      };
    },
    requestState: () => post({ type: 'hello', from: id }),
    close() {
      stateListeners.clear();
      joinListeners.clear();
      bc.close();
    },
  };
}
