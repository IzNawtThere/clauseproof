"""Clean-room B2B SaaS sample Knowledge Library & Acme Commercial Bank RFP packet.

Generates authentic PDF, DOCX, Markdown, CSV Q&A bank, and Excel (.xlsx) artifacts
in memory so the sample workflow exercises the exact same ingestion, provenance,
freshness, abstention, and export pipelines as user uploads.
"""

from __future__ import annotations

import io
from typing import Any

import docx
import openpyxl
from reportlab.lib.pagesizes import LETTER
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer

SAMPLE_MARKDOWN_POLICY = """---
title: HarborVault Information Security Policy v4.2
category: security_policy
owner: Maya Chen (CISO)
verified_at: 2026-10-15
review_cycle_days: 180
---

# 1. Cryptography & Key Management

## 1.1 Encryption at Rest
All customer tenant data, database snapshots, and object storage buckets in HarborVault Cloud are encrypted at rest using AES-256-GCM with per-tenant data encryption keys (DEKs) wrapped by AWS KMS customer-managed root keys. Root keys rotate automatically every 90 days with cryptographic erasure upon tenant offboarding.

## 1.2 Encryption in Transit
All external client traffic and internal service-to-service traffic is enforced exclusively over TLS 1.3 (with TLS 1.2 disabled on public ingress) and HSTS preloading. Weak ciphers (RC4, 3DES, CBC-mode suites) are blocked at the load balancer boundary.

# 2. Identity, Access Control & Logging

## 2.1 Single Sign-On and Multi-Factor Authentication
HarborVault Cloud supports SAML 2.0 and OpenID Connect (OIDC) enterprise Single Sign-On (Okta, Microsoft Entra ID, Google Workspace) plus SCIM 2.0 automated provisioning and deprovisioning. Phishing-resistant MFA (WebAuthn/FIDO2 or TOTP) is mandatory for all administrative and customer workspace accounts.

## 2.2 Role-Based Access & Audit Logging
Workspaces enforce least-privilege Role-Based Access Control (RBAC) across Owner, Compliance Reviewer, and Read-Only Auditor roles. Immutable security audit logs capture authentication events, key access, and configuration changes and stream in real time to a centralized SIEM retained for 365 days.
"""

SAMPLE_CSV_QA_BANK = """Section,Question,Verified Answer,Source Reference,Owner,verified_at
Incident Response,What is your security incident notification SLA for confirmed customer data breaches?,"HarborVault notifies affected enterprise customers in writing within 24 hours of confirming any unauthorized access or security incident impacting customer data and provides root-cause remediation updates every 12 hours until closure.",Incident Response Plan §4.1,Maya Chen (CISO),2026-11-20
Vendor & Subprocessors,How are critical fourth-party subprocessors vetted and published?,"HarborVault maintains a public subprocessor register and notifies customers 30 days before onboarding any new subprocessor handling customer data; annual SOC 2 reviews are completed for all infrastructure providers.",Vendor Risk Standard §2.3,Liam Patel (Legal),2025-02-10
Change Management,Describe your peer review and production deployment change control workflow.,"All production code and infrastructure-as-code changes require two-person peer review in GitHub, automated SAST/dependency vulnerability checks, and signed release approvals before deployment.",SDLC Policy §3.4,Devon Brooks (VP Eng),2025-02-10
"""


def build_sample_soc2_pdf_bytes() -> bytes:
    """Build a valid multi-page searchable PDF for SOC 2 Type II & Penetration Testing."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=LETTER)
    styles = getSampleStyleSheet()
    story: list[Any] = [
        Paragraph("HARBORVAULT CLOUD — INDEPENDENT AUDIT & PENTEST SUMMARY", styles["Heading1"]),
        Spacer(1, 8),
        Paragraph("SECTION 1: SOC 2 TYPE II ATTESTATION", styles["Heading2"]),
        Paragraph(
            "HarborVault Cloud maintains an unqualified SOC 2 Type II attestation audited annually under "
            "AICPA Trust Services Criteria covering Security, Availability, and Confidentiality. "
            "The latest audit period covered November 1, 2025 through October 31, 2026 with zero reported exceptions.",
            styles["Normal"],
        ),
        Spacer(1, 14),
        Paragraph("SECTION 2: PENETRATION TESTING & VULNERABILITY SLAS", styles["Heading2"]),
        Paragraph(
            "An independent CREST-accredited firm performs comprehensive grey-box application and cloud "
            "infrastructure penetration testing at least annually and after major architectural releases. "
            "The September 2026 penetration test closed with zero unresolved Critical or High severity findings. "
            "Remediation SLAs are strictly enforced: Critical vulnerabilities within 24 hours, High within 7 calendar days, "
            "Medium within 30 calendar days, and Low within 90 calendar days.",
            styles["Normal"],
        ),
    ]
    doc.build(story)
    return buf.getvalue()


def build_sample_privacy_docx_bytes() -> bytes:
    """Build a valid Word (.docx) document for GDPR DPA, Data Residency & BCP/DR."""
    doc = docx.Document()
    doc.add_heading("HarborVault Privacy, GDPR DPA & Resilience Standard", level=1)

    doc.add_heading("1. Privacy, GDPR & Data Processing Addendum", level=2)
    doc.add_paragraph(
        "HarborVault executes a standardized Data Processing Addendum (DPA) incorporating the 2021 EU "
        "Standard Contractual Clauses (SCCs) and UK International Data Transfer Addendum. Customers may "
        "pin primary workspace storage and backups to either US (AWS us-east-1) or EU (AWS eu-central-1, Frankfurt)."
    )
    doc.add_paragraph(
        "Upon contract termination or written erasure request, tenant databases and object buckets are "
        "cryptographically shredded within 30 calendar days, and written deletion certification is issued."
    )

    doc.add_heading("2. Business Continuity, Disaster Recovery & SLA", level=2)
    tbl = doc.add_table(rows=4, cols=2)
    tbl.rows[0].cells[0].text = "Resilience Control"
    tbl.rows[0].cells[1].text = "Verified Commitment"
    tbl.rows[1].cells[0].text = "Recovery Time Objective (RTO)"
    tbl.rows[1].cells[1].text = "2 hours across multi-AZ failover clusters tested quarterly."
    tbl.rows[2].cells[0].text = "Recovery Point Objective (RPO)"
    tbl.rows[2].cells[1].text = "15 minutes via continuous encrypted WAL point-in-time replication."
    tbl.rows[3].cells[0].text = "Contractual Availability SLA"
    tbl.rows[3].cells[1].text = "99.95% monthly uptime commitment backed by service credits."

    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def build_sample_questionnaire_xlsx_bytes() -> bytes:
    """Build a realistic incoming Acme Commercial Bank Security & RFP Excel questionnaire."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Security & Compliance RFP"

    headers = ["Ref ID", "Domain", "Question", "Vendor Response"]
    ws.append(headers)

    rows = [
        ("SEC-01", "Cryptography", "How is customer data encrypted at rest and in transit, including key rotation cadence?", ""),
        ("SEC-02", "Identity & IAM", "Does your platform support SAML 2.0 or OIDC Single Sign-On and mandatory phishing-resistant MFA?", ""),
        ("AUD-01", "Independent Audit", "Do you maintain a current SOC 2 Type II report, and what are your audit trust criteria?", ""),
        ("VUL-01", "Vulnerability Management", "How often do you perform third-party penetration testing, and what are your Critical/High remediation SLAs?", ""),
        ("PRV-01", "Privacy & GDPR", "Will you sign a GDPR Data Processing Addendum (DPA) with EU SCCs and support EU data residency?", ""),
        ("BCP-01", "Business Continuity", "What are your committed Recovery Time Objective (RTO), Recovery Point Objective (RPO), and uptime SLA?", ""),
        ("INC-01", "Incident Response", "Within how many hours do you notify enterprise customers of a confirmed security breach?", ""),
        ("CHG-01", "Change Management", "Describe your production code peer review and automated change control checks before deployment.", ""),
        ("REG-01", "Healthcare Compliance", "Will HarborVault execute a HIPAA Business Associate Agreement (BAA) for storing ePHI?", ""),
        ("GOV-01", "Government & Deployment", "Do you hold FedRAMP High Authorization or support an air-gapped on-premise deployment?", ""),
    ]
    for row in rows:
        ws.append(list(row))

    ws.column_dimensions["A"].width = 12
    ws.column_dimensions["B"].width = 24
    ws.column_dimensions["C"].width = 64
    ws.column_dimensions["D"].width = 58

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
