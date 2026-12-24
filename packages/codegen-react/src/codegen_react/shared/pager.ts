import type { Entity, Store } from "./store";

/** What a list screen shows. */
export interface PageState {
  items: readonly Entity[];
  loading: boolean;
  error: string | null;
  q: string;
  sort: string | null;
  descending: boolean;
  /** Counted from 1. */
  page: number;
  hasNext: boolean;
}

export type Pager = ReturnType<typeof createPager>;

/** One page of records at a time, with search and sorting. Screens render `state()` after each change. */
export function createPager(store: Store) {
  const listeners = new Set<() => void>();
  let state: PageState = {
    items: [],
    loading: true,
    error: null,
    q: "",
    sort: null,
    descending: false,
    page: 1,
    hasNext: false,
  };
  let cursors: (string | null)[] = [null];
  let next: string | null = null;
  let latest = 0;

  const set = (change: Partial<PageState>) => {
    state = { ...state, ...change };
    listeners.forEach((listener) => listener());
  };
  const load = async () => {
    const request = ++latest; // an answer to an older question is dropped
    set({ loading: true });
    try {
      const { q, sort, descending, page } = state;
      const result = await store.page({ q, sort: sort ?? undefined, descending, cursor: cursors[page - 1] });
      if (request !== latest) return;
      if (result.items.length === 0 && page > 1) {
        set({ page: page - 1 }); // the last record of this page was deleted
        return load();
      }
      next = result.next_cursor;
      set({ items: result.items, loading: false, error: null, hasNext: next !== null });
    } catch (error) {
      if (request !== latest) return;
      set({ items: [], loading: false, error: error instanceof Error ? error.message : "Loading failed." });
    }
  };
  const restart = (change: Partial<PageState>) => {
    cursors = [null];
    set({ ...change, page: 1 });
    void load();
  };

  return {
    state: () => state,
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
    /** Loads the first page and follows later changes. Returns a function that stops. */
    start() {
      void load();
      return store.subscribe(() => void load());
    },
    reload: load,
    search: (q: string) => restart({ q }),
    /** First ascending, then descending, then unsorted. */
    sortBy(field: string) {
      if (state.sort !== field) restart({ sort: field, descending: false });
      else if (!state.descending) restart({ descending: true });
      else restart({ sort: null, descending: false });
    },
    next() {
      if (!next || state.loading) return;
      cursors = [...cursors.slice(0, state.page), next];
      set({ page: state.page + 1 });
      void load();
    },
    previous() {
      if (state.page === 1 || state.loading) return;
      set({ page: state.page - 1 });
      void load();
    },
  };
}
