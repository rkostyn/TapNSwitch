"""Turn a TripWorks manifest row into the booking shape the floor already imports."""
from datetime import datetime

from app.integrations.checkfront.models import CheckfrontBooking


def _text(value) -> str:
    return str(value).strip() if value else ""


def guest_names(order: dict, field_keys: list[str] | None = None) -> list[str]:
    """Names on one trip order: each guest, then custom fields, then the lead booker."""
    keys = {key.casefold() for key in (field_keys or []) if key.strip()}
    names: list[str] = []
    for booking in order.get("bookings") or []:
        if not isinstance(booking, dict):
            continue
        name = _text(booking.get("guest_name"))
        if not name and keys:
            for field in booking.get("custom_field_values") or []:
                if not isinstance(field, dict):
                    continue
                slug = _text(field.get("field_slug")).casefold()
                title = _text(field.get("field_title")).casefold()
                if slug in keys or title in keys:
                    name = _text(field.get("value"))
                    if name:
                        break
        if name:
            names.append(name)
    if names:
        return names
    customer = order.get("customer") or {}
    if isinstance(customer, dict):
        lead = " ".join(part for part in (_text(customer.get("first_name")), _text(customer.get("last_name"))) if part)
        if lead:
            return [lead]
    return []


def manifest_order_to_booking(order: dict, field_keys: list[str] | None = None) -> CheckfrontBooking | None:
    """One trip order (one activity at one time) becomes one Booking. Cancelled rows are skipped."""
    if not isinstance(order, dict):
        return None
    if _text(order.get("status")).casefold() == "cancelled":
        return None
    booking_id = _text(order.get("id"))
    if not booking_id:
        return None
    names = guest_names(order, field_keys)
    code = _text(order.get("confirmation_code")) or booking_id[:8]
    experience = _text(order.get("experience_name"))
    start = _text(order.get("start_time"))
    start_date = None
    if start:
        try:
            start_date = datetime.fromisoformat(start)
        except ValueError:
            start_date = None
    try:
        qty = int(order.get("guest_count") or 0)
    except (TypeError, ValueError):
        qty = 0
    return CheckfrontBooking(
        booking_id=booking_id,
        code=code,
        # The floor accepts Checkfront statuses. A booked TripWorks row is a confirmed Booking.
        status="PAID",
        customer_name=names[0] if names else "",
        start_date=start_date,
        item_skus=[experience] if experience else [],
        qty=qty or len(names) or 1,
        extra_player_names=names[1:],
        summary=experience or None,
    )
