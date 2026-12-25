"""In-memory backend that follows a generated app's ``api/openapi.json`` (for end-to-end tests only).

It enforces the contract the generator writes next to the app (ADR-0014, ADR-0025): request
schemas, the version in ``If-Match``, paging and sorting, and, with ``--issuer``, a signed access
token whose roles include one of the operation's ``x-required-roles``. The app hiding a button is
never what stops a request here. Records live in memory; this is not a product backend.

Usage: ``python scripts/e2e/fake_data_api.py --contract path/to/api/openapi.json --port 4310``
"""

from __future__ import annotations

import argparse
import json
import uuid
from decimal import Decimal, InvalidOperation
from email import message_from_bytes
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

import jwt
from jsonschema import Draft202012Validator

MAX_BODY = 1024 * 1024
AUDIENCE = "generated-app-api"


class Refused(Exception):
    def __init__(self, status: int, detail: Any) -> None:
        super().__init__(str(detail))
        self.status, self.detail = status, detail


def sort_key(value: Any) -> tuple[int, Any]:
    if value is None:
        return (2, "")
    try:
        return (0, Decimal(str(value)))
    except InvalidOperation:
        return (1, str(value))


class Handler(BaseHTTPRequestHandler):
    contract: dict[str, Any]
    issuer: str | None
    keys: jwt.PyJWKClient | None
    records: dict[str, dict[str, dict[str, Any]]]
    files: dict[str, bytes]

    def log_message(self, format: str, *args: Any) -> None:
        print(f"{self.command} {self.path} -> {format % args}", flush=True)

    def _send(self, status: int, payload: object | None = None, raw: bytes | None = None) -> None:
        body = raw if raw is not None else b"" if payload is None else json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, PUT, DELETE, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Accept, Authorization, Content-Type, If-Match")
        self.send_header("Content-Type", "application/json" if raw is None else "application/octet-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _authorize(self, operation: dict[str, Any]) -> None:
        needed = operation.get("x-required-roles")
        if self.keys is None:
            if needed is not None:
                raise Refused(500, "This contract has access rules; start the server with --issuer.")
            return
        token = (self.headers.get("Authorization") or "").removeprefix("Bearer ")
        try:
            key = self.keys.get_signing_key_from_jwt(token)
            claims = jwt.decode(token, key, algorithms=["RS256"], audience=AUDIENCE, issuer=self.issuer)
        except jwt.PyJWTError as error:
            raise Refused(401, "Not signed in") from error
        if needed is not None and not set(needed) & set(claims.get("roles", [])):
            raise Refused(403, "None of your roles allows this")

    def _body(self) -> bytes:
        length = int(self.headers.get("Content-Length") or 0)
        if length > MAX_BODY:
            raise Refused(413, "The body is too large.")
        return self.rfile.read(length)

    def _values(self, operation: dict[str, Any]) -> dict[str, Any]:
        try:
            values = json.loads(self._body())
        except ValueError as error:
            raise Refused(400, "The body is not JSON.") from error
        schema = operation["requestBody"]["content"]["application/json"]["schema"]
        validator = Draft202012Validator(schema | {"components": self.contract["components"]})
        problems = [e.message for e in validator.iter_errors(values)]
        if problems:
            raise Refused(422, problems)
        out: dict[str, Any] = values
        return out

    def _current(self, collection: str, record_id: str, *, check_version: bool) -> dict[str, Any]:
        record = self.records.get(collection, {}).get(record_id)
        if record is None:
            raise Refused(404, "Not found")
        if check_version and self.headers.get("If-Match") != f'"{record["_version"]}"':
            raise Refused(412, "Someone else changed the record")
        return record

    def _list(self, collection: str, query: dict[str, str]) -> dict[str, Any]:
        items = list(self.records.get(collection, {}).values())
        if needle := query.get("q", "").lower():
            items = [r for r in items if any(needle in str(v).lower() for v in r.values())]
        if sort := query.get("sort"):
            items.sort(key=lambda r: sort_key(r.get(sort.removeprefix("-"))), reverse=sort.startswith("-"))
        start, limit = int(query.get("cursor", 0)), min(int(query.get("limit", 25)), 100)
        end = start + limit
        return {"items": items[start:end], "next_cursor": str(end) if end < len(items) else None}

    def _upload(self) -> dict[str, Any]:
        head = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
        for part in message_from_bytes(head + self._body()).walk():
            name = part.get_filename()
            if name is not None:
                data = part.get_payload(decode=True)
                assert isinstance(data, bytes)
                file_id = str(uuid.uuid4())
                self.files[file_id] = data
                return {"id": file_id, "name": name, "size": len(data), "type": part.get_content_type()}
        raise Refused(422, "No file")

    def _handle(self) -> None:
        url = urlsplit(self.path)
        parts = [unquote(p) for p in url.path.strip("/").split("/")]
        collection, record_id = parts[0], parts[1] if len(parts) == 2 else ""
        path = f"/{collection}/{{id}}" if record_id else f"/{collection}"
        operation = self.contract["paths"].get(path, {}).get(self.command.lower())
        if operation is None or len(parts) > 2:
            raise Refused(404, "Not found")
        self._authorize(operation)
        if collection == "_files":
            if self.command == "POST":
                return self._send(201, self._upload())
            if record_id not in self.files:
                raise Refused(404, "Not found")
            return self._send(200, raw=self.files[record_id])
        if self.command == "GET" and not record_id:
            return self._send(200, self._list(collection, {k: v[0] for k, v in parse_qs(url.query).items()}))
        if self.command == "GET":
            return self._send(200, self._current(collection, record_id, check_version=False))
        if self.command == "DELETE":
            self._current(collection, record_id, check_version=True)
            del self.records[collection][record_id]
            return self._send(204)
        version = 1
        if self.command == "PUT":
            version = self._current(collection, record_id, check_version=True)["_version"] + 1
        record = self._values(operation) | {"id": record_id or str(uuid.uuid4()), "_version": version}
        self.records.setdefault(collection, {})[record["id"]] = record
        self._send(200 if record_id else 201, record)

    def _answer(self) -> None:
        try:
            self._handle()
        except Refused as refused:
            self._send(refused.status, {"detail": refused.detail})

    do_GET = do_POST = do_PUT = do_DELETE = _answer

    def do_OPTIONS(self) -> None:
        self._send(204)


def main() -> None:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--contract", type=Path, required=True)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4310)
    parser.add_argument("--issuer", help="OpenID Connect issuer whose access tokens are required")
    args = parser.parse_args()
    Handler.contract = json.loads(args.contract.read_text(encoding="utf-8"))
    Handler.issuer = args.issuer
    Handler.keys = jwt.PyJWKClient(f"{args.issuer}/keys") if args.issuer else None
    Handler.records, Handler.files = {}, {}
    print(f"Serving {sorted(Handler.contract['paths'])} on http://{args.host}:{args.port}", flush=True)
    ThreadingHTTPServer((args.host, args.port), Handler).serve_forever()


if __name__ == "__main__":
    main()
