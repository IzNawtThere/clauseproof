# ClauseProof

**Open-source, zero-hallucination RFP, Tender & Security Questionnaire Responder (MIT License).**

ClauseProof helps security, compliance, and engineering teams answer incoming Excel (`.xlsx`), Word (`.docx`), and CSV security questionnaires strictly from verified evidence — with **mandatory inline source citations**, **chunk-level freshness tracking**, and **deterministic abstention (`Evidence missing — assigned to SME`)** whenever proof is absent.

## Why ClauseProof Is Different
- **3-Layer Zero-Hallucination Verification:** Hybrid SQLite FTS5 retrieval → prompt-cached Claude synthesis (or local deterministic grounded engine) → post-generation verifier that validates every `chunk_id`, enforces verbatim quoted excerpts, and checks high-specificity compliance frameworks (`HIPAA/BAA`, `FedRAMP`, `SOC 1`, `ISO 42001`, `PCI-DSS`, `Cyber Insurance`, `Source Code Escrow`, `Air-Gapped`).
- **Explicit SME Abstention:** If no verified evidence covers a question, ClauseProof refuses to guess, outputs `Evidence missing — assigned to SME`, and routes the gap to the matching owner (`DPO / Legal Counsel`, `CISO / Security Engineering`, `Head of Compliance & Audit`, `VP Infrastructure & Reliability`).
- **Chunk-Level Provenance & Freshness Dates:** Ingest PDF, DOCX, Markdown (with YAML frontmatter), and CSV Q&A banks (with per-row `verified_at` dates) and catch stale >180-day citations inline before submitting to buyers.
- **1-Click Exports:** Return populated **Excel (`.xlsx`)** (preserving buyer spreadsheet structure + Audit Appendix), **Word (`.docx`)** (filling original Q&A tables or generating an editorial brief), and **Executive Summary PDF**.
- **100% Free & Self-Hosted:** Runs locally on SQLite with zero external database; bring your own `ANTHROPIC_API_KEY` or run in local deterministic grounded mode.

## Quick Start

```bash
git clone https://github.com/IzNawtThere/clauseproof.git
cd clauseproof
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
python -m clauseproof serve
```

Open:
- **http://127.0.0.1:8766/** — Landing page + Security Questionnaire Readiness Checker
- **http://127.0.0.1:8766/workbench** — Editorial Legal Workbench (click **Load Sample Vault & Acme RFP**)
- **http://127.0.0.1:8766/vs-loopio** — ClauseProof vs Loopio vs Responsive comparison

## Optional: Connect Your Own Claude API Key

```bash
export ANTHROPIC_API_KEY=<paste-your-key-here>
python -m clauseproof serve
```

## Running Tests

```bash
pytest -v
```

## License

MIT License — see [LICENSE](LICENSE).
