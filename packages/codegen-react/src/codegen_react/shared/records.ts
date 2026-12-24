
let chosen: { stores: Map<EntityName, Store>; files: FileStore } | null = null;

function browserStorage(): Storage | null {
  try {
    return window.localStorage;
  } catch {
    return null; // blocked by the browser: records last until the page closes
  }
}

function backend() {
  if (chosen) return chosen;
  const { apiUrl } = currentConfig();
  const stores = new Map<EntityName, Store>();
  for (const entity of Object.keys(FIELDS) as EntityName[]) {
    stores.set(
      entity,
      apiUrl
        ? createHttpStore(apiUrl, entity, authHeaders)
        : createLocalStore(entity, browserStorage(), (field, a, b) => compareValues(FIELDS[entity][field], a, b)),
    );
  }
  chosen = { stores, files: apiUrl ? createHttpFiles(apiUrl, authHeaders) : createLocalFiles(browserStorage()) };
  return chosen;
}

export function storeOf(entity: EntityName): Store {
  const store = backend().stores.get(entity);
  if (!store) throw new Error(`Unknown entity ${entity}`);
  return store;
}

function compareValues(kind: Kind | undefined, a: unknown, b: unknown): number {
  const empty = (value: unknown) => value === null || value === undefined;
  if (empty(a) || empty(b)) return Number(empty(a)) - Number(empty(b));
  if (kind === "money") return compareDecimals(String(a), String(b));
  if (kind === "number" || kind === "boolean") return Number(a) - Number(b);
  return String(a).localeCompare(String(b));
}

/**
 * Saves what a form holds: a new record, or a new version of `editing`. Fields that the form does
 * not show keep their value. For a file field, `undefined` keeps the stored file and null removes it.
 */
export async function saveRecord(entity: EntityName, values: Values, editing?: Entity): Promise<Entity> {
  const before = (editing ?? {}) as unknown as Values;
  const record: Values = {};
  for (const [name, kind] of Object.entries(FIELDS[entity])) {
    const raw = values[name];
    const keep = !(name in values) || (kind === "file" && raw === undefined);
    record[name] = keep ? (before[name] ?? (kind === "boolean" ? false : null)) : await toStored(kind, raw);
  }
  const store = storeOf(entity);
  return editing ? store.update(editing.id, editing._version, record) : store.create(record);
}

async function toStored(kind: Kind, raw: unknown): Promise<unknown> {
  if (kind === "boolean") return raw === true;
  if (raw === null || raw === undefined || raw === "") return null;
  if (kind === "file") return backend().files.upload(raw as File);
  if (kind === "number") return Number(raw);
  if (kind === "datetime") return new Date(String(raw)).toISOString();
  if (kind === "money") {
    const amount = normalizeDecimal(String(raw));
    if (amount === null) throw new Error(`"${String(raw)}" is not an amount.`);
    return amount;
  }
  return String(raw);
}

export async function deleteRecord(entity: EntityName, record: Entity): Promise<void> {
  await storeOf(entity).remove(record.id, record._version);
}

/** The text a form control starts with when it edits a record. */
export function fieldValue(entity: EntityName, record: Entity | undefined, name: string): string {
  const value = (record as unknown as Values | undefined)?.[name];
  if (value === null || value === undefined) return "";
  if (FIELDS[entity][name] === "datetime") {
    const time = new Date(String(value));
    return new Date(time.getTime() - time.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  }
  return String(value);
}

export function fileValue(record: Entity | undefined, name: string): FileRef | null {
  return ((record as unknown as Values | undefined)?.[name] as FileRef | null | undefined) ?? null;
}

export function referenceId(record: Entity, name: string): string | null {
  return ((record as unknown as Values)[name] as string | null | undefined) ?? null;
}

export function display(entity: EntityName, record: Entity, name: string): string {
  const value = (record as unknown as Values)[name];
  if (value === null || value === undefined || value === "") return "—";
  const kind = FIELDS[entity][name];
  if (kind === "money") return formatDecimal(String(value));
  if (kind === "boolean") return value ? "Yes" : "No";
  if (kind === "number") return Number(value).toLocaleString();
  if (kind === "datetime") return new Date(String(value)).toLocaleString();
  if (kind === "file") return (value as FileRef).name;
  return String(value);
}

/** A short label for a record: its first field with a value, or a shortened id. */
export function displayName(entity: EntityName, record: Entity): string {
  for (const [name, kind] of Object.entries(FIELDS[entity])) {
    if (kind === "reference") continue;
    const text = display(entity, record, name);
    if (text !== "—") return text;
  }
  return record.id.slice(0, 8);
}

/** The label of a record that another record refers to. */
export async function referenceName(entity: EntityName, id: string): Promise<string> {
  try {
    const record = await storeOf(entity).get(id);
    return record ? displayName(entity, record) : "Deleted record";
  } catch {
    return id.slice(0, 8); // for example, a role that may not read the other records
  }
}

const CHOICES = 1000;

/** Records to choose from in a reference field, and whether there were too many to list. */
export async function choicesFor(entity: EntityName): Promise<{ items: Entity[]; more: boolean }> {
  const items: Entity[] = [];
  let cursor: string | null = null;
  do {
    const page: { items: readonly Entity[]; next_cursor: string | null } = await storeOf(entity).page({ cursor, limit: 100 });
    items.push(...page.items);
    cursor = page.next_cursor;
  } while (cursor && items.length < CHOICES);
  return { items, more: cursor !== null };
}

export async function downloadFile(file: FileRef): Promise<void> {
  const url = URL.createObjectURL(await backend().files.download(file));
  const link = document.createElement("a");
  link.href = url;
  link.download = file.name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 60_000);
}
