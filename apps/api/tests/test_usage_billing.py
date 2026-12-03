from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, timezone

import pytest

from app.services.usage_billing import (
    BillingRate,
    UsageBillingError,
    UsageRecord,
    aggregate_usage,
    quote_usage,
)


START = datetime(2026, 7, 1, tzinfo=UTC)
END = datetime(2026, 8, 1, tzinfo=UTC)


def test_usage_aggregation_is_half_open_deterministic_and_integer_exact():
    events = [
        UsageRecord("report", 2, 499, START, "use_1"),
        UsageRecord("analysis", 3, 125, START + timedelta(days=1), "use_2"),
        UsageRecord("report", 1, 750, END - timedelta(microseconds=1), "use_3"),
        UsageRecord("report", 999, 999, END, "use_outside"),
        UsageRecord("analysis", 999, 999, START - timedelta(microseconds=1), "use_before"),
    ]

    summary = aggregate_usage(events, START, END)

    assert [item.meter for item in summary.meters] == ["analysis", "report"]
    assert summary.totals == {"analysis": 3, "report": 3}
    assert summary.event_count == 3
    assert summary.total_quantity == 6
    assert summary.amount_paise == (3 * 125) + (2 * 499) + 750
    assert summary.as_api_dict() == {
        "period_start": START,
        "period_end": END,
        "totals": {"analysis": 3, "report": 3},
        "amount_paise": summary.amount_paise,
    }


def test_usage_aggregation_accepts_read_only_orm_shaped_objects_and_normalises_timezones():
    @dataclass
    class ORMEvent:
        public_id: str
        meter: str
        quantity: int
        unit_price_paise: int
        occurred_at: datetime

    ist = timezone(timedelta(hours=5, minutes=30))
    event = ORMEvent(
        public_id="use_orm-1",
        meter="api_call",
        quantity=4,
        unit_price_paise=25,
        occurred_at=(START + timedelta(hours=1)).astimezone(ist),
    )

    summary = aggregate_usage([event], START.astimezone(ist), END.astimezone(ist))

    assert summary.period_start == START
    assert summary.period_end == END
    assert summary.totals == {"api_call": 4}
    assert summary.amount_paise == 100


def test_duplicate_usage_is_rejected_by_default_or_explicitly_ignored():
    duplicate = UsageRecord("report", 1, 500, START, "use_same")

    with pytest.raises(UsageBillingError, match="Duplicate"):
        aggregate_usage([duplicate, duplicate], START, END)

    summary = aggregate_usage(
        [duplicate, duplicate],
        START,
        END,
        duplicate_policy="ignore",
    )
    assert summary.totals == {"report": 1}
    assert summary.event_count == 1
    assert summary.duplicate_count == 1
    assert summary.amount_paise == 500


@pytest.mark.parametrize(
    "record",
    [
        UsageRecord("Bad Meter", 1, 1, START, "use_1"),
        UsageRecord("report", -1, 1, START, "use_1"),
        UsageRecord("report", True, 1, START, "use_1"),
        UsageRecord("report", 1, -1, START, "use_1"),
        UsageRecord("report", 1, 1, START.replace(tzinfo=None), "use_1"),
        UsageRecord("report", 1, 1, START, "bad event id"),
    ],
)
def test_usage_aggregation_rejects_ambiguous_or_unsafe_records(record: UsageRecord):
    with pytest.raises(UsageBillingError):
        aggregate_usage([record], START, END)


def test_usage_aggregation_bounds_event_count_and_period():
    event = UsageRecord("report", 1, 1, START, "use_1")
    with pytest.raises(UsageBillingError, match="event count"):
        aggregate_usage([event, event], START, END, max_events=1, duplicate_policy="ignore")
    with pytest.raises(UsageBillingError, match="earlier"):
        aggregate_usage([], END, START)
    with pytest.raises(UsageBillingError, match="timezone-aware"):
        aggregate_usage([], START.replace(tzinfo=None), END)


def test_quote_usage_applies_included_allowances_and_integer_paise_rates():
    quote = quote_usage(
        {"report": 12, "api_call": 1_250},
        {
            "report": BillingRate("report", unit_price_paise=499, included_quantity=10),
            "api_call": BillingRate("api_call", unit_price_paise=2, included_quantity=1_000),
        },
    )

    assert [charge.meter for charge in quote.charges] == ["api_call", "report"]
    api_charge, report_charge = quote.charges
    assert api_charge.included_quantity == 1_000
    assert api_charge.billable_quantity == 250
    assert api_charge.amount_paise == 500
    assert report_charge.included_quantity == 10
    assert report_charge.billable_quantity == 2
    assert report_charge.amount_paise == 998
    assert quote.amount_paise == 1_498


def test_quote_usage_rejects_unknown_or_mismatched_rates_unless_explicitly_ignored():
    with pytest.raises(UsageBillingError, match="No billing rate"):
        quote_usage({"report": 1}, {})
    assert quote_usage({"report": 1}, {}, unknown_meter_policy="ignore").amount_paise == 0
    with pytest.raises(UsageBillingError, match="must match"):
        quote_usage(
            {"report": 1},
            {"report": BillingRate("analysis", unit_price_paise=1)},
        )
