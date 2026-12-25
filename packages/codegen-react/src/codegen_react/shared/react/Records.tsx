import { Button, Input, MessageBar, MessageBarBody, Spinner } from "@fluentui/react-components";
import { useEffect, useState, useSyncExternalStore, type ReactNode } from "react";
import { displayName, downloadFile, referenceName, storeOf, type EntityName } from "../data/entities";
import { createPager, type PageState, type Pager } from "../data/pager";
import type { Entity, FileRef } from "../data/store";
import { NotAllowed, useAccess } from "./Access";

export interface Records extends PageState {
  pager: Pager;
  /** Props for the header cell of a column that can be sorted. */
  sortable: (field: string) => {
    sortable: true;
    sortDirection: "ascending" | "descending" | undefined;
    onClick: () => void;
  };
  /** What an empty table says. */
  message: (empty: string) => string;
}

/** One page of an entity's records, kept up to date. */
export function useRecords(entity: EntityName): Records {
  const allowed = useAccess().can(entity, "read");
  const [pager] = useState(() => createPager(storeOf(entity)));
  const state = useSyncExternalStore(pager.subscribe, pager.state);
  useEffect(() => (allowed ? pager.start() : undefined), [allowed, pager]);
  return {
    ...state,
    items: allowed ? state.items : [],
    pager,
    sortable: (field) => ({
      sortable: true,
      sortDirection: state.sort === field ? (state.descending ? "descending" : "ascending") : undefined,
      onClick: () => pager.sortBy(field),
    }),
    message(empty) {
      if (!allowed) return "Your role does not let you see these records.";
      return state.error ?? (state.loading ? "Loading…" : state.q ? "Nothing matches your search." : empty);
    },
  };
}

export function SearchRecords({ records, label }: { records: Records; label: string }) {
  const [text, setText] = useState("");
  useEffect(() => {
    if (text === records.pager.state().q) return;
    const timer = setTimeout(() => records.pager.search(text), 250);
    return () => clearTimeout(timer);
  }, [text, records.pager]);
  return (
    <Input
      type="search"
      aria-label={`Search ${label}`}
      placeholder="Search"
      value={text}
      onChange={(_, data) => setText(data.value)}
    />
  );
}

export function Pages({ records, label }: { records: Records; label: string }) {
  if (records.page === 1 && !records.hasNext) return null;
  return (
    <nav aria-label={`${label} pages`}>
      <Button disabled={records.page === 1} onClick={records.pager.previous}>
        Previous
      </Button>
      <span role="status">{` Page ${records.page} `}</span>
      <Button disabled={!records.hasNext} onClick={records.pager.next}>
        Next
      </Button>
    </nav>
  );
}

export interface Editing {
  id: string | null;
  record: Entity | undefined;
  error: string | null;
  /** Changes when the form must start again from the stored values. */
  key: string;
}

/** The record a form edits, or a new one when `id` is null. */
export function useRecord(entity: EntityName, id: string | null): Editing {
  const allowed = useAccess().can(entity, "read");
  const [found, setFound] = useState<{ id: string; record?: Entity; error: string | null } | null>(null);
  useEffect(() => {
    if (!id || !allowed) return;
    let current = true;
    const load = () =>
      storeOf(entity)
        .get(id)
        .then(
          (record) => {
            if (!current) return;
            setFound({ id, record: record ?? undefined, error: record ? null : "This record no longer exists." });
          },
          (error: unknown) => {
            if (current) setFound({ id, error: error instanceof Error ? error.message : "Loading failed." });
          },
        );
    void load();
    const stop = storeOf(entity).subscribe(() => void load());
    return () => {
      current = false;
      stop();
    };
  }, [allowed, entity, id]);
  const match = found?.id === id ? found : null;
  return {
    id,
    record: match?.record,
    error: match?.error ?? null,
    key: match?.record ? `${match.record.id}:${match.record._version}` : "new",
  };
}

/** Shows a form once its record has loaded, and only to people who may save it. */
export function RecordForm({
  entity,
  editing,
  children,
}: {
  entity: EntityName;
  editing: Editing;
  children: ReactNode;
}) {
  const { can } = useAccess();
  if (!can(entity, editing.id ? "update" : "create") || (editing.id && !can(entity, "read"))) {
    return <NotAllowed>{`Your role does not let you ${editing.id ? "change" : "add"} these records.`}</NotAllowed>;
  }
  if (editing.error) {
    return (
      <MessageBar intent="error">
        <MessageBarBody>{editing.error}</MessageBarBody>
      </MessageBar>
    );
  }
  if (!editing.id) return children;
  if (!editing.record) return <Spinner label="Loading…" />;
  return (
    <>
      <MessageBar intent="info">
        <MessageBarBody>{`Editing ${displayName(entity, editing.record)}`}</MessageBarBody>
      </MessageBar>
      {children}
    </>
  );
}

export function ReferenceName({ entity, id }: { entity: EntityName; id: string | null }) {
  const [name, setName] = useState("…");
  useEffect(() => {
    let current = true;
    const show = (text: string) => {
      if (current) setName(text);
    };
    if (id) void referenceName(entity, id).then(show);
    else show("—");
    return () => {
      current = false;
    };
  }, [entity, id]);
  return <>{name}</>;
}

export function FileLink({ file }: { file: FileRef | null }) {
  const [error, setError] = useState<string | null>(null);
  if (!file) return <>—</>;
  const download = () =>
    downloadFile(file).then(
      () => setError(null),
      (e: unknown) => setError(e instanceof Error ? e.message : "The download failed."),
    );
  return (
    <>
      <Button size="small" aria-label={`Download ${file.name}`} onClick={() => void download()}>
        {file.name}
      </Button>
      {error && <span role="alert">{` ${error}`}</span>}
    </>
  );
}
