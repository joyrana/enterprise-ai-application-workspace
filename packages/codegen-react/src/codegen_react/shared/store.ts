/**
 * Where records live. Screens use the same interface for the in-browser store (a preview that needs
 * no server) and for the HTTP store, which talks to a backend implementing api/openapi.json.
 */
export interface Entity {
  id: string;
  /** Increases with every change. Sent back on update, so two people cannot overwrite each other. */
  _version: number;
}

/** A stored file, as records refer to it. */
export interface FileRef {
  id: string;
  name: string;
  size: number;
  type: string;
}

export interface Query {
  /** Text to look for in any field. */
  q?: string;
  /** Field to sort by, and the direction. */
  sort?: string;
  descending?: boolean;
  cursor?: string | null;
  limit?: number;
}

export interface Page {
  items: readonly Entity[];
  next_cursor: string | null;
}

export type Values = Record<string, unknown>;

export interface Store {
  page(query: Query): Promise<Page>;
  get(id: string): Promise<Entity | null>;
  create(values: Values): Promise<Entity>;
  update(id: string, version: number, values: Values): Promise<Entity>;
  remove(id: string, version: number): Promise<void>;
  /** Called after every change made through this store. */
  subscribe(listener: () => void): () => void;
}

export interface FileStore {
  upload(file: File): Promise<FileRef>;
  download(ref: FileRef): Promise<Blob>;
}

const MESSAGES: Record<number, string> = {
  401: "Your session has ended. Sign in again.",
  403: "You are not allowed to do this.",
  404: "The record no longer exists.",
  412: "Someone else changed this record. Reload it, then make your change again.",
  413: "The file is too large.",
};

export class StoreError extends Error {
  readonly status: number;

  constructor(status: number) {
    super(MESSAGES[status] ?? `The server answered ${status}. Try again later.`);
    this.name = "StoreError";
    this.status = status;
  }
}

function notifier() {
  const listeners = new Set<() => void>();
  return {
    notify: () => listeners.forEach((listener) => listener()),
    subscribe(listener: () => void) {
      listeners.add(listener);
      return () => {
        listeners.delete(listener);
      };
    },
  };
}

const PAGE = 25;

/** Compares two field values. `decimals` names the fields that hold exact decimal text. */
export type Compare = (field: string, a: unknown, b: unknown) => number;

/** The part of localStorage that is needed, so tests can pass their own. */
export type Storage = Pick<globalThis.Storage, "getItem" | "setItem">;

/** Keeps records in this browser. If storage is full or blocked, they last until the page closes. */
export function createLocalStore(collection: string, storage: Storage | null, compare: Compare): Store {
  const key = `generated-app:${collection}`;
  const events = notifier();
  let memory: Entity[] = [];
  const read = (): Entity[] => {
    try {
      const saved = storage?.getItem(key);
      return saved ? (JSON.parse(saved) as Entity[]) : memory;
    } catch {
      return memory;
    }
  };
  const write = (items: Entity[]) => {
    memory = items;
    try {
      storage?.setItem(key, JSON.stringify(items));
    } catch {
      // Keep going from memory.
    }
    events.notify();
  };
  const current = (items: Entity[], id: string, version: number): Entity => {
    const record = items.find((r) => r.id === id);
    if (!record) throw new StoreError(404);
    if (record._version !== version) throw new StoreError(412);
    return record;
  };
  return {
    async page({ q, sort, descending, cursor, limit = PAGE }) {
      const needle = q?.trim().toLowerCase();
      let items = read();
      if (needle) {
        items = items.filter((r) => Object.values(r).some((v) => String(v ?? "").toLowerCase().includes(needle)));
      }
      if (sort) {
        const value = (r: Entity) => (r as unknown as Values)[sort];
        items = [...items].sort((a, b) => compare(sort, value(a), value(b)) * (descending ? -1 : 1));
      }
      const start = Number(cursor ?? 0);
      const end = start + limit;
      return { items: items.slice(start, end), next_cursor: end < items.length ? String(end) : null };
    },
    async get(id) {
      return read().find((r) => r.id === id) ?? null;
    },
    async create(values) {
      const record = { ...values, id: crypto.randomUUID(), _version: 1 } as Entity;
      write([...read(), record]);
      return record;
    },
    async update(id, version, values) {
      const items = read();
      current(items, id, version);
      const record = { ...values, id, _version: version + 1 } as Entity;
      write(items.map((r) => (r.id === id ? record : r)));
      return record;
    },
    async remove(id, version) {
      const items = read();
      current(items, id, version);
      write(items.filter((r) => r.id !== id));
    },
    subscribe: events.subscribe,
  };
}

export type AuthHeaders = () => Promise<Record<string, string>>;

/** Talks to a backend that implements api/openapi.json, with the signed-in person's token. */
export function createHttpStore(baseUrl: string, collection: string, auth: AuthHeaders): Store {
  const url = `${baseUrl.replace(/\/+$/, "")}/${collection}`;
  const events = notifier();
  const request = async (path: string, method = "GET", body?: Values, version?: number): Promise<Response> => {
    const headers: Record<string, string> = { Accept: "application/json", ...(await auth()) };
    if (body) headers["Content-Type"] = "application/json";
    if (version !== undefined) headers["If-Match"] = `"${version}"`;
    const response = await fetch(url + path, { method, headers, body: body && JSON.stringify(body) });
    if (!response.ok) throw new StoreError(response.status);
    return response;
  };
  const at = (id: string) => `/${encodeURIComponent(id)}`;
  return {
    async page({ q, sort, descending, cursor, limit = PAGE }) {
      const params = new URLSearchParams({ limit: String(limit) });
      if (q?.trim()) params.set("q", q.trim());
      if (sort) params.set("sort", descending ? `-${sort}` : sort);
      if (cursor) params.set("cursor", cursor);
      return (await (await request(`?${params}`)).json()) as Page;
    },
    async get(id) {
      try {
        return (await (await request(at(id))).json()) as Entity;
      } catch (error) {
        if (error instanceof StoreError && error.status === 404) return null;
        throw error;
      }
    },
    async create(values) {
      const record = (await (await request("", "POST", values)).json()) as Entity;
      events.notify();
      return record;
    },
    async update(id, version, values) {
      const record = (await (await request(at(id), "PUT", values, version)).json()) as Entity;
      events.notify();
      return record;
    },
    async remove(id, version) {
      await request(at(id), "DELETE", undefined, version);
      events.notify();
    },
    subscribe: events.subscribe,
  };
}

const LOCAL_FILE_LIMIT = 1024 * 1024;

/** Preview only: small files are kept in this browser. */
export function createLocalFiles(storage: Storage | null): FileStore {
  const key = (id: string) => `generated-app-file:${id}`;
  return {
    async upload(file) {
      if (file.size > LOCAL_FILE_LIMIT) throw new Error("Without a server, files can be at most 1 MB.");
      const bytes = new Uint8Array(await file.arrayBuffer());
      const id = crypto.randomUUID();
      try {
        storage?.setItem(key(id), btoa(Array.from(bytes, (b) => String.fromCharCode(b)).join("")));
      } catch {
        throw new Error("This browser has no room left for the file.");
      }
      return { id, name: file.name, size: file.size, type: file.type };
    },
    async download(ref) {
      const saved = storage?.getItem(key(ref.id));
      if (!saved) throw new StoreError(404);
      return new Blob([Uint8Array.from(atob(saved), (c) => c.charCodeAt(0))], { type: "application/octet-stream" });
    },
  };
}

export function createHttpFiles(baseUrl: string, auth: AuthHeaders): FileStore {
  const url = `${baseUrl.replace(/\/+$/, "")}/_files`;
  return {
    async upload(file) {
      const body = new FormData();
      body.set("file", file);
      const response = await fetch(url, { method: "POST", headers: await auth(), body });
      if (!response.ok) throw new StoreError(response.status);
      return (await response.json()) as FileRef;
    },
    async download(ref) {
      const response = await fetch(`${url}/${encodeURIComponent(ref.id)}`, { headers: await auth() });
      if (!response.ok) throw new StoreError(response.status);
      return response.blob();
    },
  };
}
