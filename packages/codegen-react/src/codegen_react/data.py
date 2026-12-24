"""Data, access and sign-in files of generated apps, shared by the React and Angular generators.

Records are read and written through a ``Store`` interface with two implementations: one that
keeps them in the browser, for a preview without a server, and one that talks HTTP to a backend.
``api/openapi.json`` is that backend's contract, including the roles each operation needs.
Entity, field and role names only ever appear as string literals; TypeScript identifiers are
derived from validated ids.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping, Sequence
from importlib import resources
from typing import Any, Literal

from appspec import ApplicationSpec
from appspec.model import DataEntity, FieldType
from design_system import AccessModel, UiIssue

from .jsx import literal

ValueKind = Literal["string", "number", "money", "boolean", "datetime", "file", "reference"]

_KIND: dict[FieldType, ValueKind] = {
    FieldType.INTEGER: "number",
    FieldType.DECIMAL: "number",
    FieldType.MONEY: "money",
    FieldType.BOOLEAN: "boolean",
    FieldType.DATETIME: "datetime",
    FieldType.FILE: "file",
    FieldType.REFERENCE: "reference",
}
_TS: dict[str, str] = {"number": "number", "boolean": "boolean", "file": "FileRef"}

#: Names an entity's interface must not take: they are used in the same file.
_TAKEN = {"Entity", "EntityName", "FileRef", "Store", "FileStore", "Values", "Kind", "Record", "Map", "Date", "File"}

#: Exact decimal text. The same pattern is in the API contract and in the money inputs.
MONEY_PATTERN = r"-?\d+(\.\d+)?"


def value_kind(field_type: FieldType) -> ValueKind:
    return _KIND.get(field_type, "string")


def type_name(entity_id: str) -> str:
    name = "".join(p[:1].upper() + p[1:] for p in re.split(r"[^a-zA-Z0-9]+", entity_id) if p)
    return f"{name}Record" if name in _TAKEN or not name[:1].isalpha() else name


def shared(name: str) -> str:
    """A TypeScript file that is the same in every generated app."""
    return resources.files(__package__).joinpath("shared", name).read_text(encoding="utf-8")


def reserved_field_issues(spec: ApplicationSpec) -> list[UiIssue]:
    return [
        UiIssue(
            path=f"/entities/{i}/fields/{j}/name",
            code="reserved-field-name",
            severity="error",
            message=f"'{entity.id}' has a field called 'id'. Every record already has one; rename the field.",
        )
        for i, entity in enumerate(spec.entities)
        for j, field in enumerate(entity.fields)
        if field.name == "id"
    ]


def access_ts(spec: ApplicationSpec, access: AccessModel, screens: Mapping[str, Sequence[tuple[str, str]]]) -> str:
    roles = "".join(f"\n  {{ id: {literal(r.id)}, name: {literal(r.name)} }}," for r in spec.roles)
    rules = "".join(
        f"\n  {literal(resource)}: {{"
        + "".join(f"\n    {action}: {json.dumps(granted[action])}," for action in sorted(granted))
        + ("\n  }," if granted else "},")
        for resource, granted in sorted(access.rules.items())
    )
    needs = "".join(f"\n  {literal(route)}: {json.dumps(list(n))}," for route, n in sorted(screens.items()) if n)
    return f"""
export type Action = "create" | "read" | "update" | "delete";
export type Roles = readonly string[];

/** The roles in the specification. */
export const ROLES: readonly {{ id: string; name: string }}[] = [{roles}{chr(10) if roles else ""}];

/**
 * Who may do what, from the specification's access rules. A resource that is not listed here is
 * open to everyone who is signed in. These checks decide what the app shows; the backend must make
 * the same decision for every request (see x-required-roles in api/openapi.json).
 */
export const RULES: Readonly<Record<string, Partial<Record<Action, Roles>>>> = {{{rules}{chr(10) if rules else ""}}};

/** Screens with restricted access: any one of the permissions opens the screen. */
const SCREENS: Readonly<Record<string, readonly (readonly [string, Action])[]>> = {{{needs}{chr(10) if needs else ""}}};

export function can(roles: Roles, resource: string, action: Action): boolean {{
  const rule = RULES[resource];
  return !rule || (rule[action] ?? []).some((role) => roles.includes(role));
}}

export function canOpen(roles: Roles, path: string): boolean {{
  const needs = SCREENS[path];
  return !needs || needs.some(([resource, action]) => can(roles, resource, action));
}}
"""


def access_test_ts(spec: ApplicationSpec, access: AccessModel, module: str) -> str:
    """The whole access table, spelled out, so a later edit that opens something up fails a test."""
    rows = []
    for entity in spec.entities:
        for action in ("create", "read", "update", "delete"):
            allowed = access.roles(entity.id, action)
            for role in [*(r.id for r in spec.roles), None]:
                expected = allowed is None or role in allowed
                rows.append(f"  [{literal(role) if role else 'null'}, {literal(entity.id)}, {literal(action)}, "
                            f"{'true' if expected else 'false'}],\n")  # fmt: skip
    return f"""// The access table from the specification. Run with `npm test`.
import assert from "node:assert/strict";
import {{ test }} from "node:test";
import {{ can, type Action }} from "{module}";

const TABLE: [role: string | null, resource: string, action: Action, allowed: boolean][] = [
{"".join(rows)}];

test("every role can do exactly what the specification says", () => {{
  for (const [role, resource, action, allowed] of TABLE) {{
    assert.equal(can(role ? [role] : [], resource, action), allowed, `${{role}}: ${{action}} ${{resource}}`);
  }}
}});
"""


def entities_ts(spec: ApplicationSpec) -> str:
    lines = [
        'import { currentConfig, authHeaders } from "../session";',
        'import { compareDecimals, formatDecimal, normalizeDecimal } from "./decimal";',
        "import {",
        "  createHttpFiles,",
        "  createHttpStore,",
        "  createLocalFiles,",
        "  createLocalStore,",
        "  type Entity,",
        "  type FileRef,",
        "  type FileStore,",
        "  type Store,",
        "  type Values,",
        '} from "./store";',
        "",
    ]
    for entity in spec.entities:
        lines.append(f"/** Generated from entity {literal(entity.id)}. */")
        lines.append(f"export interface {type_name(entity.id)} extends Entity {{")
        for field in entity.fields:
            kind = value_kind(field.type)
            note = "  /** Exact decimal text, never a floating-point number. */\n" if kind == "money" else ""
            lines.append(
                f"{note}  {literal(field.name)}: {_TS.get(kind, 'string')}{'' if field.required else ' | null'};"
            )
        lines += ["}", ""]
    kinds = "".join(
        f"\n  {literal(e.id)}: {{ "
        + ", ".join(f"{literal(f.name)}: {literal(value_kind(f.type))}" for f in e.fields)
        + (" }," if e.fields else "},")
        for e in spec.entities
    )
    names = " | ".join(literal(e.id) for e in spec.entities) or "never"
    lines += [
        f"export type EntityName = {names};",
        'type Kind = "string" | "number" | "money" | "boolean" | "datetime" | "file" | "reference";',
        "",
        f"const FIELDS: Record<EntityName, Record<string, Kind>> = {{{kinds}{chr(10) if kinds else ''}}};",
        shared("records.ts").rstrip("\n"),
        "",
    ]
    return "\n".join(lines)


_OPENAPI_TYPE: dict[FieldType, dict[str, Any]] = {
    FieldType.INTEGER: {"type": "integer"},
    FieldType.DECIMAL: {"type": "number"},
    FieldType.MONEY: {"type": "string", "pattern": f"^{MONEY_PATTERN}$", "description": "Exact decimal text."},
    FieldType.BOOLEAN: {"type": "boolean"},
    FieldType.DATE: {"type": "string", "format": "date"},
    FieldType.DATETIME: {"type": "string", "format": "date-time"},
    FieldType.FILE: {"$ref": "#/components/schemas/_FileRef"},
}
_FILE_REF: dict[str, Any] = {
    "type": "object",
    "title": "A stored file",
    "properties": {
        "id": {"type": "string"},
        "name": {"type": "string"},
        "size": {"type": "integer"},
        "type": {"type": "string"},
    },
    "required": ["id", "name", "size", "type"],
    "additionalProperties": False,
}


def _schemas(entity: DataEntity) -> tuple[dict[str, Any], dict[str, Any]]:
    """(what the server returns, what a client sends)"""
    properties: dict[str, Any] = {}
    for field in entity.fields:
        prop = dict(_OPENAPI_TYPE.get(field.type, {"type": "string"}))
        if field.type is FieldType.ENUM and field.enum_values:
            prop["enum"] = list(field.enum_values)
        if field.type is FieldType.REFERENCE and field.reference_entity_id:
            prop["description"] = f"Id of a {field.reference_entity_id} record."
        if field.description:
            prop["description"] = field.description
        if not field.required:
            prop = {"anyOf": [prop, {"type": "null"}]}
        properties[field.name] = prop
    required = [f.name for f in entity.fields if f.required]
    write = {
        "type": "object",
        "title": f"{entity.name} to save",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }
    read = write | {
        "title": entity.name,
        "properties": {"id": {"type": "string"}, "_version": {"type": "integer", "minimum": 1}} | properties,
        "required": ["id", "_version", *required],
    }
    return read, write


def _json(schema: dict[str, Any]) -> dict[str, Any]:
    return {"content": {"application/json": {"schema": schema}}}


def _query(name: str, description: str, schema: dict[str, Any] | None = None) -> dict[str, Any]:
    return {"name": name, "in": "query", "description": description, "schema": schema or {"type": "string"}}


def openapi_json(spec: ApplicationSpec, access: AccessModel, generator: str, spec_revision: int | None) -> str:
    paths: dict[str, Any] = {}
    schemas: dict[str, Any] = {}
    id_param = {"name": "id", "in": "path", "required": True, "schema": {"type": "string"}}
    if_match = {
        "name": "If-Match",
        "in": "header",
        "required": True,
        "description": 'The _version the client read, in quotes: "3". Refuse with 412 if the record has moved on.',
        "schema": {"type": "string"},
    }

    def operation(entity: DataEntity, action: str, **rest: Any) -> dict[str, Any]:
        roles = access.roles(entity.id, action)
        out: dict[str, Any] = rest
        out["responses"] = rest["responses"] | {"401": {"description": "Not signed in"}}
        if roles is not None:
            out["x-required-roles"] = roles
            out["responses"]["403"] = {"description": "None of the caller's roles allows this"}
        return out

    for entity in spec.entities:
        name = type_name(entity.id)
        schemas[name], schemas[f"{name}Input"] = _schemas(entity)
        record = _json({"$ref": f"#/components/schemas/{name}"})
        body = {"required": True, **_json({"$ref": f"#/components/schemas/{name}Input"})}
        invalid = {"422": {"description": "The values break a rule of the schema"}}
        missing = {"404": {"description": "Not found"}}
        stale = {"412": {"description": "Someone else changed the record"}}
        page = {
            "type": "object",
            "properties": {
                "items": {"type": "array", "items": {"$ref": f"#/components/schemas/{name}"}},
                "next_cursor": {"type": ["string", "null"]},
            },
            "required": ["items", "next_cursor"],
        }
        sortable = [f.name for f in entity.fields if f.type not in (FieldType.FILE, FieldType.REFERENCE)]
        paths[f"/{entity.id}"] = {
            "get": operation(
                entity,
                "read",
                operationId=f"list{name}",
                summary=f"List {entity.name} records, one page at a time",
                parameters=[
                    _query("q", "Text to look for in any field."),
                    _query(
                        "sort",
                        "Field to sort by; a leading '-' reverses the order.",
                        {"type": "string", "enum": [f"{sign}{f}" for f in sortable for sign in ("", "-")]}
                        if sortable
                        else None,
                    ),
                    _query("cursor", "next_cursor of the previous page."),
                    _query("limit", "Page size.", {"type": "integer", "minimum": 1, "maximum": 100, "default": 25}),
                ],
                responses={"200": {"description": "OK", **_json(page)}},
            ),
            "post": operation(
                entity,
                "create",
                operationId=f"create{name}",
                summary=f"Create a {entity.name} record",
                requestBody=body,
                responses={"201": {"description": "Created", **record}} | invalid,
            ),
        }
        paths[f"/{entity.id}/{{id}}"] = {
            "get": operation(
                entity,
                "read",
                operationId=f"get{name}",
                summary=f"Get one {entity.name} record",
                parameters=[id_param],
                responses={"200": {"description": "OK", **record}} | missing,
            ),
            "put": operation(
                entity,
                "update",
                operationId=f"update{name}",
                summary=f"Replace a {entity.name} record",
                parameters=[id_param, if_match],
                requestBody=body,
                responses={"200": {"description": "OK", **record}} | missing | stale | invalid,
            ),
            "delete": operation(
                entity,
                "delete",
                operationId=f"delete{name}",
                summary=f"Delete a {entity.name} record",
                parameters=[id_param, if_match],
                responses={"204": {"description": "Deleted"}} | missing | stale,
            ),
        }
    if any(f.type is FieldType.FILE for e in spec.entities for f in e.fields):
        schemas["_FileRef"] = _FILE_REF
        signed_in = {"401": {"description": "Not signed in"}}
        paths["/_files"] = {
            "post": {
                "operationId": "uploadFile",
                "summary": "Store a file. Limit its size, check its type and scan it before anyone can download it.",
                "requestBody": {
                    "required": True,
                    "content": {
                        "multipart/form-data": {
                            "schema": {
                                "type": "object",
                                "properties": {"file": {"type": "string", "format": "binary"}},
                                "required": ["file"],
                            }
                        }
                    },
                },
                "responses": {
                    "201": {"description": "Stored", **_json({"$ref": "#/components/schemas/_FileRef"})},
                    "413": {"description": "Too large"},
                }
                | signed_in,
            }
        }
        paths["/_files/{id}"] = {
            "get": {
                "operationId": "downloadFile",
                "summary": "Download a file. Allow it only to someone who may read a record that refers to it.",
                "parameters": [id_param],
                "responses": {
                    "200": {
                        "description": "OK",
                        "content": {"application/octet-stream": {"schema": {"type": "string", "format": "binary"}}},
                    },
                    "403": {"description": "The caller may not read a record that refers to the file"},
                    "404": {"description": "Not found"},
                }
                | signed_in,
            }
        }
    document = {
        "openapi": "3.1.0",
        "info": {
            "title": f"{spec.metadata.name} data API",
            "version": f"r{spec_revision}" if spec_revision is not None else "unsaved",
            "description": f"What the backend of the generated app ({generator}) must provide. Derived from the "
            "specification's data entities and access rules. x-required-roles lists the roles of which the caller "
            "needs one; the backend must check it on every request, because hiding a button protects nothing.",
        },
        "security": [{"signIn": []}],
        "paths": paths,
        "components": {
            "schemas": schemas,
            "securitySchemes": {"signIn": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}},
        },
    }
    return json.dumps(document, indent=2, sort_keys=True) + "\n"
