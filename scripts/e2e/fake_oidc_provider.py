"""A stand-in OpenID Connect provider for browser tests. Never use it for anything else.

It signs in one fixed person without asking, but is strict about what the web app must get
right: the redirect URI, PKCE (S256) and single-use codes.
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import json
import secrets
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)
CODES: dict[str, dict[str, str]] = {}
#: Roles of whoever signs in next. A test changes them with POST /test/roles?roles=a,b.
ROLES = ["org-admin"]


def handler(issuer: str, redirect_uris: list[str], audience: str) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def _json(self, status: int, body: Any) -> None:
            data = json.dumps(body).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(data)

        def _redirect(self, location: str) -> None:
            self.send_response(302)
            self.send_header("Location", location)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:
            url = urlparse(self.path)
            query = {k: v[0] for k, v in parse_qs(url.query).items()}
            if url.path == "/.well-known/openid-configuration":
                self._json(
                    200,
                    {
                        "issuer": issuer,
                        "authorization_endpoint": f"{issuer}/authorize",
                        "token_endpoint": f"{issuer}/token",
                        "jwks_uri": f"{issuer}/keys",
                        "end_session_endpoint": f"{issuer}/logout",
                    },
                )
            elif url.path == "/keys":
                key = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
                self._json(200, {"keys": [key | {"kid": "e2e", "use": "sig"}]})
            elif url.path == "/authorize":
                if query.get("redirect_uri") not in redirect_uris or query.get("code_challenge_method") != "S256":
                    self._json(400, {"error": "invalid_request"})
                    return
                code = secrets.token_urlsafe(24)
                CODES[code] = query
                self._redirect(f"{query['redirect_uri']}?{urlencode({'code': code, 'state': query['state']})}")
            elif url.path == "/logout":
                self._redirect(query.get("post_logout_redirect_uri", "/"))
            else:
                self._json(404, {})

        def do_OPTIONS(self) -> None:
            self.send_response(204)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Access-Control-Allow-Headers", "*")
            self.end_headers()

        def do_POST(self) -> None:
            url = urlparse(self.path)
            if url.path == "/test/roles":
                ROLES[:] = parse_qs(url.query)["roles"][0].split(",")
                self._json(200, {"roles": ROLES})
                return
            form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
            request = CODES.pop(form.get("code", ""), None)
            digest = hashlib.sha256(form.get("code_verifier", "").encode()).digest()
            challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")
            if request is None or request["code_challenge"] != challenge:
                self._json(400, {"error": "invalid_grant"})
                return
            now = int(time.time())
            common = {"iss": issuer, "sub": "e2e-user", "iat": now, "exp": now + 600}

            def sign(claims: dict[str, Any]) -> str:
                return jwt.encode(common | claims, KEY, algorithm="RS256", headers={"kid": "e2e"})

            self._json(
                200,
                {
                    "access_token": sign({"aud": audience, "tenant": "e2e", "roles": ROLES}),
                    "id_token": sign({"aud": request["client_id"], "nonce": request.get("nonce", ""), "roles": ROLES}),
                    "token_type": "Bearer",
                    "expires_in": 600,
                },
            )

        def log_message(self, *_: Any) -> None:
            pass

    return Handler


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=9200)
    parser.add_argument("--redirect-uri", action="append")
    parser.add_argument("--audience", default="workspace-api")
    args = parser.parse_args()
    issuer = f"http://127.0.0.1:{args.port}"
    ThreadingHTTPServer(
        ("127.0.0.1", args.port),
        handler(issuer, args.redirect_uri or ["http://127.0.0.1:4174/auth/callback"], args.audience),
    ).serve_forever()


if __name__ == "__main__":
    main()
