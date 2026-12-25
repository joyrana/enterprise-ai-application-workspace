import { computed, DestroyRef, effect, inject, signal, untracked, type Signal } from "@angular/core";
import { toSignal } from "@angular/core/rxjs-interop";
import { ActivatedRoute } from "@angular/router";
import { can, canOpen, type Action } from "./access";
import { choicesFor, displayName, referenceName, storeOf, type EntityName } from "./data/entities";
import { createPager } from "./data/pager";
import type { Entity } from "./data/store";
import { currentSession, subscribeSession, type Session } from "./session";

const sessionState = signal(currentSession());
subscribeSession(() => sessionState.set(currentSession()));

export const session: Signal<Session> = sessionState.asReadonly();

/** What the signed-in person may do. Hides what they may not; the backend is what stops them. */
export function allowed(resource: string, action: Action): boolean {
  return can(session().roles, resource, action);
}

export function allowedPath(path: string): boolean {
  return canOpen(session().roles, path);
}

function reason(error: unknown): string {
  return error instanceof Error ? error.message : "Loading failed.";
}

export type LiveRecords = ReturnType<typeof liveRecords>;

/** One page of an entity's records, kept up to date. Call it while a component is being created. */
export function liveRecords(entity: EntityName) {
  const pager = createPager(storeOf(entity));
  const state = signal(pager.state());
  const unsubscribe = pager.subscribe(() => state.set(pager.state()));
  inject(DestroyRef).onDestroy(unsubscribe);
  const readable = computed(() => allowed(entity, "read"));
  effect((onCleanup) => {
    if (readable()) onCleanup(untracked(() => pager.start()));
  });
  return {
    items: computed(() => (readable() ? state().items : [])),
    page: computed(() => state().page),
    hasNext: computed(() => state().hasNext),
    next: () => pager.next(),
    previous: () => pager.previous(),
    search: (text: string) => pager.search(text),
    sortBy: (field: string) => pager.sortBy(field),
    ariaSort: (field: string) =>
      state().sort !== field ? "none" : state().descending ? "descending" : "ascending",
    arrow: (field: string) => (state().sort !== field ? "" : state().descending ? " ↓" : " ↑"),
    /** What an empty table says. */
    message(empty: string): string {
      if (!readable()) return "Your role does not let you see these records.";
      const { error, loading, q } = state();
      return error ?? (loading ? "Loading…" : q ? "Nothing matches your search." : empty);
    },
  };
}

/**
 * The record that a form edits (from `?id=` in the address), or a new one. `fill` runs when a
 * version of the record has loaded, so the form can show its values, and to empty it for a new one.
 */
export function liveRecord(entity: EntityName, fill: (record: Entity | undefined) => void) {
  const params = toSignal(inject(ActivatedRoute).queryParamMap, { requireSync: true });
  const id = computed(() => params().get("id"));
  const record = signal<Entity | undefined>(undefined);
  const error = signal<string | null>(null);
  const permitted = computed(() =>
    id() ? allowed(entity, "read") && allowed(entity, "update") : allowed(entity, "create"),
  );
  effect((onCleanup) => {
    const wanted = id();
    record.set(undefined);
    error.set(null);
    if (!wanted) return untracked(() => fill(undefined));
    if (!permitted()) return;
    let current = true;
    const load = async () => {
      try {
        const found = await storeOf(entity).get(wanted);
        if (!current) return;
        if (!found) return error.set("This record no longer exists.");
        if (found._version === untracked(record)?._version) return;
        record.set(found);
        fill(found);
      } catch (e) {
        if (current) error.set(reason(e));
      }
    };
    void load();
    const stop = storeOf(entity).subscribe(() => void load());
    onCleanup(() => {
      current = false;
      stop();
    });
  });
  return {
    record: record.asReadonly(),
    /** Why the form cannot be shown (yet), or an empty text. */
    problem: computed(() => {
      if (!permitted()) return `Your role does not let you ${id() ? "change" : "add"} these records.`;
      return error() ?? (id() && !record() ? "Loading…" : "");
    }),
    title: computed(() => {
      const found = record();
      return found ? `Editing ${displayName(entity, found)}` : "";
    }),
  };
}

/** Records to choose from in a reference field. `chosen` stays listed even when it could not be loaded. */
export function liveChoices(entity: EntityName, chosen: () => string) {
  const options = signal<readonly { id: string; name: string }[]>([]);
  const more = signal(false);
  effect((onCleanup) => {
    const selected = chosen();
    let current = true;
    onCleanup(() => {
      current = false;
    });
    const load = async () => {
      const found = await choicesFor(entity).catch(() => ({ items: [], more: false }));
      const list = found.items.map((record) => ({ id: record.id, name: displayName(entity, record) }));
      if (selected && !list.some((o) => o.id === selected)) {
        list.unshift({ id: selected, name: await referenceName(entity, selected) });
      }
      if (!current) return;
      options.set(list);
      more.set(found.more);
    };
    void load();
  });
  return { options: options.asReadonly(), more: more.asReadonly() };
}
