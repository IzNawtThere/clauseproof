"""SQLite WAL + FTS5 persistence for ClauseProof Knowledge Library, Questionnaires, Citations, Billing & Usage."""

from __future__ import annotations

import base64
import contextlib
import json
import re
import sqlite3
import uuid
from collections.abc import Callable, Iterator
from datetime import date
from pathlib import Path
from typing import Any

from .claude_responder import ClaudeUsageRecord
from .engine import process_questions_against_library
from .ingest import IngestedDocument, ingest_library_file
from .models import (
    ABSTENTION_TEXT,
    CLAUDE_ULTRA_MONTHLY_CREDIT_USD,
    ParsedQuestion,
    evaluate_freshness,
    today_iso,
    utc_now_iso,
)
from .questionnaire_parser import ParsedQuestionnaire, parse_questionnaire_upload
from .sample_data import (
    SAMPLE_CSV_QA_BANK,
    SAMPLE_MARKDOWN_POLICY,
    build_sample_privacy_docx_bytes,
    build_sample_questionnaire_xlsx_bytes,
    build_sample_soc2_pdf_bytes,
)

DEFAULT_DB_PATH = Path.home() / ".clauseproof" / "clauseproof.sqlite3"


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:10]}"


def _sanitize_fts_query(text: str) -> str:
    tokens = re.findall(r"[a-zA-Z0-9]{2,32}", text)
    if not tokens:
        return ""
    dedup = list(dict.fromkeys(tokens[:12]))
    return " OR ".join(f'"{t}"' for t in dedup)


class ClauseProofStore:
    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path else DEFAULT_DB_PATH
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._has_fts5 = True
        self._init_db()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=30)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA foreign_keys=ON")
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    file_format TEXT NOT NULL,
                    doc_category TEXT NOT NULL,
                    owner_name TEXT NOT NULL,
                    owner_email TEXT NOT NULL DEFAULT '',
                    verified_at TEXT NOT NULL,
                    review_cycle_days INTEGER NOT NULL DEFAULT 180,
                    sha256 TEXT NOT NULL,
                    chunk_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'active',
                    raw_summary TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS chunks (
                    id TEXT PRIMARY KEY,
                    citation_code TEXT NOT NULL,
                    document_id TEXT NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_index INTEGER NOT NULL,
                    section_path TEXT NOT NULL,
                    page_number INTEGER,
                    row_number INTEGER,
                    content TEXT NOT NULL,
                    keywords TEXT NOT NULL DEFAULT '',
                    verified_at TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS questionnaires (
                    id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    client_name TEXT NOT NULL DEFAULT '',
                    source_filename TEXT NOT NULL,
                    source_format TEXT NOT NULL,
                    raw_file_b64 TEXT NOT NULL DEFAULT '',
                    question_count INTEGER NOT NULL DEFAULT 0,
                    answered_count INTEGER NOT NULL DEFAULT 0,
                    abstained_count INTEGER NOT NULL DEFAULT 0,
                    sme_resolved_count INTEGER NOT NULL DEFAULT 0,
                    stale_citation_count INTEGER NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'ingested',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS questions (
                    id TEXT PRIMARY KEY,
                    questionnaire_id TEXT NOT NULL REFERENCES questionnaires(id) ON DELETE CASCADE,
                    seq_index INTEGER NOT NULL,
                    external_id TEXT NOT NULL,
                    section_name TEXT NOT NULL DEFAULT 'General',
                    question_text TEXT NOT NULL,
                    expected_format TEXT NOT NULL DEFAULT 'free_text',
                    sheet_name TEXT NOT NULL DEFAULT '',
                    row_index INTEGER,
                    answer_col_index INTEGER,
                    table_index INTEGER,
                    status TEXT NOT NULL DEFAULT 'pending',
                    answer_text TEXT NOT NULL DEFAULT '',
                    confidence TEXT NOT NULL DEFAULT 'unsupported',
                    abstention_reason TEXT NOT NULL DEFAULT '',
                    assigned_sme TEXT NOT NULL DEFAULT '',
                    sme_notes TEXT NOT NULL DEFAULT '',
                    reviewer_approved INTEGER NOT NULL DEFAULT 0,
                    approved_by TEXT NOT NULL DEFAULT '',
                    approved_at TEXT NOT NULL DEFAULT '',
                    retrieved_chunk_ids_json TEXT NOT NULL DEFAULT '[]',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS citations (
                    id TEXT PRIMARY KEY,
                    question_id TEXT NOT NULL REFERENCES questions(id) ON DELETE CASCADE,
                    citation_label TEXT NOT NULL,
                    chunk_id TEXT NOT NULL REFERENCES chunks(id) ON DELETE CASCADE,
                    citation_code TEXT NOT NULL,
                    document_id TEXT NOT NULL,
                    document_title TEXT NOT NULL,
                    section_path TEXT NOT NULL,
                    verified_at TEXT NOT NULL,
                    freshness_status TEXT NOT NULL,
                    quoted_excerpt TEXT NOT NULL,
                    relevance_score REAL NOT NULL DEFAULT 0.0
                );

                CREATE TABLE IF NOT EXISTS api_usage (
                    id TEXT PRIMARY KEY,
                    questionnaire_id TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL,
                    input_tokens INTEGER NOT NULL DEFAULT 0,
                    output_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_creation_input_tokens INTEGER NOT NULL DEFAULT 0,
                    cache_read_input_tokens INTEGER NOT NULL DEFAULT 0,
                    estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
                    mode TEXT NOT NULL DEFAULT 'claude_api',
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS readiness_checks (
                    id TEXT PRIMARY KEY,
                    source_name TEXT NOT NULL,
                    question_count INTEGER NOT NULL,
                    readiness_score INTEGER NOT NULL,
                    likely_abstained_count INTEGER NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS billing_subscriptions (
                    id TEXT PRIMARY KEY,
                    workspace_name TEXT NOT NULL DEFAULT 'Default Workspace',
                    plan_id TEXT NOT NULL DEFAULT 'starter',
                    price_usd INTEGER NOT NULL DEFAULT 99,
                    status TEXT NOT NULL DEFAULT 'trialing',
                    paddle_subscription_id TEXT NOT NULL DEFAULT '',
                    paddle_customer_id TEXT NOT NULL DEFAULT '',
                    statement_descriptor TEXT NOT NULL DEFAULT 'CLAUSEPROOF.COM',
                    next_renewal_at TEXT NOT NULL,
                    renewal_notice_sent_at TEXT NOT NULL DEFAULT '',
                    cancel_at_period_end INTEGER NOT NULL DEFAULT 0,
                    canceled_at TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS billing_events (
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    processed_at TEXT NOT NULL
                );
                """
            )
            try:
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
                        chunk_id UNINDEXED,
                        document_title,
                        section_path,
                        content,
                        keywords
                    )
                    """
                )
            except sqlite3.OperationalError:
                self._has_fts5 = False

    # ------------------------------------------------------------------
    # Knowledge Library CRUD & Freshness
    # ------------------------------------------------------------------

    def add_document(self, ingested: IngestedDocument) -> dict[str, Any]:
        now = utc_now_iso()
        doc_id = _new_id("doc")

        with self._connect() as conn:
            doc_num = int(conn.execute("SELECT COUNT(*) FROM documents").fetchone()[0]) + 1
            conn.execute(
                """
                INSERT INTO documents (
                    id, title, filename, file_format, doc_category, owner_name, owner_email,
                    verified_at, review_cycle_days, sha256, chunk_count, status, raw_summary,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)
                """,
                (
                    doc_id,
                    ingested.title,
                    ingested.filename,
                    ingested.file_format,
                    ingested.doc_category,
                    ingested.owner_name,
                    ingested.owner_email,
                    ingested.verified_at,
                    ingested.review_cycle_days,
                    ingested.sha256,
                    len(ingested.chunks),
                    ingested.raw_summary,
                    now,
                    now,
                ),
            )

            for ch in ingested.chunks:
                chunk_id = _new_id("chk")
                citation_code = f"EV-{doc_num:02d}.{ch.chunk_index:02d}"
                ch_ver = ch.verified_at or ingested.verified_at
                conn.execute(
                    """
                    INSERT INTO chunks (
                        id, citation_code, document_id, chunk_index, section_path,
                        page_number, row_number, content, keywords, verified_at, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        chunk_id,
                        citation_code,
                        doc_id,
                        ch.chunk_index,
                        ch.section_path,
                        ch.page_number,
                        ch.row_number,
                        ch.content,
                        ch.keywords,
                        ch_ver,
                        now,
                    ),
                )
                if self._has_fts5:
                    conn.execute(
                        """
                        INSERT INTO chunks_fts (chunk_id, document_title, section_path, content, keywords)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (chunk_id, ingested.title, ch.section_path, ch.content, ch.keywords),
                    )

        return self.get_document(doc_id)

    def _enrich_document(self, doc_row: sqlite3.Row, chunk_rows: list[sqlite3.Row], reference_date: date | None = None) -> dict[str, Any]:
        doc_dict = dict(doc_row)
        doc_fresh = evaluate_freshness(
            doc_dict["verified_at"], int(doc_dict["review_cycle_days"]), reference_date=reference_date
        )
        enriched_chunks = []
        counts = {"fresh": 0, "expiring_soon": 0, "stale": 0}
        for cr in chunk_rows:
            c = dict(cr)
            f_info = evaluate_freshness(
                c["verified_at"], int(doc_dict["review_cycle_days"]), reference_date=reference_date
            )
            c["freshness_status"] = f_info["freshness_status"]
            c["age_days"] = f_info["age_days"]
            c["days_remaining"] = f_info["days_remaining"]
            counts[f_info["freshness_status"]] += 1
            enriched_chunks.append(c)

        overall_status = doc_fresh["freshness_status"]
        if counts["stale"] > 0:
            overall_status = "stale"
        elif counts["expiring_soon"] > 0 and overall_status == "fresh":
            overall_status = "expiring_soon"

        doc_dict["freshness_status"] = overall_status
        doc_dict["age_days"] = doc_fresh["age_days"]
        doc_dict["days_remaining"] = doc_fresh["days_remaining"]
        doc_dict["freshness_counts"] = counts
        doc_dict["chunks"] = enriched_chunks
        return doc_dict

    def list_documents(self, reference_date: date | None = None) -> list[dict[str, Any]]:
        with self._connect() as conn:
            docs = conn.execute(
                "SELECT * FROM documents WHERE status = 'active' ORDER BY created_at DESC"
            ).fetchall()
            out = []
            for d in docs:
                chunks = conn.execute(
                    "SELECT * FROM chunks WHERE document_id = ? ORDER BY chunk_index ASC",
                    (d["id"],),
                ).fetchall()
                enriched = self._enrich_document(d, chunks, reference_date=reference_date)
                # Keep list payload compact while retaining chunk metadata
                enriched["chunks_preview"] = [
                    {
                        "id": c["id"],
                        "citation_code": c["citation_code"],
                        "section_path": c["section_path"],
                        "verified_at": c["verified_at"],
                        "freshness_status": c["freshness_status"],
                        "excerpt": c["content"][:180],
                    }
                    for c in enriched["chunks"]
                ]
                out.append(enriched)
            return out

    def get_document(self, doc_id: str, reference_date: date | None = None) -> dict[str, Any]:
        with self._connect() as conn:
            d = conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone()
            if not d:
                raise KeyError(f"Document not found: {doc_id}")
            chunks = conn.execute(
                "SELECT * FROM chunks WHERE document_id = ? ORDER BY chunk_index ASC",
                (doc_id,),
            ).fetchall()
            return self._enrich_document(d, chunks, reference_date=reference_date)

    def reverify_document(self, doc_id: str, verified_at: str | None = None) -> dict[str, Any]:
        ver = (verified_at or today_iso()).strip()
        now = utc_now_iso()
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE documents SET verified_at = ?, updated_at = ? WHERE id = ?",
                (ver, now, doc_id),
            )
            if cur.rowcount == 0:
                raise KeyError(f"Document not found: {doc_id}")
            conn.execute("UPDATE chunks SET verified_at = ? WHERE document_id = ?", (ver, doc_id))
        return self.get_document(doc_id)

    def reverify_chunk(self, chunk_id: str, verified_at: str | None = None) -> dict[str, Any]:
        ver = (verified_at or today_iso()).strip()
        with self._connect() as conn:
            row = conn.execute("SELECT document_id FROM chunks WHERE id = ?", (chunk_id,)).fetchone()
            if not row:
                raise KeyError(f"Chunk not found: {chunk_id}")
            conn.execute("UPDATE chunks SET verified_at = ? WHERE id = ?", (ver, chunk_id))
            doc_id = row["document_id"]
        return self.get_document(doc_id)

    def delete_document(self, doc_id: str) -> None:
        with self._connect() as conn:
            chunk_ids = [
                r["id"]
                for r in conn.execute("SELECT id FROM chunks WHERE document_id = ?", (doc_id,)).fetchall()
            ]
            if self._has_fts5 and chunk_ids:
                for cid in chunk_ids:
                    conn.execute("DELETE FROM chunks_fts WHERE chunk_id = ?", (cid,))
            cur = conn.execute("DELETE FROM documents WHERE id = ?", (doc_id,))
            if cur.rowcount == 0:
                raise KeyError(f"Document not found: {doc_id}")

    def get_active_chunks(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT
                    c.id, c.citation_code, c.document_id, c.chunk_index, c.section_path,
                    c.page_number, c.row_number, c.content, c.keywords, c.verified_at,
                    d.title AS document_title, d.doc_category, d.owner_name, d.review_cycle_days
                FROM chunks c
                JOIN documents d ON d.id = c.document_id
                WHERE d.status = 'active'
                ORDER BY d.created_at DESC, c.chunk_index ASC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def fts_search_chunks(self, query_text: str, limit: int = 12) -> dict[str, float]:
        if not self._has_fts5:
            return {}
        fts_q = _sanitize_fts_query(query_text)
        if not fts_q:
            return {}
        with self._connect() as conn:
            try:
                rows = conn.execute(
                    """
                    SELECT chunk_id, bm25(chunks_fts) AS rank
                    FROM chunks_fts
                    WHERE chunks_fts MATCH ?
                    ORDER BY rank
                    LIMIT ?
                    """,
                    (fts_q, limit),
                ).fetchall()
            except sqlite3.OperationalError:
                return {}
        scores: dict[str, float] = {}
        total = max(1, len(rows))
        for idx, r in enumerate(rows):
            scores[r["chunk_id"]] = round(0.12 * ((total - idx) / total), 4)
        return scores

    # ------------------------------------------------------------------
    # Questionnaires, Answering & SME Review
    # ------------------------------------------------------------------

    def create_and_answer_questionnaire(
        self,
        parsed: ParsedQuestionnaire,
        *,
        client_name: str = "",
        raw_bytes: bytes = b"",
        use_claude: bool | None = None,
        api_key: str | None = None,
        model: str | None = None,
        transport: Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        qnr_id = _new_id("qnr")
        raw_b64 = base64.b64encode(raw_bytes).decode("ascii") if raw_bytes else ""

        q_pairs: list[tuple[str, ParsedQuestion]] = [
            (_new_id("qst"), pq) for pq in parsed.questions
        ]

        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO questionnaires (
                    id, title, client_name, source_filename, source_format, raw_file_b64,
                    question_count, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'ingested', ?, ?)
                """,
                (
                    qnr_id,
                    parsed.title,
                    client_name.strip(),
                    parsed.source_filename,
                    parsed.source_format,
                    raw_b64,
                    len(q_pairs),
                    now,
                    now,
                ),
            )
            for qid, pq in q_pairs:
                conn.execute(
                    """
                    INSERT INTO questions (
                        id, questionnaire_id, seq_index, external_id, section_name,
                        question_text, expected_format, sheet_name, row_index,
                        answer_col_index, table_index, status, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                    """,
                    (
                        qid,
                        qnr_id,
                        pq.seq_index,
                        pq.external_id,
                        pq.section_name,
                        pq.question_text,
                        pq.expected_format,
                        pq.sheet_name,
                        pq.row_index,
                        pq.answer_col_index,
                        pq.table_index,
                        now,
                    ),
                )

        return self.answer_questionnaire(
            qnr_id,
            use_claude=use_claude,
            api_key=api_key,
            model=model,
            transport=transport,
        )

    def answer_questionnaire(
        self,
        qnr_id: str,
        *,
        use_claude: bool | None = None,
        api_key: str | None = None,
        model: str | None = None,
        transport: Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        with self._connect() as conn:
            qnr = conn.execute("SELECT * FROM questionnaires WHERE id = ?", (qnr_id,)).fetchone()
            if not qnr:
                raise KeyError(f"Questionnaire not found: {qnr_id}")
            q_rows = conn.execute(
                "SELECT * FROM questions WHERE questionnaire_id = ? ORDER BY seq_index ASC",
                (qnr_id,),
            ).fetchall()

        q_pairs: list[tuple[str, ParsedQuestion]] = []
        for r in q_rows:
            q_pairs.append(
                (
                    r["id"],
                    ParsedQuestion(
                        seq_index=r["seq_index"],
                        external_id=r["external_id"],
                        section_name=r["section_name"],
                        question_text=r["question_text"],
                        expected_format=r["expected_format"],
                        sheet_name=r["sheet_name"],
                        row_index=r["row_index"],
                        answer_col_index=r["answer_col_index"],
                        table_index=r["table_index"],
                    ),
                )
            )

        active_chunks = self.get_active_chunks()
        results, cand_map, usage_records = process_questions_against_library(
            q_pairs,
            active_chunks,
            fts_lookup_fn=self.fts_search_chunks,
            use_claude=use_claude,
            api_key=api_key,
            model=model,
            transport=transport,
        )

        now = utc_now_iso()
        with self._connect() as conn:
            for qid, _ in q_pairs:
                res = results[qid]
                cands = cand_map.get(qid, [])
                conn.execute("DELETE FROM citations WHERE question_id = ?", (qid,))
                conn.execute(
                    """
                    UPDATE questions
                    SET status = ?, answer_text = ?, confidence = ?, abstention_reason = ?,
                        assigned_sme = ?, retrieved_chunk_ids_json = ?, updated_at = ?
                    WHERE id = ?
                    """,
                    (
                        res.status,
                        res.answer_text,
                        res.confidence,
                        res.abstention_reason,
                        res.assigned_sme,
                        json.dumps([c.chunk_id for c in cands]),
                        now,
                        qid,
                    ),
                )
                for cit in res.citations:
                    conn.execute(
                        """
                        INSERT INTO citations (
                            id, question_id, citation_label, chunk_id, citation_code,
                            document_id, document_title, section_path, verified_at,
                            freshness_status, quoted_excerpt, relevance_score
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            _new_id("cit"),
                            qid,
                            cit.citation_label,
                            cit.chunk_id,
                            cit.citation_code,
                            cit.document_id,
                            cit.document_title,
                            cit.section_path,
                            cit.verified_at,
                            cit.freshness_status,
                            cit.quoted_excerpt,
                            cit.relevance_score,
                        ),
                    )

            for u in usage_records:
                conn.execute(
                    """
                    INSERT INTO api_usage (
                        id, questionnaire_id, model, input_tokens, output_tokens,
                        cache_creation_input_tokens, cache_read_input_tokens,
                        estimated_cost_usd, mode, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        _new_id("usg"),
                        qnr_id,
                        u.model,
                        u.input_tokens,
                        u.output_tokens,
                        u.cache_creation_input_tokens,
                        u.cache_read_input_tokens,
                        u.estimated_cost_usd,
                        u.mode,
                        now,
                    ),
                )

            self._recompute_questionnaire_counts(conn, qnr_id, status="reviewed")

        return self.get_questionnaire(qnr_id)

    def _recompute_questionnaire_counts(self, conn: sqlite3.Connection, qnr_id: str, status: str | None = None) -> None:
        rows = conn.execute(
            "SELECT status FROM questions WHERE questionnaire_id = ?", (qnr_id,)
        ).fetchall()
        total = len(rows)
        answered = sum(1 for r in rows if r["status"] == "answered")
        abstained = sum(1 for r in rows if r["status"] == "abstained")
        sme_resolved = sum(1 for r in rows if r["status"] == "sme_resolved")
        stale = sum(1 for r in rows if r["status"] == "needs_refresh")
        now = utc_now_iso()
        if status:
            conn.execute(
                """
                UPDATE questionnaires
                SET question_count = ?, answered_count = ?, abstained_count = ?,
                    sme_resolved_count = ?, stale_citation_count = ?, status = ?, updated_at = ?
                WHERE id = ?
                """,
                (total, answered, abstained, sme_resolved, stale, status, now, qnr_id),
            )
        else:
            conn.execute(
                """
                UPDATE questionnaires
                SET question_count = ?, answered_count = ?, abstained_count = ?,
                    sme_resolved_count = ?, stale_citation_count = ?, updated_at = ?
                WHERE id = ?
                """,
                (total, answered, abstained, sme_resolved, stale, now, qnr_id),
            )

    def update_question_review(
        self,
        question_id: str,
        *,
        answer_text: str | None = None,
        assigned_sme: str | None = None,
        sme_notes: str | None = None,
        reviewer_approved: bool | None = None,
        approved_by: str = "Compliance Reviewer",
        resolve_abstention: bool = False,
    ) -> dict[str, Any]:
        now = utc_now_iso()
        with self._connect() as conn:
            q_row = conn.execute("SELECT * FROM questions WHERE id = ?", (question_id,)).fetchone()
            if not q_row:
                raise KeyError(f"Question not found: {question_id}")

            new_ans = q_row["answer_text"] if answer_text is None else answer_text.strip()
            new_sme = q_row["assigned_sme"] if assigned_sme is None else assigned_sme.strip()
            new_notes = q_row["sme_notes"] if sme_notes is None else sme_notes.strip()
            new_status = q_row["status"]
            new_conf = q_row["confidence"]

            if resolve_abstention and new_ans and ABSTENTION_TEXT.lower() not in new_ans.lower():
                new_status = "sme_resolved"
                new_conf = "verified"

            new_approved = q_row["reviewer_approved"]
            new_app_by = q_row["approved_by"]
            new_app_at = q_row["approved_at"]
            if reviewer_approved is not None:
                new_approved = 1 if reviewer_approved else 0
                new_app_by = approved_by if reviewer_approved else ""
                new_app_at = now if reviewer_approved else ""

            conn.execute(
                """
                UPDATE questions
                SET answer_text = ?, assigned_sme = ?, sme_notes = ?, status = ?,
                    confidence = ?, reviewer_approved = ?, approved_by = ?, approved_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    new_ans,
                    new_sme,
                    new_notes,
                    new_status,
                    new_conf,
                    new_approved,
                    new_app_by,
                    new_app_at,
                    now,
                    question_id,
                ),
            )
            self._recompute_questionnaire_counts(conn, q_row["questionnaire_id"])
            qnr_id = q_row["questionnaire_id"]
        return self.get_questionnaire(qnr_id)

    def list_questionnaires(self) -> list[dict[str, Any]]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT id, title, client_name, source_filename, source_format,
                       question_count, answered_count, abstained_count, sme_resolved_count,
                       stale_citation_count, status, created_at, updated_at
                FROM questionnaires
                ORDER BY created_at DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    def get_questionnaire(self, qnr_id: str, include_raw_b64: bool = False) -> dict[str, Any]:
        with self._connect() as conn:
            qnr = conn.execute("SELECT * FROM questionnaires WHERE id = ?", (qnr_id,)).fetchone()
            if not qnr:
                raise KeyError(f"Questionnaire not found: {qnr_id}")
            qnr_dict = dict(qnr)
            if not include_raw_b64:
                qnr_dict.pop("raw_file_b64", None)

            q_rows = conn.execute(
                "SELECT * FROM questions WHERE questionnaire_id = ? ORDER BY seq_index ASC",
                (qnr_id,),
            ).fetchall()

            questions_out = []
            for qr in q_rows:
                qd = dict(qr)
                cits = conn.execute(
                    """
                    SELECT c.*, ch.citation_code AS live_code, ch.verified_at AS live_verified_at,
                           d.review_cycle_days AS doc_cycle_days
                    FROM citations c
                    LEFT JOIN chunks ch ON ch.id = c.chunk_id
                    LEFT JOIN documents d ON d.id = c.document_id
                    WHERE c.question_id = ?
                    ORDER BY c.citation_label ASC
                    """,
                    (qr["id"],),
                ).fetchall()
                cit_list = []
                for cr in cits:
                    cd = dict(cr)
                    ver = cd.get("live_verified_at") or cd["verified_at"]
                    cycle = int(cd.get("doc_cycle_days") or 180)
                    cd["freshness_status"] = evaluate_freshness(ver, cycle)["freshness_status"]
                    cd["verified_at"] = ver
                    cit_list.append(cd)
                qd["citations"] = cit_list
                qd["reviewer_approved"] = bool(qd.get("reviewer_approved"))
                questions_out.append(qd)

            qnr_dict["questions"] = questions_out
            return qnr_dict

    # ------------------------------------------------------------------
    # Sample Packet, Usage & Readiness Analytics
    # ------------------------------------------------------------------

    def load_sample_packet(self, *, use_claude: bool | None = False) -> dict[str, Any]:
        """Populate HarborVault Knowledge Library (PDF+DOCX+MD+CSV) and run Acme Bank RFP (.xlsx)."""
        # Prevent duplicate sample titles on repeated clicks by checking existing SHA/titles
        existing_titles = {d["title"] for d in self.list_documents()}

        sample_docs = [
            (
                "harborvault_infosec_policy_v4.2.md",
                SAMPLE_MARKDOWN_POLICY.encode("utf-8"),
                {
                    "title": "HarborVault Information Security Policy v4.2",
                    "doc_category": "security_policy",
                    "owner_name": "Maya Chen (CISO)",
                    "verified_at": "2026-10-15",
                    "review_cycle_days": 180,
                },
            ),
            (
                "harborvault_soc2_pentest_2026.pdf",
                build_sample_soc2_pdf_bytes(),
                {
                    "title": "HarborVault SOC 2 Type II & Pen Test Summary",
                    "doc_category": "soc2_audit",
                    "owner_name": "Head of Compliance & Audit",
                    "verified_at": "2026-09-22",
                    "review_cycle_days": 180,
                },
            ),
            (
                "harborvault_privacy_dpa_resilience.docx",
                build_sample_privacy_docx_bytes(),
                {
                    "title": "HarborVault Privacy, GDPR DPA & Resilience Standard",
                    "doc_category": "privacy_dpa",
                    "owner_name": "Liam Patel (DPO & Legal)",
                    "verified_at": "2026-11-05",
                    "review_cycle_days": 180,
                },
            ),
            (
                "harborvault_legacy_qa_bank.csv",
                SAMPLE_CSV_QA_BANK.encode("utf-8"),
                {
                    "title": "HarborVault Enterprise Q&A Bank (CSV)",
                    "doc_category": "qa_bank",
                    "owner_name": "Maya Chen (CISO)",
                    "verified_at": "2025-02-10",
                    "review_cycle_days": 180,
                },
            ),
        ]

        added_docs = []
        for fname, raw, meta in sample_docs:
            if meta["title"] in existing_titles:
                continue
            ingested = ingest_library_file(fname, raw, **meta)
            added_docs.append(self.add_document(ingested))

        q_bytes = build_sample_questionnaire_xlsx_bytes()
        parsed_q = parse_questionnaire_upload(
            "Acme_Commercial_Bank_Security_RFP.xlsx",
            q_bytes,
            title="Acme Commercial Bank — 2026 Security & Compliance RFP",
        )
        questionnaire = self.create_and_answer_questionnaire(
            parsed_q,
            client_name="Acme Commercial Bank",
            raw_bytes=q_bytes,
            use_claude=use_claude,
        )
        return {
            "documents_added": len(added_docs),
            "documents": self.list_documents(),
            "questionnaire": questionnaire,
        }

    def log_readiness_check(self, source_name: str, question_count: int, score: int, likely_abstained: int) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO readiness_checks (id, source_name, question_count, readiness_score, likely_abstained_count, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (_new_id("chk"), source_name, question_count, score, likely_abstained, utc_now_iso()),
            )

    def get_usage_summary(self) -> dict[str, Any]:
        month_prefix = today_iso()[:7]
        with self._connect() as conn:
            row = conn.execute(
                """
                SELECT
                    COUNT(*) AS api_calls,
                    COALESCE(SUM(input_tokens), 0) AS input_tokens,
                    COALESCE(SUM(output_tokens), 0) AS output_tokens,
                    COALESCE(SUM(cache_creation_input_tokens), 0) AS cache_write_tokens,
                    COALESCE(SUM(cache_read_input_tokens), 0) AS cache_read_tokens,
                    COALESCE(SUM(estimated_cost_usd), 0.0) AS month_spend_usd
                FROM api_usage
                WHERE substr(created_at, 1, 7) = ?
                """,
                (month_prefix,),
            ).fetchone()
            spend = round(float(row["month_spend_usd"] or 0.0), 4)
            return {
                "month": month_prefix,
                "api_calls": int(row["api_calls"] or 0),
                "input_tokens": int(row["input_tokens"] or 0),
                "output_tokens": int(row["output_tokens"] or 0),
                "cache_write_tokens": int(row["cache_write_tokens"] or 0),
                "cache_read_tokens": int(row["cache_read_tokens"] or 0),
                "month_spend_usd": spend,
                "credit_pool_usd": CLAUDE_ULTRA_MONTHLY_CREDIT_USD,
                "remaining_credit_usd": round(max(0.0, CLAUDE_ULTRA_MONTHLY_CREDIT_USD - spend), 4),
            }
