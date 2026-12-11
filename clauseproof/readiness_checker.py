"""Free Homepage 'Security Questionnaire Readiness Checker' (SEO/GEO lead utility).

Parses pasted questions or real .xlsx / .csv / .docx questionnaires without signup,
maps every question to required compliance evidence artifacts, predicts SME abstentions,
and computes a 0-100 Readiness Score with exact missing-evidence fixes.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from .models import ParsedQuestion
from .questionnaire_parser import parse_pasted_questions, parse_questionnaire_upload

EVIDENCE_ARTIFACTS: dict[str, dict[str, str]] = {
    "encryption_policy": {
        "id": "encryption_policy",
        "label": "Encryption & KMS Policy (AES-256 / TLS 1.3)",
        "sme_role": "CISO / Security Engineering",
    },
    "iam_sso_policy": {
        "id": "iam_sso_policy",
        "label": "Access Control, SAML SSO & MFA Standard",
        "sme_role": "CISO / Security Engineering",
    },
    "soc2_type2": {
        "id": "soc2_type2",
        "label": "SOC 2 Type II Report",
        "sme_role": "Head of Compliance & Audit",
    },
    "iso_27001": {
        "id": "iso_27001",
        "label": "ISO/IEC 27001 Certificate",
        "sme_role": "Head of Compliance & Audit",
    },
    "pentest_report": {
        "id": "pentest_report",
        "label": "Annual Penetration Test & Vuln SLA Letter",
        "sme_role": "CISO / Security Engineering",
    },
    "dpa_gdpr": {
        "id": "dpa_gdpr",
        "label": "GDPR DPA, SCCs & Subprocessor List",
        "sme_role": "DPO / Legal Counsel",
    },
    "bcp_dr_plan": {
        "id": "bcp_dr_plan",
        "label": "BCP / Disaster Recovery Plan (RTO, RPO, SLA)",
        "sme_role": "VP Infrastructure & Reliability",
    },
    "incident_response": {
        "id": "incident_response",
        "label": "Incident Response Plan & Breach SLA",
        "sme_role": "CISO / Security Engineering",
    },
    "cyber_insurance": {
        "id": "cyber_insurance",
        "label": "Cyber Liability Insurance COI",
        "sme_role": "DPO / Legal Counsel",
    },
    "hipaa_baa": {
        "id": "hipaa_baa",
        "label": "HIPAA Business Associate Agreement (BAA)",
        "sme_role": "DPO / Legal Counsel",
    },
    "fedramp_pkg": {
        "id": "fedramp_pkg",
        "label": "FedRAMP / GovCloud Package",
        "sme_role": "Head of Compliance & Audit",
    },
}

DEFAULT_CHECKED_ARTIFACTS = [
    "encryption_policy",
    "iam_sso_policy",
    "soc2_type2",
    "pentest_report",
    "dpa_gdpr",
    "bcp_dr_plan",
    "incident_response",
]

READINESS_PRESETS: dict[str, dict[str, str]] = {
    "sig_lite": {
        "label": "Enterprise Bank SIG-Lite Sample (10 Qs)",
        "text": "\n".join([
            "1. How is customer data encrypted at rest and in transit, including KMS key rotation?",
            "2. Do you support SAML 2.0 Single Sign-On and mandatory phishing-resistant MFA?",
            "3. Do you maintain a current unqualified SOC 2 Type II report covering Security and Availability?",
            "4. How often do third-party CREST firms conduct penetration testing, and what are your Critical remediation SLAs?",
            "5. Will you execute a GDPR Data Processing Addendum (DPA) with EU Standard Contractual Clauses?",
            "6. What are your documented Recovery Time Objective (RTO) and Recovery Point Objective (RPO)?",
            "7. Within how many hours do you notify affected clients of a confirmed data breach?",
            "8. Do you hold ISO/IEC 27001 certification with an accredited registrar?",
            "9. What is your aggregate Cyber Liability Insurance policy limit and carrier?",
            "10. Do you hold FedRAMP Moderate or High Authorization for government workloads?",
        ]),
    },
    "healthcare_saas": {
        "label": "Healthcare & SaaS Vendor Risk (8 Qs)",
        "text": "\n".join([
            "1. Describe your AES-256 encryption and TLS 1.3 transport enforcement.",
            "2. Confirm whether role-based access control (RBAC) and SCIM deprovisioning are supported.",
            "3. Will you execute a HIPAA Business Associate Agreement (BAA) covering ePHI?",
            "4. Provide your annual penetration test cadence and High/Critical patch timelines.",
            "5. Confirm 30-day cryptographic deletion upon tenant contract termination.",
            "6. Provide your Cyber Liability Insurance Certificate of Insurance (COI).",
            "7. Describe your multi-AZ disaster recovery failover testing frequency.",
            "8. Confirm whether you support air-gapped on-premise deployment.",
        ]),
    },
    "gdpr_privacy": {
        "label": "EU GDPR & Procurement Tender (8 Qs)",
        "text": "\n".join([
            "1. Confirm EU data residency options (e.g., AWS eu-central-1) and backup pinning.",
            "2. Do you publish an up-to-date subprocessor register with 30-day advance notice?",
            "3. Is your SOC 2 Type II report verified within the last 12 months?",
            "4. What is your contractual monthly uptime SLA and incident notification window?",
            "5. Describe your immutable audit logging and SIEM retention duration.",
            "6. Do you hold ISO/IEC 42001 AI Management System certification?",
            "7. Do you provide source code escrow for enterprise continuity?",
            "8. Describe your employee SSO and MFA enforcement requirements.",
        ]),
    },
}

_DOMAIN_RULES: list[tuple[str, str, tuple[str, ...]]] = [
    ("HIPAA & Regulated Health", "hipaa_baa", ("hipaa", "baa", "ephi", "phi", "hitech")),
    ("FedRAMP & Sovereign Cloud", "fedramp_pkg", ("fedramp", "govcloud", "fips 140", "air-gapped", "on-premise")),
    ("Cyber Liability & Legal", "cyber_insurance", ("cyber insurance", "cyber liability", "coi", "coverage limit", "escrow", "indemnity")),
    ("ISO 27001 / Specialized Certs", "iso_27001", ("iso 27001", "iso/iec 27001", "iso 42001", "pci-dss", "soc 1")),
    ("SOC 2 & Independent Audit", "soc2_type2", ("soc 2", "soc2", "aicpa", "audit", "attestation")),
    ("Penetration Testing & Vulns", "pentest_report", ("penetration", "pentest", "vulnerability", "owasp", "sast", "remediation sla")),
    ("Cryptography & Key Mgmt", "encryption_policy", ("encrypt", "aes", "kms", "tls", "cipher", "key rotation", "cryptographic")),
    ("Identity, SSO & Logging", "iam_sso_policy", ("sso", "saml", "oidc", "mfa", "rbac", "scim", "siem", "audit log", "access control")),
    ("Privacy, GDPR & Erasure", "dpa_gdpr", ("gdpr", "dpa", "scc", "subprocessor", "residency", "deletion", "erasure", "privacy")),
    ("BCP / Disaster Recovery & SLA", "bcp_dr_plan", ("rto", "rpo", "disaster", "bcp", "backup", "uptime", "sla", "failover")),
    ("Incident & Breach Response", "incident_response", ("incident", "breach", "notification", "security alert")),
]


@dataclass
class ReadinessQuestionItem:
    external_id: str
    section_name: str
    question_text: str
    domain: str
    required_artifact: str
    required_artifact_label: str
    covered: bool
    predicted_outcome: str
    assigned_sme: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _classify_question(q_text: str, section_name: str) -> tuple[str, str]:
    hay = f"{section_name} {q_text}".lower()
    for domain, art_id, triggers in _DOMAIN_RULES:
        for trig in triggers:
            if len(trig) <= 4 and " " not in trig:
                if re.search(rf"(?<![a-z0-9]){re.escape(trig)}(?![a-z0-9])", hay):
                    return domain, art_id
            elif trig in hay:
                return domain, art_id
    return "General Security Policy", "encryption_policy"


def analyze_questionnaire_readiness(
    *,
    raw_text: str = "",
    filename: str = "",
    raw_bytes: bytes = b"",
    preset_id: str = "",
    available_artifacts: list[str] | None = None,
) -> dict[str, Any]:
    """Evaluate questionnaire readiness and abstention risks without signup."""
    checked = set(available_artifacts if available_artifacts is not None else DEFAULT_CHECKED_ARTIFACTS)

    source_name = "Pasted Questionnaire"
    questions: list[ParsedQuestion] = []

    if raw_bytes and filename:
        parsed = parse_questionnaire_upload(filename, raw_bytes)
        questions = parsed.questions
        source_name = parsed.source_filename
    elif preset_id and preset_id in READINESS_PRESETS:
        preset = READINESS_PRESETS[preset_id]
        questions = parse_pasted_questions(preset["text"])
        source_name = preset["label"]
    elif raw_text.strip():
        questions = parse_pasted_questions(raw_text)
        source_name = "Pasted Questions"
    else:
        preset = READINESS_PRESETS["sig_lite"]
        questions = parse_pasted_questions(preset["text"])
        source_name = preset["label"]

    if not questions:
        raise ValueError("No valid questions detected. Paste numbered questions or upload .xlsx / .csv / .docx.")

    items: list[ReadinessQuestionItem] = []
    domain_stats: dict[str, dict[str, Any]] = {}
    missing_counts: dict[str, int] = {}

    for pq in questions:
        domain, art_id = _classify_question(pq.question_text, pq.section_name)
        art_meta = EVIDENCE_ARTIFACTS[art_id]
        is_covered = art_id in checked
        if not is_covered:
            missing_counts[art_id] = missing_counts.get(art_id, 0) + 1

        d_entry = domain_stats.setdefault(
            domain,
            {"domain": domain, "total": 0, "covered": 0, "abstained": 0, "required_artifact": art_meta["label"]},
        )
        d_entry["total"] += 1
        if is_covered:
            d_entry["covered"] += 1
        else:
            d_entry["abstained"] += 1

        items.append(
            ReadinessQuestionItem(
                external_id=pq.external_id,
                section_name=pq.section_name,
                question_text=pq.question_text,
                domain=domain,
                required_artifact=art_id,
                required_artifact_label=art_meta["label"],
                covered=is_covered,
                predicted_outcome=(
                    "Supported — Cited Answer" if is_covered else "Evidence missing — assigned to SME"
                ),
                assigned_sme="" if is_covered else art_meta["sme_role"],
            )
        )

    total_q = len(items)
    covered_q = sum(1 for it in items if it.covered)
    abstained_q = total_q - covered_q
    score = round((covered_q / total_q) * 100) if total_q else 0

    if score >= 80:
        grade = "Audit-Ready"
    elif score >= 55:
        grade = "Review Recommended"
    else:
        grade = "High Abstention Risk"

    missing_artifacts = [
        {
            "artifact_id": art_id,
            "label": EVIDENCE_ARTIFACTS[art_id]["label"],
            "blocked_questions": cnt,
            "recommended_owner": EVIDENCE_ARTIFACTS[art_id]["sme_role"],
        }
        for art_id, cnt in sorted(missing_counts.items(), key=lambda kv: (-kv[1], kv[0]))
    ]

    manual_hours = round((total_q * 12.0) / 60.0, 1)
    clauseproof_minutes = max(2, round(total_q * 0.45))

    return {
        "source_name": source_name,
        "question_count": total_q,
        "readiness_score": score,
        "grade": grade,
        "predicted_cited_count": covered_q,
        "predicted_abstained_count": abstained_q,
        "manual_hours_estimate": manual_hours,
        "clauseproof_minutes_estimate": clauseproof_minutes,
        "missing_artifacts": missing_artifacts,
        "domain_breakdown": list(domain_stats.values()),
        "questions": [it.to_dict() for it in items[:25]],
    }
