"""Pure, integer-safe usage aggregation and plan-pricing helpers.

The helpers intentionally do not depend on SQLAlchemy.  ``UsageEvent`` ORM
instances can be passed read-only because they expose the same attributes as
``UsageRecord``.  Monetary values remain integer paise throughout.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, Protocol, runtime_checkable


_METER_RE = re.compile(r"^[a-z][a-z0-9_.-]{0,79}$")
_EVENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_MAX_EVENTS = 1_000_000
_MAX_QUANTITY = 10**12
_MAX_UNIT_PRICE_PAISE = 10**12
_MAX_AMOUNT_PAISE = 2**63 - 1


class UsageBillingError(ValueError):
    """Raised when usage records or pricing inputs are ambiguous or unsafe."""


@runtime_checkable
class UsageEventLike(Protocol):
    meter: str
    quantity: int
    unit_price_paise: int
    occurred_at: datetime


@dataclass(frozen=True, slots=True)
class UsageRecord:
    meter: str
    quantity: int
    unit_price_paise: int
    occurred_at: datetime
    event_id: str = ""


@dataclass(frozen=True, slots=True)
class MeterUsage:
    meter: str
    quantity: int
    event_count: int
    amount_paise: int


@dataclass(frozen=True, slots=True)
class UsageBillingSummary:
    period_start: datetime
    period_end: datetime
    meters: tuple[MeterUsage, ...]
    event_count: int
    duplicate_count: int
    total_quantity: int
    amount_paise: int

    @property
    def totals(self) -> dict[str, int]:
        return {item.meter: item.quantity for item in self.meters}

    def as_api_dict(self) -> dict[str, object]:
        """Return the shape consumed by ``UsageSummaryOut`` without importing it."""

        return {
            "period_start": self.period_start,
            "period_end": self.period_end,
            "totals": self.totals,
            "amount_paise": self.amount_paise,
        }


@dataclass(frozen=True, slots=True)
class BillingRate:
    meter: str
    unit_price_paise: int
    included_quantity: int = 0

    def __post_init__(self) -> None:
        _validate_meter(self.meter)
        _validate_nonnegative_int(
            self.unit_price_paise,
            "unit_price_paise",
            maximum=_MAX_UNIT_PRICE_PAISE,
        )
        _validate_nonnegative_int(
            self.included_quantity,
            "included_quantity",
            maximum=_MAX_QUANTITY,
        )


@dataclass(frozen=True, slots=True)
class MeterCharge:
    meter: str
    quantity: int
    included_quantity: int
    billable_quantity: int
    unit_price_paise: int
    amount_paise: int


@dataclass(frozen=True, slots=True)
class BillingQuote:
    charges: tuple[MeterCharge, ...]
    amount_paise: int


def _validate_meter(meter: object) -> str:
    if not isinstance(meter, str) or not _METER_RE.fullmatch(meter):
        raise UsageBillingError(
            "Meter names must start with a lowercase letter and contain at most 80 safe characters"
        )
    return meter


def _validate_nonnegative_int(value: object, name: str, *, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= maximum:
        raise UsageBillingError(f"{name} must be an integer between 0 and {maximum}")
    return value


def _aware_utc(value: object, name: str) -> datetime:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise UsageBillingError(f"{name} must be a timezone-aware datetime")
    return value.astimezone(UTC)


def _event_identifier(event: object) -> str:
    raw = getattr(event, "event_id", None)
    if raw is None or raw == "":
        raw = getattr(event, "public_id", "")
    if raw == "":
        return ""
    if not isinstance(raw, str) or not _EVENT_ID_RE.fullmatch(raw):
        raise UsageBillingError("Usage event ID is malformed")
    return raw


def _checked_add(left: int, right: int, name: str, *, maximum: int = _MAX_AMOUNT_PAISE) -> int:
    result = left + right
    if result > maximum:
        raise UsageBillingError(f"{name} exceeds the supported accounting range")
    return result


def aggregate_usage(
    events: Iterable[UsageEventLike],
    period_start: datetime,
    period_end: datetime,
    *,
    duplicate_policy: Literal["reject", "ignore"] = "reject",
    max_events: int = _MAX_EVENTS,
) -> UsageBillingSummary:
    """Aggregate events within the half-open UTC interval ``[start, end)``.

    When an event exposes ``event_id`` or the existing ORM's ``public_id``, the
    identifier is used for idempotency.  Duplicate billing is rejected by
    default and may be explicitly ignored for at-least-once event streams.
    """

    start = _aware_utc(period_start, "period_start")
    end = _aware_utc(period_end, "period_end")
    if start >= end:
        raise UsageBillingError("period_start must be earlier than period_end")
    if duplicate_policy not in {"reject", "ignore"}:
        raise UsageBillingError("duplicate_policy must be 'reject' or 'ignore'")
    if isinstance(max_events, bool) or not isinstance(max_events, int) or not 1 <= max_events <= _MAX_EVENTS:
        raise UsageBillingError(f"max_events must be between 1 and {_MAX_EVENTS}")

    quantities: dict[str, int] = {}
    amounts: dict[str, int] = {}
    counts: dict[str, int] = {}
    seen_ids: set[str] = set()
    duplicate_count = 0
    included_events = 0
    inspected_events = 0

    try:
        iterator = iter(events)
    except TypeError as exc:
        raise UsageBillingError("events must be iterable") from exc
    for event in iterator:
        inspected_events += 1
        if inspected_events > max_events:
            raise UsageBillingError("Usage event count exceeds the configured aggregation limit")
        try:
            meter = _validate_meter(event.meter)
            quantity = _validate_nonnegative_int(
                event.quantity,
                "quantity",
                maximum=_MAX_QUANTITY,
            )
            unit_price = _validate_nonnegative_int(
                event.unit_price_paise,
                "unit_price_paise",
                maximum=_MAX_UNIT_PRICE_PAISE,
            )
            occurred_at = _aware_utc(event.occurred_at, "occurred_at")
        except AttributeError as exc:
            raise UsageBillingError("Each usage event is missing required attributes") from exc
        event_id = _event_identifier(event)
        if event_id:
            if event_id in seen_ids:
                duplicate_count += 1
                if duplicate_policy == "reject":
                    raise UsageBillingError(f"Duplicate usage event ID: {event_id}")
                continue
            seen_ids.add(event_id)
        if not start <= occurred_at < end:
            continue

        line_amount = quantity * unit_price
        if line_amount > _MAX_AMOUNT_PAISE:
            raise UsageBillingError("Usage line amount exceeds the supported accounting range")
        quantities[meter] = _checked_add(
            quantities.get(meter, 0),
            quantity,
            "Meter quantity",
            maximum=_MAX_QUANTITY,
        )
        amounts[meter] = _checked_add(amounts.get(meter, 0), line_amount, "Meter amount")
        counts[meter] = counts.get(meter, 0) + 1
        included_events += 1

    meters = tuple(
        MeterUsage(
            meter=meter,
            quantity=quantities[meter],
            event_count=counts[meter],
            amount_paise=amounts[meter],
        )
        for meter in sorted(quantities)
    )
    total_quantity = 0
    total_amount = 0
    for item in meters:
        total_quantity = _checked_add(
            total_quantity,
            item.quantity,
            "Total quantity",
            maximum=_MAX_QUANTITY,
        )
        total_amount = _checked_add(total_amount, item.amount_paise, "Total amount")
    return UsageBillingSummary(
        period_start=start,
        period_end=end,
        meters=meters,
        event_count=included_events,
        duplicate_count=duplicate_count,
        total_quantity=total_quantity,
        amount_paise=total_amount,
    )


def quote_usage(
    quantities: Mapping[str, int],
    rates: Mapping[str, BillingRate],
    *,
    unknown_meter_policy: Literal["reject", "ignore"] = "reject",
) -> BillingQuote:
    """Apply included allowances and fixed per-unit rates using integer paise."""

    if not isinstance(quantities, Mapping) or not isinstance(rates, Mapping):
        raise UsageBillingError("quantities and rates must be mappings")
    if unknown_meter_policy not in {"reject", "ignore"}:
        raise UsageBillingError("unknown_meter_policy must be 'reject' or 'ignore'")

    normalised_rates: dict[str, BillingRate] = {}
    for key, rate in rates.items():
        meter = _validate_meter(key)
        if not isinstance(rate, BillingRate) or rate.meter != meter:
            raise UsageBillingError("Each billing-rate key must match its BillingRate meter")
        normalised_rates[meter] = rate

    normalised_quantities: dict[str, int] = {}
    for raw_meter, raw_quantity in quantities.items():
        meter = _validate_meter(raw_meter)
        quantity = _validate_nonnegative_int(raw_quantity, "quantity", maximum=_MAX_QUANTITY)
        normalised_quantities[meter] = quantity

    charges: list[MeterCharge] = []
    total_amount = 0
    for meter in sorted(normalised_quantities):
        quantity = normalised_quantities[meter]
        rate = normalised_rates.get(meter)
        if rate is None:
            if unknown_meter_policy == "ignore":
                continue
            raise UsageBillingError(f"No billing rate configured for meter: {meter}")
        billable = max(0, quantity - rate.included_quantity)
        amount = billable * rate.unit_price_paise
        if amount > _MAX_AMOUNT_PAISE:
            raise UsageBillingError("Meter charge exceeds the supported accounting range")
        total_amount = _checked_add(total_amount, amount, "Quoted total amount")
        charges.append(
            MeterCharge(
                meter=meter,
                quantity=quantity,
                included_quantity=min(quantity, rate.included_quantity),
                billable_quantity=billable,
                unit_price_paise=rate.unit_price_paise,
                amount_paise=amount,
            )
        )
    return BillingQuote(charges=tuple(charges), amount_paise=total_amount)
