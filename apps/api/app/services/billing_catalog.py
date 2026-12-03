from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import UsageEvent
from app.services.usage_billing import BillingRate, UsageRecord, aggregate_usage, quote_usage


@dataclass(frozen=True, slots=True)
class BillingPlan:
    code: str
    currency: str
    monthly_platform_fee_paise: int
    rates: dict[str, BillingRate]


PLANS: dict[str, BillingPlan] = {
    "pilot": BillingPlan(
        code="pilot",
        currency="INR",
        monthly_platform_fee_paise=4_900_000,
        rates={
            "readiness_analysis": BillingRate("readiness_analysis", 15_000, included_quantity=200),
            "document_page": BillingRate("document_page", 600, included_quantity=2_000),
            "annexure_export": BillingRate("annexure_export", 5_000, included_quantity=100),
            "webhook_delivery": BillingRate("webhook_delivery", 50, included_quantity=10_000),
        },
    ),
    "growth": BillingPlan(
        code="growth",
        currency="INR",
        monthly_platform_fee_paise=14_900_000,
        rates={
            "readiness_analysis": BillingRate("readiness_analysis", 10_000, included_quantity=1_500),
            "document_page": BillingRate("document_page", 400, included_quantity=20_000),
            "annexure_export": BillingRate("annexure_export", 3_000, included_quantity=1_000),
            "webhook_delivery": BillingRate("webhook_delivery", 25, included_quantity=100_000),
        },
    ),
    "enterprise": BillingPlan(
        code="enterprise",
        currency="INR",
        monthly_platform_fee_paise=39_900_000,
        rates={
            "readiness_analysis": BillingRate("readiness_analysis", 7_500, included_quantity=5_000),
            "document_page": BillingRate("document_page", 250, included_quantity=100_000),
            "annexure_export": BillingRate("annexure_export", 2_000, included_quantity=5_000),
            "webhook_delivery": BillingRate("webhook_delivery", 10, included_quantity=500_000),
        },
    ),
}


def plan_for(code: str) -> BillingPlan:
    return PLANS.get((code or "pilot").strip().lower(), PLANS["pilot"])


def meter_unit_price(plan_code: str, meter: str) -> int:
    rate = plan_for(plan_code).rates.get(meter)
    return rate.unit_price_paise if rate else 0


def quote_period(
    db: Session,
    *,
    tenant_id: int,
    plan_code: str,
    period_start: datetime,
    period_end: datetime,
    partner_account_id: int | None = None,
) -> dict[str, object]:
    plan = plan_for(plan_code)
    statement = select(UsageEvent).where(
        UsageEvent.tenant_id == tenant_id,
        UsageEvent.occurred_at >= period_start,
        UsageEvent.occurred_at < period_end,
    )
    if partner_account_id is not None:
        statement = statement.where(UsageEvent.partner_account_id == partner_account_id)
    events = list(db.scalars(statement))
    records = [
        UsageRecord(
            meter=event.meter,
            quantity=event.quantity,
            unit_price_paise=event.unit_price_paise,
            occurred_at=(
                event.occurred_at.replace(tzinfo=UTC)
                if event.occurred_at.tzinfo is None
                else event.occurred_at
            ),
            event_id=event.public_id,
        )
        for event in events
    ]
    summary = aggregate_usage(records, period_start, period_end, duplicate_policy="ignore")
    quote = quote_usage(summary.totals, plan.rates, unknown_meter_policy="ignore")
    return {
        "plan_code": plan.code,
        "currency": plan.currency,
        "period_start": summary.period_start,
        "period_end": summary.period_end,
        "monthly_platform_fee_paise": plan.monthly_platform_fee_paise,
        "usage_amount_paise": quote.amount_paise,
        "total_amount_paise": plan.monthly_platform_fee_paise + quote.amount_paise,
        "event_count": summary.event_count,
        "duplicate_count": summary.duplicate_count,
        "charges": [
            {
                "meter": charge.meter,
                "quantity": charge.quantity,
                "included_quantity": charge.included_quantity,
                "billable_quantity": charge.billable_quantity,
                "unit_price_paise": charge.unit_price_paise,
                "amount_paise": charge.amount_paise,
            }
            for charge in quote.charges
        ],
    }


__all__ = ["BillingPlan", "PLANS", "meter_unit_price", "plan_for", "quote_period"]
