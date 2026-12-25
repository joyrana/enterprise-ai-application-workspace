import document from "../../../api/application-spec.schema.json";

export type Json = null | boolean | number | string | Json[] | { [key: string]: Json };
export type JsonObject = { [key: string]: Json };

/** The parts of JSON Schema that the specification uses. */
export interface Schema {
  $ref?: string;
  anyOf?: Schema[];
  type?: string;
  enum?: string[];
  const?: string;
  default?: Json;
  properties?: Record<string, Schema>;
  required?: string[];
  items?: Schema;
  minItems?: number;
  maxLength?: number;
  pattern?: string;
}

const root = document as unknown as Schema & { $defs: Record<string, Schema> };

/** Follows references and drops "or null": an empty control means null. */
export function resolve(schema: Schema): Schema {
  if (schema.$ref) {
    const target = root.$defs[schema.$ref.replace("#/$defs/", "")];
    if (!target) throw new Error(`Unknown schema ${schema.$ref}`);
    return resolve(target);
  }
  const options = schema.anyOf?.filter((s) => s.type !== "null");
  if (options?.length === 1 && options[0]) return resolve(options[0]);
  return schema;
}

export function propertyOf(name: string): Schema {
  const found = root.properties?.[name];
  if (!found) throw new Error(`The specification has no section ${name}`);
  return resolve(found);
}

/** Set by the server or by this editor, never typed. */
export const BOOKKEEPING = new Set(["provenance", "revision", "confirmed_by", "status"]);

export function isFact(schema: Schema): boolean {
  return schema.properties !== undefined && "value" in schema.properties && "status" in schema.properties;
}

/** A value that people accept or confirm as a whole: a collection item or a single fact. */
export function isTracked(value: Json | undefined): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value) && "status" in value;
}

export function isObject(value: Json | undefined): value is JsonObject {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

const WORDS: Record<string, string> = {
  id: "identifier",
  ids: "",
  enum: "allowed",
  nonfunctional: "quality",
  org: "organization",
};

/** "reference_entity_id" -> "Reference entity" */
export function label(name: string): string {
  const parts = name.split("_");
  const words = parts.length > 1 && parts.at(-1) === "id" ? parts.slice(0, -1) : parts;
  const text = words
    .map((w) => WORDS[w] ?? w)
    .filter(Boolean)
    .join(" ");
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/** Fields that only make sense for one type of data field; the server refuses them on others. */
const ONLY_FOR_TYPE: Record<string, string> = { enum_values: "enum", reference_entity_id: "reference" };

export function applies(name: string, item: JsonObject): boolean {
  const type = ONLY_FOR_TYPE[name];
  return type === undefined || !("type" in item) || item.type === type;
}

/** Changes one property, and clears what no longer applies. */
export function withProperty(item: JsonObject, name: string, value: Json): JsonObject {
  const next = { ...item, [name]: value };
  for (const other of Object.keys(ONLY_FOR_TYPE)) {
    if (other in next && !applies(other, next)) next[other] = Array.isArray(next[other]) ? [] : null;
  }
  return next;
}

/** What people call an item: its name, title or text, or its identifier. */
export function titleOf(item: JsonObject): string {
  if ("role_id" in item && "resource" in item) {
    return item.role_id || item.resource ? `${item.role_id || "?"}: ${item.resource || "?"}` : "Untitled";
  }
  for (const key of ["name", "title", "label", "statement", "summary", "question", "category", "resource", "id"]) {
    const value = item[key];
    if (typeof value === "string" && value) return value;
  }
  return "Untitled";
}

export function toIdentifier(text: string): string {
  return text
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^[^a-z]+/, "")
    .slice(0, 64);
}

const USER = { source: "user" };

/** A new item with everything the schema requires; empty where a person has to fill it in. */
export function blank(schema: Schema): JsonObject {
  const out: JsonObject = {};
  for (const [name, property] of Object.entries(schema.properties ?? {})) {
    if (name === "provenance") out[name] = USER;
    else if (name === "status") out[name] = "proposed";
    else if (!schema.required?.includes(name)) continue;
    else {
      const p = resolve(property);
      out[name] = p.type === "array" ? [] : p.type === "boolean" ? false : (p.enum?.[0] ?? "");
    }
  }
  return out;
}

/** After an edit: the change is the person's, and has to be confirmed (again). */
export function edited(item: JsonObject): JsonObject {
  return isTracked(item) ? { ...item, status: "proposed", confirmed_by: null, provenance: USER } : item;
}

export function editedFact(value: Json): JsonObject {
  return value === null
    ? { value: null, status: "unknown", provenance: null, confirmed_by: null }
    : { value, status: "proposed", provenance: USER, confirmed_by: null };
}

/** The server replaces `confirmed_by` with whoever saves. */
export function withConfirmation(item: JsonObject, confirmed: boolean): JsonObject {
  return { ...item, status: confirmed ? "confirmed" : "proposed", confirmed_by: confirmed ? "whoever-saves" : null };
}

const COLLECTIONS: Record<string, string[]> = {
  role: ["roles"],
  persona: ["personas"],
  entity: ["entities"],
  reference_entity: ["entities"],
  target_entity: ["entities"],
  screen: ["screens"],
  requirement: ["functional_requirements"],
};

/** Fields that name other parts of the specification, and what they can name. */
export function choicesFor(name: string, spec: JsonObject): { value: string; text: string }[] | null {
  const base = /^(.+)_ids?$/.exec(name)?.[1];
  if (name === "resource") {
    // Generated apps can enforce access rules for one entity or screen (ADR-0025).
    return items(spec, ["entities", "screens"]);
  }
  if (!base) return null;
  if (base === "related" || base === "from" || base === "to") {
    return items(
      spec,
      Object.keys(spec).filter((key) => Array.isArray(spec[key])),
    );
  }
  return COLLECTIONS[base] ? items(spec, COLLECTIONS[base]) : null;
}

function items(spec: JsonObject, collections: string[]) {
  return collections.flatMap((collection) =>
    ((spec[collection] ?? []) as Json[])
      .filter(isObject)
      .filter((item) => typeof item.id === "string" && item.id)
      .map((item) => ({ value: String(item.id), text: titleOf(item) })),
  );
}

/** Sections in the order people think about them, not the order of the schema. */
export const SECTIONS = [
  "metadata",
  "objective",
  "domain",
  "personas",
  "roles",
  "journeys",
  "functional_requirements",
  "nonfunctional_requirements",
  "acceptance_criteria",
  "business_rules",
  "entities",
  "authorization",
  "integrations",
  "screens",
  "navigation",
  "framework",
  "design_system",
  "accessibility",
  "responsive",
  "security",
  "org_constraints",
  "assumptions",
  "open_questions",
  "decisions",
  "artifact_dependencies",
] as const;
export type Section = (typeof SECTIONS)[number];

const SECTION_LABELS: Partial<Record<Section, string>> = {
  metadata: "Name and description",
  authorization: "Access rules",
  entities: "Data entities",
  artifact_dependencies: "Dependencies",
};

export function sectionLabel(section: Section): string {
  return SECTION_LABELS[section] ?? label(section);
}

/** Every section of the schema has a place in the editor (tested). */
export function schemaSections(): string[] {
  return Object.keys(root.properties ?? {}).filter((name) => name !== "schema_version");
}
