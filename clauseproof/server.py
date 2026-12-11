"""HTTP server & REST API for ClauseProof with pure in-process `dispatch_request(...)`."""

from __future__ import annotations

import base64
import json
import os
import urllib.parse
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .billing import (
    cancel_or_pause_subscription,
    create_paddle_checkout,
    ensure_default_subscription,
    handle_paddle_webhook,
    render_renewal_notice_preview,
)
from .claude_responder import DEFAULT_CLAUDE_MODEL
from .exporters import (
    export_executive_summary_pdf,
    export_questionnaire_docx,
    export_questionnaire_xlsx,
)
from .geo import DEFAULT_DOMAIN, build_llms_txt, build_robots_txt, build_sitemap_xml
from .ingest import ingest_library_file
from .models import DEFAULT_REVIEW_CYCLE_DAYS
from .questionnaire_parser import ParsedQuestionnaire, parse_pasted_questions, parse_questionnaire_upload
from .readiness_checker import analyze_questionnaire_readiness
from .ssr_pages import (
    render_homepage,
    render_pricing_or_billing_page,
    render_vs_loopio_page,
)
from .storage import ClauseProofStore

STATIC_DIR = Path(__file__).parent / "static"


def _json_resp(status: int, data: Any) -> tuple[int, dict[str, str], bytes]:
    raw = json.dumps(data, indent=2).encode("utf-8")
    return (
        status,
        {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"},
        raw,
    )


def _text_resp(
    status: int,
    body: str,
    content_type: str,
    filename: str | None = None,
) -> tuple[int, dict[str, str], bytes]:
    headers = {"Content-Type": content_type}
    if filename:
        headers["Content-Disposition"] = f'attachment; filename="{filename}"'
    return status, headers, body.encode("utf-8")


def _bytes_resp(
    status: int,
    raw: bytes,
    content_type: str,
    filename: str,
) -> tuple[int, dict[str, str], bytes]:
    return (
        status,
        {
            "Content-Type": content_type,
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
        raw,
    )


def _safe_slug(name: str) -> str:
    clean = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in (name or "questionnaire"))
    return clean.strip("_")[:48] or "questionnaire"


def dispatch_request(
    method: str,
    raw_path: str,
    body_bytes: bytes,
    store: ClauseProofStore,
    headers: dict[str, str] | None = None,
) -> tuple[int, dict[str, str], bytes]:
    parsed = urllib.parse.urlparse(raw_path)
    path = parsed.path.rstrip("/") or "/"
    query = urllib.parse.parse_qs(parsed.query)
    parts = [p for p in path.split("/") if p]
    method_upper = method.upper()
    hdrs = {k.lower(): v for k, v in (headers or {}).items()}
    domain = os.environ.get("CLAUSEPROOF_BASE_URL", DEFAULT_DOMAIN).rstrip("/")

    try:
        if method_upper == "GET":
            if path == "/":
                return _text_resp(HTTPStatus.OK, render_homepage(domain), "text/html; charset=utf-8")
            if path == "/vs-loopio":
                return _text_resp(HTTPStatus.OK, render_vs_loopio_page(domain), "text/html; charset=utf-8")
            if path in ("/pricing", "/billing"):
                sub = ensure_default_subscription(store)
                ren = render_renewal_notice_preview(store, domain)
                page = render_pricing_or_billing_page(
                    sub, ren, mode="billing" if path == "/billing" else "pricing"
                )
                return _text_resp(HTTPStatus.OK, page, "text/html; charset=utf-8")
            if path in ("/workbench", "/app"):
                html = (STATIC_DIR / "workbench.html").read_text(encoding="utf-8")
                return _text_resp(HTTPStatus.OK, html, "text/html; charset=utf-8")
            if path == "/static/styles.css":
                css = (STATIC_DIR / "styles.css").read_text(encoding="utf-8")
                return _text_resp(HTTPStatus.OK, css, "text/css; charset=utf-8")
            if path == "/static/app.js":
                js = (STATIC_DIR / "app.js").read_text(encoding="utf-8")
                return _text_resp(HTTPStatus.OK, js, "application/javascript; charset=utf-8")

            # GEO / SEO files
            if path == "/robots.txt":
                return _text_resp(HTTPStatus.OK, build_robots_txt(domain), "text/plain; charset=utf-8")
            if path == "/sitemap.xml":
                return _text_resp(HTTPStatus.OK, build_sitemap_xml(domain), "application/xml; charset=utf-8")
            if path == "/llms.txt":
                return _text_resp(HTTPStatus.OK, build_llms_txt(domain), "text/plain; charset=utf-8")

            # API GET routes
            if path == "/api/health":
                return _json_resp(
                    HTTPStatus.OK,
                    {
                        "ok": True,
                        "product": "ClauseProof",
                        "claude_api_configured": bool(os.environ.get("ANTHROPIC_API_KEY", "").strip()),
                        "claude_model": DEFAULT_CLAUDE_MODEL,
                        "fts5_enabled": store._has_fts5,
                        "db_path": str(store.db_path),
                    },
                )
            if path == "/api/usage":
                return _json_resp(HTTPStatus.OK, store.get_usage_summary())
            if path == "/api/library":
                return _json_resp(HTTPStatus.OK, {"documents": store.list_documents()})
            if len(parts) == 3 and parts[:2] == ["api", "library"]:
                return _json_resp(HTTPStatus.OK, {"document": store.get_document(parts[2])})
            if path == "/api/questionnaires":
                return _json_resp(HTTPStatus.OK, {"questionnaires": store.list_questionnaires()})
            if len(parts) == 3 and parts[:2] == ["api", "questionnaires"]:
                return _json_resp(HTTPStatus.OK, store.get_questionnaire(parts[2]))
            if len(parts) == 4 and parts[:2] == ["api", "questionnaires"] and parts[3] == "export":
                qnr = store.get_questionnaire(parts[2], include_raw_b64=True)
                fmt = (query.get("format", ["xlsx"])[0] or "xlsx").lower()
                slug = _safe_slug(qnr.get("title", "questionnaire"))
                if fmt == "docx":
                    raw_out = export_questionnaire_docx(qnr)
                    return _bytes_resp(
                        HTTPStatus.OK,
                        raw_out,
                        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                        f"clauseproof_{slug}.docx",
                    )
                if fmt == "pdf":
                    raw_out = export_executive_summary_pdf(qnr)
                    return _bytes_resp(
                        HTTPStatus.OK,
                        raw_out,
                        "application/pdf",
                        f"clauseproof_{slug}_executive_summary.pdf",
                    )
                raw_out = export_questionnaire_xlsx(qnr)
                return _bytes_resp(
                    HTTPStatus.OK,
                    raw_out,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    f"clauseproof_{slug}.xlsx",
                )

            if path == "/api/billing/status":
                return _json_resp(HTTPStatus.OK, ensure_default_subscription(store))
            if path == "/api/billing/renewal-notice-preview":
                return _json_resp(HTTPStatus.OK, render_renewal_notice_preview(store, domain))

            return _json_resp(HTTPStatus.NOT_FOUND, {"error": f"Route not found: {path}"})

        if method_upper == "DELETE":
            if len(parts) == 3 and parts[:2] == ["api", "library"]:
                store.delete_document(parts[2])
                return _json_resp(HTTPStatus.OK, {"deleted": parts[2]})
            return _json_resp(HTTPStatus.NOT_FOUND, {"error": f"Route not found: {path}"})

        if len(body_bytes) > 25 * 1024 * 1024:
            raise ValueError("Payload exceeds 25MB upload limit.")

        if method_upper == "POST" and path == "/api/billing/paddle/webhook":
            sig = hdrs.get("paddle-signature", "")
            res = handle_paddle_webhook(store, body_bytes, sig)
            return _json_resp(HTTPStatus.OK, res)

        body: dict[str, Any] = json.loads(body_bytes.decode("utf-8")) if body_bytes.strip() else {}

        if method_upper == "POST":
            if path == "/api/readiness/check":
                raw_bytes = b""
                if body.get("file_b64"):
                    raw_bytes = base64.b64decode(str(body["file_b64"]))
                res = analyze_questionnaire_readiness(
                    raw_text=str(body.get("raw_text", "")),
                    filename=str(body.get("filename", "")),
                    raw_bytes=raw_bytes,
                    preset_id=str(body.get("preset_id", "")),
                    available_artifacts=body.get("available_artifacts"),
                )
                store.log_readiness_check(
                    res["source_name"],
                    res["question_count"],
                    res["readiness_score"],
                    res["predicted_abstained_count"],
                )
                return _json_resp(HTTPStatus.OK, res)

            if path == "/api/library/upload":
                filename = str(body.get("filename") or "policy.md").strip()
                if body.get("file_b64"):
                    raw_bytes = base64.b64decode(str(body["file_b64"]))
                elif body.get("raw_text") is not None:
                    raw_bytes = str(body["raw_text"]).encode("utf-8")
                else:
                    raise ValueError("Provide `file_b64` or `raw_text` to ingest a document.")

                ingested = ingest_library_file(
                    filename,
                    raw_bytes,
                    title=str(body.get("title", "")),
                    doc_category=str(body.get("doc_category", "security_policy")),
                    owner_name=str(body.get("owner_name", "Security & Compliance Team")),
                    owner_email=str(body.get("owner_email", "")),
                    verified_at=str(body.get("verified_at", "")),
                    review_cycle_days=int(body.get("review_cycle_days") or DEFAULT_REVIEW_CYCLE_DAYS),
                )
                doc = store.add_document(ingested)
                return _json_resp(HTTPStatus.CREATED, {"document": doc})

            if len(parts) == 4 and parts[:2] == ["api", "library"] and parts[3] == "reverify":
                doc = store.reverify_document(parts[2], body.get("verified_at"))
                return _json_resp(HTTPStatus.OK, {"document": doc})

            if path == "/api/sample/load":
                use_claude = bool(body.get("use_claude", False))
                res = store.load_sample_packet(use_claude=use_claude)
                return _json_resp(HTTPStatus.CREATED, res)

            if path == "/api/questionnaires/run":
                use_claude_opt = body.get("use_claude")
                client_name = str(body.get("client_name", ""))
                title = str(body.get("title", ""))

                if body.get("file_b64"):
                    filename = str(body.get("filename") or "questionnaire.xlsx").strip()
                    raw_bytes = base64.b64decode(str(body["file_b64"]))
                    parsed_q = parse_questionnaire_upload(filename, raw_bytes, title=title)
                elif body.get("raw_text"):
                    raw_text = str(body["raw_text"])
                    raw_bytes = raw_text.encode("utf-8")
                    qs = parse_pasted_questions(raw_text)
                    if not qs:
                        raise ValueError("No valid questions found in pasted text.")
                    parsed_q = ParsedQuestionnaire(
                        title=title.strip() or "Pasted Questionnaire",
                        source_filename="pasted_questions.txt",
                        source_format="paste",
                        questions=qs,
                    )
                else:
                    raise ValueError("Provide a questionnaire file (`file_b64` + `filename`) or `raw_text`.")

                qnr = store.create_and_answer_questionnaire(
                    parsed_q,
                    client_name=client_name,
                    raw_bytes=raw_bytes,
                    use_claude=use_claude_opt if use_claude_opt is not None else None,
                )
                return _json_resp(HTTPStatus.CREATED, {"questionnaire": qnr})

            if len(parts) == 4 and parts[:2] == ["api", "questionnaires"] and parts[3] == "rerun":
                qnr = store.answer_questionnaire(
                    parts[2],
                    use_claude=body.get("use_claude"),
                )
                return _json_resp(HTTPStatus.OK, {"questionnaire": qnr})

            if path == "/api/billing/checkout":
                res = create_paddle_checkout(
                    store,
                    str(body.get("plan_id", "starter")),
                    str(body.get("customer_email", "")),
                )
                return _json_resp(HTTPStatus.OK, res)

            if path == "/api/billing/cancel":
                sub = cancel_or_pause_subscription(store, str(body.get("action", "cancel")))
                return _json_resp(HTTPStatus.OK, sub)

        if method_upper == "PATCH":
            if len(parts) == 3 and parts[:2] == ["api", "questions"]:
                qnr = store.update_question_review(
                    parts[2],
                    answer_text=body.get("answer_text"),
                    assigned_sme=body.get("assigned_sme"),
                    sme_notes=body.get("sme_notes"),
                    reviewer_approved=body.get("reviewer_approved"),
                    approved_by=str(body.get("approved_by") or "Compliance Reviewer"),
                    resolve_abstention=bool(body.get("resolve_abstention", False)),
                )
                return _json_resp(HTTPStatus.OK, qnr)

        return _json_resp(HTTPStatus.NOT_FOUND, {"error": f"Route not found: {path}"})

    except KeyError as exc:
        return _json_resp(HTTPStatus.NOT_FOUND, {"error": str(exc)})
    except PermissionError as exc:
        return _json_resp(HTTPStatus.UNAUTHORIZED, {"error": str(exc)})
    except ValueError as exc:
        return _json_resp(HTTPStatus.BAD_REQUEST, {"error": str(exc)})
    except Exception as exc:
        return _json_resp(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})


def make_handler(store: ClauseProofStore):
    class ClauseProofHandler(BaseHTTPRequestHandler):
        def _handle(self, method: str) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            body = self.rfile.read(length) if length > 0 else b""
            hdrs = {k: v for k, v in self.headers.items()}
            status, resp_headers, raw = dispatch_request(method, self.path, body, store, headers=hdrs)
            self.send_response(status)
            for k, v in resp_headers.items():
                self.send_header(k, v)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self) -> None:
            self._handle("GET")

        def do_POST(self) -> None:
            self._handle("POST")

        def do_PATCH(self) -> None:
            self._handle("PATCH")

        def do_DELETE(self) -> None:
            self._handle("DELETE")

        def log_message(self, format: str, *args: Any) -> None:
            return

    return ClauseProofHandler


def run_server(
    host: str = "127.0.0.1",
    port: int = 8766,
    db_path: str | Path | None = None,
) -> None:
    store = ClauseProofStore(db_path=db_path)
    srv = ThreadingHTTPServer((host, port), make_handler(store))
    print(f"ClauseProof workbench running at http://{host}:{port}")
    print(f"SQLite vault: {store.db_path}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down ClauseProof.")
        srv.server_close()
