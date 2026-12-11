"""CLI entrypoint for ClauseProof."""

from __future__ import annotations

import argparse
import os
from pathlib import Path

from .exporters import export_executive_summary_pdf, export_questionnaire_docx, export_questionnaire_xlsx
from .ingest import ingest_library_file
from .questionnaire_parser import parse_questionnaire_upload
from .server import run_server
from .storage import ClauseProofStore, DEFAULT_DB_PATH


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="clauseproof",
        description="ClauseProof — Zero-Hallucination RFP, Tender & Security Questionnaire Engine",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    serve_p = sub.add_parser("serve", help="Start the ClauseProof web workbench & API server")
    serve_p.add_argument("--host", default=os.environ.get("CLAUSEPROOF_HOST", "127.0.0.1"))
    serve_p.add_argument("--port", type=int, default=int(os.environ.get("CLAUSEPROOF_PORT", "8766")))
    serve_p.add_argument("--db", default=os.environ.get("CLAUSEPROOF_DB", str(DEFAULT_DB_PATH)))

    sample_p = sub.add_parser("demo", help="Load sample Knowledge Library + Acme Bank RFP and print summary")
    sample_p.add_argument("--db", default=os.environ.get("CLAUSEPROOF_DB", str(DEFAULT_DB_PATH)))
    sample_p.add_argument("--out-dir", default="", help="Optional folder to write .xlsx, .docx, and .pdf exports")

    ingest_p = sub.add_parser("ingest", help="Ingest a PDF, DOCX, Markdown, or CSV file into the Knowledge Library")
    ingest_p.add_argument("file", help="Path to evidence file")
    ingest_p.add_argument("--title", default="")
    ingest_p.add_argument("--category", default="security_policy")
    ingest_p.add_argument("--owner", default="Security & Compliance Team")
    ingest_p.add_argument("--verified-at", default="")
    ingest_p.add_argument("--cycle-days", type=int, default=180)
    ingest_p.add_argument("--db", default=os.environ.get("CLAUSEPROOF_DB", str(DEFAULT_DB_PATH)))

    answer_p = sub.add_parser("answer", help="Answer an incoming .xlsx/.csv/.docx questionnaire against the vault")
    answer_p.add_argument("file", help="Path to questionnaire file")
    answer_p.add_argument("--client", default="")
    answer_p.add_argument("--title", default="")
    answer_p.add_argument("--out-xlsx", default="")
    answer_p.add_argument("--out-docx", default="")
    answer_p.add_argument("--out-pdf", default="")
    answer_p.add_argument("--db", default=os.environ.get("CLAUSEPROOF_DB", str(DEFAULT_DB_PATH)))

    args = parser.parse_args(argv)

    if args.command == "serve":
        run_server(host=args.host, port=args.port, db_path=args.db)
        return 0

    store = ClauseProofStore(db_path=args.db)

    if args.command == "demo":
        res = store.load_sample_packet(use_claude=False)
        qnr = res["questionnaire"]
        print(
            f"Loaded {len(res['documents'])} vault docs · Questionnaire: {qnr['title']}\n"
            f"Questions: {qnr['question_count']} | Cited: {qnr['answered_count']} | "
            f"Stale Warnings: {qnr['stale_citation_count']} | Abstained (SME): {qnr['abstained_count']}"
        )
        if args.out_dir:
            out_dir = Path(args.out_dir)
            out_dir.mkdir(parents=True, exist_ok=True)
            (out_dir / "acme_rfp_responses.xlsx").write_bytes(export_questionnaire_xlsx(qnr))
            (out_dir / "acme_rfp_brief.docx").write_bytes(export_questionnaire_docx(qnr))
            (out_dir / "acme_rfp_summary.pdf").write_bytes(export_executive_summary_pdf(qnr))
            print(f"Wrote exports to {out_dir}")
        return 0

    if args.command == "ingest":
        p = Path(args.file)
        ing = ingest_library_file(
            p.name,
            p.read_bytes(),
            title=args.title,
            doc_category=args.category,
            owner_name=args.owner,
            verified_at=args.verified_at,
            review_cycle_days=args.cycle_days,
        )
        doc = store.add_document(ing)
        print(f"Indexed `{doc['title']}` ({doc['id']}): {doc['chunk_count']} chunks, status={doc['freshness_status']}")
        return 0

    if args.command == "answer":
        p = Path(args.file)
        raw_bytes = p.read_bytes()
        parsed_q = parse_questionnaire_upload(p.name, raw_bytes, title=args.title)
        qnr = store.create_and_answer_questionnaire(
            parsed_q, client_name=args.client, raw_bytes=raw_bytes
        )
        full_qnr = store.get_questionnaire(qnr["id"], include_raw_b64=True)
        print(
            f"Answered {qnr['question_count']} questions: "
            f"verified={qnr['answered_count']}, stale={qnr['stale_citation_count']}, abstained={qnr['abstained_count']}"
        )
        if args.out_xlsx:
            Path(args.out_xlsx).write_bytes(export_questionnaire_xlsx(full_qnr))
        if args.out_docx:
            Path(args.out_docx).write_bytes(export_questionnaire_docx(full_qnr))
        if args.out_pdf:
            Path(args.out_pdf).write_bytes(export_executive_summary_pdf(full_qnr))
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
