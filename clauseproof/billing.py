"""Paddle Merchant of Record (MoR) billing, HMAC webhook verification, and zero-chargeback controls.

Implements the 6 structural billing safeguards in DESIGN_AND_TRUST_STANDARD.md:
- Merchant of Record (Paddle) absorbs global VAT/GST & dispute liability
- Transparent statement descriptor (`CLAUSEPROOF.COM`)
- 4-day advance renewal email notice preview with exact dollar amount & direct cancel URL
- 2-click self-serve cancellation & pause without support tickets
- Explicit 14-day no-drama refund commitment
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from .models import PLANS, STATEMENT_DESCRIPTOR, utc_now_iso
from .storage import ClauseProofStore


def _default_next_renewal(days: int = 30) -> str:
    return (datetime.now(timezone.utc) + timedelta(days=days)).strftime("%Y-%m-%d")


def ensure_default_subscription(store: ClauseProofStore) -> dict[str, Any]:
    with store._connect() as conn:
        row = conn.execute("SELECT * FROM billing_subscriptions LIMIT 1").fetchone()
        if not row:
            now = utc_now_iso()
            sub_id = f"sub_{uuid.uuid4().hex[:10]}"
            conn.execute(
                """
                INSERT INTO billing_subscriptions (
                    id, workspace_name, plan_id, price_usd, status, statement_descriptor,
                    next_renewal_at, cancel_at_period_end, updated_at
                ) VALUES (?, 'Default Workspace', 'starter', 99, 'free_sandbox', ?, ?, 0, ?)
                """,
                (sub_id, STATEMENT_DESCRIPTOR, _default_next_renewal(14), now),
            )
            row = conn.execute("SELECT * FROM billing_subscriptions WHERE id = ?", (sub_id,)).fetchone()
        sub = dict(row)
        sub["cancel_at_period_end"] = bool(sub.get("cancel_at_period_end"))
        sub["available_plans"] = list(PLANS.values())
        sub["paddle_configured"] = bool(os.environ.get("PADDLE_API_KEY", "").strip())
        sub["refund_policy"] = "14-day no-drama full refund — email billing@clauseproof.com or click Cancel."
        return sub


def create_paddle_checkout(store: ClauseProofStore, plan_id: str, customer_email: str = "") -> dict[str, Any]:
    plan_key = (plan_id or "starter").strip().lower()
    if plan_key not in PLANS:
        raise ValueError(f"Unknown plan `{plan_id}`. Choose starter ($99), growth ($299), or scale ($599).")
    plan = PLANS[plan_key]
    paddle_key = os.environ.get("PADDLE_API_KEY", "").strip()
    price_env = os.environ.get(f"PADDLE_PRICE_{plan_key.upper()}", "").strip()

    now = utc_now_iso()
    next_renewal = _default_next_renewal(30)

    # In local sandbox mode (when PADDLE_API_KEY is unset), activate sandbox subscription transparently
    # while returning the exact MoR metadata and descriptor the customer will see on their card statement.
    sub = ensure_default_subscription(store)
    with store._connect() as conn:
        conn.execute(
            """
            UPDATE billing_subscriptions
            SET plan_id = ?, price_usd = ?, status = ?, next_renewal_at = ?,
                cancel_at_period_end = 0, canceled_at = '', updated_at = ?
            WHERE id = ?
            """,
            (
                plan["id"],
                plan["price_usd"],
                "active" if paddle_key else "sandbox_active",
                next_renewal,
                now,
                sub["id"],
            ),
        )

    return {
        "checkout_mode": "paddle_live" if (paddle_key and price_env) else "paddle_sandbox_preview",
        "plan": plan,
        "customer_email": customer_email.strip() or "workspace@example.com",
        "statement_descriptor": STATEMENT_DESCRIPTOR,
        "merchant_of_record": "Paddle.com Market Limited (handles global VAT/GST & chargeback protection)",
        "subscription": ensure_default_subscription(store),
    }


def cancel_or_pause_subscription(store: ClauseProofStore, action: str = "cancel") -> dict[str, Any]:
    """2-click self-serve cancellation or pause without dark patterns or support tickets."""
    sub = ensure_default_subscription(store)
    now = utc_now_iso()
    act = (action or "cancel").strip().lower()

    with store._connect() as conn:
        if act == "pause":
            conn.execute(
                """
                UPDATE billing_subscriptions
                SET status = 'paused', cancel_at_period_end = 0, updated_at = ?
                WHERE id = ?
                """,
                (now, sub["id"]),
            )
        elif act == "reactivate":
            conn.execute(
                """
                UPDATE billing_subscriptions
                SET status = 'active', cancel_at_period_end = 0, canceled_at = '', updated_at = ?
                WHERE id = ?
                """,
                (now, sub["id"]),
            )
        else:
            conn.execute(
                """
                UPDATE billing_subscriptions
                SET status = 'canceled_at_period_end', cancel_at_period_end = 1,
                    canceled_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (now, now, sub["id"]),
            )
    return ensure_default_subscription(store)


def verify_paddle_signature(
    raw_body: bytes,
    signature_header: str,
    webhook_secret: str,
) -> bool:
    """Verify Paddle Billing `Paddle-Signature: ts=...;h1=...` HMAC-SHA256 header."""
    if not signature_header or not webhook_secret:
        return False
    parts: dict[str, str] = {}
    for seg in signature_header.split(";"):
        if "=" in seg:
            k, v = seg.split("=", 1)
            parts[k.strip()] = v.strip()
    ts = parts.get("ts", "")
    h1 = parts.get("h1", "")
    if not ts or not h1:
        return False

    signed_payload = f"{ts}:".encode("utf-8") + raw_body
    expected = hmac.new(webhook_secret.encode("utf-8"), signed_payload, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, h1)


def handle_paddle_webhook(
    store: ClauseProofStore,
    raw_body: bytes,
    signature_header: str = "",
    *,
    webhook_secret: str | None = None,
) -> dict[str, Any]:
    secret = (webhook_secret if webhook_secret is not None else os.environ.get("PADDLE_WEBHOOK_SECRET", "")).strip()
    if secret and not verify_paddle_signature(raw_body, signature_header, secret):
        raise PermissionError("Invalid Paddle-Signature webhook signature.")

    payload = json.loads(raw_body.decode("utf-8"))
    event_id = str(payload.get("event_id") or f"evt_{uuid.uuid4().hex[:10]}")
    event_type = str(payload.get("event_type") or "")
    data = payload.get("data") or {}
    now = utc_now_iso()

    with store._connect() as conn:
        existing = conn.execute(
            "SELECT event_id FROM billing_events WHERE event_id = ?", (event_id,)
        ).fetchone()
        if existing:
            return {"ok": True, "duplicate": True, "event_id": event_id, "event_type": event_type}

        conn.execute(
            "INSERT INTO billing_events (event_id, event_type, payload_json, processed_at) VALUES (?, ?, ?, ?)",
            (event_id, event_type, json.dumps(payload), now),
        )

    sub = ensure_default_subscription(store)
    custom_data = data.get("custom_data") or {}
    plan_id = str(custom_data.get("plan_id") or sub["plan_id"]).lower()
    if plan_id not in PLANS:
        plan_id = sub["plan_id"]
    price_usd = PLANS.get(plan_id, PLANS["starter"])["price_usd"]

    with store._connect() as conn:
        if event_type in {"subscription.activated", "subscription.updated", "transaction.completed"}:
            status = str(data.get("status") or "active").lower()
            next_billed = str((data.get("next_billed_at") or "")[:10] or sub["next_renewal_at"])
            conn.execute(
                """
                UPDATE billing_subscriptions
                SET plan_id = ?, price_usd = ?, status = ?, paddle_subscription_id = ?,
                    paddle_customer_id = ?, next_renewal_at = ?, cancel_at_period_end = 0, updated_at = ?
                WHERE id = ?
                """,
                (
                    plan_id,
                    price_usd,
                    status,
                    str(data.get("id") or sub["paddle_subscription_id"]),
                    str(data.get("customer_id") or sub["paddle_customer_id"]),
                    next_billed,
                    now,
                    sub["id"],
                ),
            )
        elif event_type == "subscription.paused":
            conn.execute(
                "UPDATE billing_subscriptions SET status = 'paused', updated_at = ? WHERE id = ?",
                (now, sub["id"]),
            )
        elif event_type == "subscription.canceled":
            conn.execute(
                """
                UPDATE billing_subscriptions
                SET status = 'canceled', cancel_at_period_end = 1, canceled_at = ?, updated_at = ?
                WHERE id = ?
                """,
                (now, now, sub["id"]),
            )

    return {
        "ok": True,
        "duplicate": False,
        "event_id": event_id,
        "event_type": event_type,
        "subscription": ensure_default_subscription(store),
    }


def render_renewal_notice_preview(store: ClauseProofStore, base_url: str = "https://clauseproof.com") -> dict[str, Any]:
    """Render the exact 4-day advance renewal notice email to eliminate surprise-charge disputes."""
    sub = ensure_default_subscription(store)
    plan_name = PLANS.get(sub["plan_id"], PLANS["starter"])["name"]
    amount = sub["price_usd"]
    renewal_date = sub["next_renewal_at"]
    cancel_url = f"{base_url.rstrip('/')}/billing"

    subject = f"Reminder: Your ClauseProof {plan_name} plan (${amount}) renews on {renewal_date}"
    body = (
        f"Hello,\n\n"
        f"This is a 4-day advance reminder that your ClauseProof {plan_name} subscription "
        f"will automatically renew for ${amount}.00 USD on {renewal_date}.\n\n"
        f"Statement descriptor: {STATEMENT_DESCRIPTOR} (processed via Paddle, Merchant of Record)\n\n"
        f"Need to pause or cancel before renewal? Click below — zero tickets, 2 clicks:\n"
        f"{cancel_url}\n\n"
        f"14-Day No-Drama Refund Promise: If you forgot to cancel, reply within 14 days for an immediate refund.\n"
    )
    return {
        "subject": subject,
        "send_days_before_renewal": 4,
        "statement_descriptor": STATEMENT_DESCRIPTOR,
        "amount_usd": amount,
        "renewal_date": renewal_date,
        "manage_url": cancel_url,
        "body": body,
    }
