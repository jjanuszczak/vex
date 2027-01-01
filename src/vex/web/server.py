"""T02 web dashboard server: a browser client surface over the T01 hosted API.

Serves the static client and exposes the T01 operations over HTTP using the same
versioned commands and queries as the CLI workflows. Hosted data access and accepted
writes belong to T01; this server is a transport and view layer, not a second
implementation of authorization or acceptance rules. Feature availability follows
service capabilities.
"""

from __future__ import annotations

import json
import os
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

from vex.hosted.auth import AuthorizationError
from vex.hosted.case_queue import QUEUE_VIEWS, CaseFilters
from vex.hosted.contract import AccessDeniedResponse
from vex.hosted.service import HostedVaultService, RecordNotFound

STATIC_DIR = Path(__file__).parent / "static"


class WebApp:
    """Routes requests to per-vault hosted services; one service per vault root."""

    def __init__(self, services: dict[str, HostedVaultService]) -> None:
        self.services = services

    def service(self, vault_id: str) -> HostedVaultService:
        try:
            return self.services[vault_id]
        except KeyError:
            raise AuthorizationError() from None  # non-enumerating

    def handle(self, method: str, path: str, query: dict[str, list[str]],
               body: dict[str, Any] | None, token: str | None) -> tuple[int, Any]:
        """Route a request; map authorization and not-found failures to safe statuses."""
        try:
            return self._route(method, path, query, body, token)
        except AuthorizationError:
            return 403, AccessDeniedResponse()
        except RecordNotFound:
            return 404, {"contract_version": 1, "code": "record_not_found",
                         "message": "Record not found."}
        except WebError as exc:
            return exc.status, {"contract_version": 1, "code": exc.code, "message": exc.message}
        except Exception:
            # Unexpected internal failures stay safe: the traceback goes to the
            # operator log, the client gets a minimal 500 without internals.
            traceback.print_exc()
            return 500, {"contract_version": 1, "code": "internal_error",
                         "message": "Internal server error."}

    def _route(self, method: str, path: str, query: dict[str, list[str]],
               body: dict[str, Any] | None, token: str | None) -> tuple[int, Any]:
        if path == "/api/members":
            return 200, self.services[next(iter(self.services))].member_discovery(token) \
                if len(self.services) == 1 else self._multi_members(token)
        if path == "/api/records":
            vault_id = query.get("vault_id", [""])[0]
            cursor = query.get("cursor", [None])[0]
            limit = int(query.get("limit", ["50"])[0])
            return 200, self.service(vault_id).list_records(token, vault_id, cursor, limit)
        if path.startswith("/api/records/"):
            vault_id = query.get("vault_id", [""])[0]
            record_id = path.rsplit("/", 1)[1]
            return 200, self.service(vault_id).read_record(token, vault_id, record_id)
        if path == "/api/search":
            vault_id = query.get("vault_id", [""])[0]
            question = query.get("q", [""])[0]
            mode = query.get("mode", ["keyword"])[0]
            return 200, self.service(vault_id).search(
                token,
                vault_id,
                question,
                mode,
                source_kind=query.get("source_kind", [None])[0],
                provider=query.get("provider", [None])[0],
                connection_id=query.get("connection_id", [None])[0],
                object_id=query.get("object_id", [None])[0],
            )
        if path == "/api/cases":
            vault_id = query.get("vault_id", [""])[0]
            view = query.get("view", ["active"])[0]
            if view not in QUEUE_VIEWS:
                raise WebError(400, "invalid_record", "unknown case queue view")
            cursor = query.get("cursor", [None])[0]
            limit = int(query.get("limit", ["50"])[0])
            try:
                filters = CaseFilters(
                    account_id=query.get("account_id", [None])[0],
                    owner_id=query.get("owner_id", [None])[0],
                    queue_key=query.get("queue_key", [None])[0],
                    priority=query.get("priority", [None])[0],
                    statuses=query.get("status", []),
                    product_id=query.get("product_id", [None])[0],
                )
            except Exception:  # noqa: BLE001 - invalid filter values are a 400
                raise WebError(400, "invalid_record", "case filter values are invalid") from None
            return 200, self.service(vault_id).case_list(
                token, vault_id, view=view, filters=filters, cursor=cursor, limit=limit)
        if path.startswith("/api/cases/"):
            vault_id = query.get("vault_id", [""])[0]
            case_id = path.rsplit("/", 1)[1]
            return 200, self.service(vault_id).case_detail(token, vault_id, case_id)
        if path == "/api/case-commands" and method == "POST":
            if body is None:
                raise WebError(400, "invalid_record", "request body required")
            vault_id = body.get("vault_id")
            if vault_id not in self.services:
                raise AuthorizationError()
            return 200, self.services[vault_id].submit_case_command(token, body)
        if path == "/api/proposals":
            vault_id = query.get("vault_id", [""])[0]
            return 200, {"proposals": [p.model_dump(mode="json") for p in
                                       self.service(vault_id).list_proposals(token, vault_id)]}
        if path.endswith("/preview") and "/api/proposals/" in path:
            vault_id = query.get("vault_id", [""])[0]
            proposal_id = path.split("/api/proposals/", 1)[1].rsplit("/", 1)[0]
            return 200, self.service(vault_id).proposal_preview(token, vault_id, proposal_id)
        if path.startswith("/api/proposals/"):
            vault_id = query.get("vault_id", [""])[0]
            proposal_id = path.rsplit("/", 1)[1]
            return 200, self.service(vault_id).proposal_detail(token, vault_id, proposal_id)
        if path == "/api/commands" and method == "POST":
            return 200, self._submit(token, body)
        if path == "/api/decisions" and method == "POST":
            return 200, self._submit(token, body)
        if path.startswith("/api/operations/"):
            vault_id = query.get("vault_id", [""])[0]
            operation_id = path.rsplit("/", 1)[1]
            return 200, self.service(vault_id).poll_operation(token, vault_id, operation_id)
        if path == "/api/projection":
            vault_id = query.get("vault_id", [""])[0]
            return 200, self.service(vault_id).projection_status(token, vault_id)
        return 404, {"code": "not_found", "message": "Unknown endpoint."}

    def _multi_members(self, token: str) -> Any:
        # Discovery across every configured vault for the resolved principal.
        # Services may share one membership store, so the same grant can be
        # collected once per service; dedupe by vault_id, preserving order.
        from vex.hosted.contract import MemberDiscoveryResponse
        first = self.services[next(iter(self.services))]
        principal = first.member_discovery(token).principal
        vaults: dict[str, Any] = {}
        for service in self.services.values():
            for grant in service.membership.grants_for(principal.subject):
                vaults.setdefault(grant.vault_id, grant)
        return MemberDiscoveryResponse(principal=principal, vaults=list(vaults.values()))

    def _submit(self, token: str | None, body: dict[str, Any] | None) -> Any:
        if body is None:
            raise WebError(400, "invalid_record", "request body required")
        vault_id = body.get("vault_id")
        if vault_id not in self.services:
            raise AuthorizationError()
        return self.services[vault_id].submit_command(token, body)


class WebError(Exception):
    def __init__(self, status: int, code: str, message: str) -> None:
        self.status = status
        self.code = code
        self.message = message
        super().__init__(message)


def _serialize(response: Any) -> dict[str, Any]:
    if hasattr(response, "model_dump"):
        return response.model_dump(mode="json")
    if isinstance(response, list):
        return [item.model_dump(mode="json") if hasattr(item, "model_dump") else item
                for item in response]
    return response


def make_handler(app: WebApp) -> type[BaseHTTPRequestHandler]:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt: str, *args: Any) -> None:  # silence default logging
            pass

        def _send_static(self, path: Path, content_type: str) -> None:
            if not path.is_file():
                self._send(404, {"code": "not_found", "message": "Asset not found."})
                return
            data = path.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _send(self, status: int, payload: Any) -> None:
            data = json.dumps(_serialize(payload)).encode()
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _token(self) -> str | None:
            header = self.headers.get("Authorization", "")
            return header[7:] if header.startswith("Bearer ") else None

        def _diag(self) -> None:
            """Optional request observation for deployed sessions; off unless
            VEX_WEB_DIAG_LOG names a file. Logs method, path, and token presence
            only — never bodies, tokens, or record text."""
            log_path = os.environ.get("VEX_WEB_DIAG_LOG")
            if not log_path:
                return
            token = self._token()
            # Do not log query strings: they may contain source object IDs or
            # other sensitive search terms.
            request_path = urlparse(self.path).path
            try:
                with open(log_path, "a") as fh:
                    fh.write("%s %s token=%s\n" % (
                        self.command, request_path,
                        "yes:%d" % len(token) if token else "no"))
            except OSError:
                pass

        def do_GET(self) -> None:  # noqa: N802
            self._diag()
            parsed = urlparse(self.path)
            if parsed.path == "/":
                self._send_static(STATIC_DIR / "index.html", "text/html")
                return
            if parsed.path.startswith("/static/"):
                name = parsed.path[len("/static/"):]
                candidate = (STATIC_DIR / name).resolve()
                if candidate.is_dir() or not str(candidate).startswith(str(STATIC_DIR.resolve())):
                    candidate = STATIC_DIR / "index.html"
                content_type = "text/css" if candidate.suffix == ".css" else (
                    "application/javascript" if candidate.suffix == ".js" else "text/html")
                self._send_static(candidate, content_type)
                return
            try:
                status, payload = app.handle("GET", parsed.path, parse_qs(parsed.query),
                                             None, self._token())
                self._send(status, payload)
            except AuthorizationError:
                self._send(403, {"contract_version": 1, "code": "access_denied",
                                 "message": "Access denied."})
            except RecordNotFound:
                self._send(404, {"contract_version": 1, "code": "record_not_found",
                                 "message": "Record not found."})
            except WebError as exc:
                self._send(exc.status, {"contract_version": 1, "code": exc.code,
                                        "message": exc.message})

        def do_POST(self) -> None:  # noqa: N802
            self._diag()
            parsed = urlparse(self.path)
            length = int(self.headers.get("Content-Length", 0))
            raw = self.rfile.read(length) if length else b""
            try:
                body = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                self._send(400, {"contract_version": 1, "code": "invalid_record",
                                 "message": "request body is not valid JSON"})
                return
            try:
                status, payload = app.handle("POST", parsed.path, parse_qs(parsed.query),
                                             body, self._token())
                self._send(status, payload)
            except AuthorizationError:
                self._send(403, {"contract_version": 1, "code": "access_denied",
                                 "message": "Access denied."})
            except RecordNotFound:
                self._send(404, {"contract_version": 1, "code": "record_not_found",
                                 "message": "Record not found."})
            except WebError as exc:
                self._send(exc.status, {"contract_version": 1, "code": exc.code,
                                        "message": exc.message})

    return Handler


def serve(app: WebApp, host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    server = ThreadingHTTPServer((host, port), make_handler(app))
    return server


def default_github_transport(method: str, url: str, *, token: str | None = None):
    """Minimal urllib transport for the GitHub API used by the OAuth verifier."""
    import urllib.error
    import urllib.request

    request = urllib.request.Request(url, method=method)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body = json.loads(response.read().decode())
            return response.status, body
    except urllib.error.HTTPError as exc:
        try:
            body = json.loads(exc.read().decode())
        except Exception:  # noqa: BLE001
            body = {}
        return exc.code, body


__all__ = ["WebApp", "WebError", "default_github_transport", "make_handler", "serve"]