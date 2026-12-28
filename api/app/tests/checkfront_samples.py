"""One Booking as Checkfront sends it: to the webhook, and from its API."""

SAMPLE_BOOKING = {
    "@attributes": {"version": "3.0", "host": "urbanaxes.checkfront.com"},
    "booking": {
        "@attributes": {"booking_id": "157"},
        "status": "PAID",
        "code": "KMVQ-060314",
        "start_date": "1394128800",
        "end_date": "1394128800",
        "customer": {
            "code": "BT5-386-579",
            "name": "Jordan Smith",
            "email": "jordan@example.com",
            "region": "MD",
            "address": "1 N Haven St",
            "city": "Baltimore",
            "country": "US",
            "phone": "240-555-0100",
            "postal_zip": "21224",
        },
        "fields": {
            "customer_name": "Jordan Smith",
            "customer_email": "jordan@example.com",
            "customer_region": "MD",
            "customer_address": "1 N Haven St",
            "customer_city": "Baltimore",
            "customer_country": "US",
            "customer_phone": "240-555-0100",
            "customer_postal_zip": "21224",
        },
        "order": {
            "items": {
                "item": {
                    "@attributes": {"line_id": "1", "item_id": "42"},
                    "start_date": "1394128800",
                    "end_date": "1394128800",
                    "sku": "private-event-2hr",
                    "status": "PAID",
                    "qty": "1",
                }
            }
        },
    },
}

API_INDEX_ENTRY = {
    "booking_id": 157,
    "code": "KMVQ-060314",
    "status_id": "PAID",
    "customer_name": "Jordan Smith",
    "customer_email": "jordan@example.com",
    "summary": "Private Event 2Hr",
    "date_desc": "Thu Jun 11, 2026",
}

API_BOOKING_DETAIL = {
    "booking/157": {
        **API_INDEX_ENTRY,
        "start_date": 1394128800,
        "fields": {"customer_name": "Jordan Smith"},
        "items": {
            "item": {
                "item_id": "42",
                "sku": "private-event-2hr",
                "qty": "1",
                "start_date": "1394128800",
            }
        },
    }
}
