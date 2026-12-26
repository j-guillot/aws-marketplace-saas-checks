"""Minimal Lambda handler for Marketplace SaaS notifications over SNS.

The order matters: check for the SNS handshake first, then parse JSON.

Set MARKETPLACE_TOPIC_ARN to the notification topic ARN for your listing.
The three functions marked "replace" are placeholders for your own code.
"""

import json
import os

from marketplace_saas_checks.entitlements import read_until_changed
from marketplace_saas_checks.sns_confirm import (
    handle_subscription_confirmation,
    is_subscription_confirmation,
)


def fetch_entitlement(customer_identifier: str, product_code: str):
    """Replace: read the customer's current entitlement from the Marketplace API."""
    raise NotImplementedError


def load_stored_entitlement(customer_identifier: str):
    """Replace: return the entitlement you currently have on file."""
    raise NotImplementedError


def store_entitlement(customer_identifier: str, value) -> None:
    """Replace: persist the new entitlement."""
    raise NotImplementedError


def handler(event, context):
    topic_arn = os.environ["MARKETPLACE_TOPIC_ARN"]
    processed = 0

    for record in event.get("Records", []):
        sns = record.get("Sns", {})

        # 1. The handshake. Its Message is prose, so it must never reach
        #    json.loads. A failed request raises, which makes SNS retry.
        if is_subscription_confirmation(sns):
            result = handle_subscription_confirmation(sns, topic_arn)
            print(f"sns confirmation: {result.status} {result.detail}".rstrip())
            continue

        # 2. A normal notification. Its Message is JSON in a string.
        try:
            message = json.loads(sns.get("Message", ""))
        except (json.JSONDecodeError, TypeError):
            print("unparseable message")
            continue
        if not isinstance(message, dict) or not message.get("customer-identifier"):
            print("message names no customer")
            continue

        customer = message["customer-identifier"]
        product = message.get("product-code", "")

        # 3. The notification says who changed, not what changed, and a read
        #    made right away can still return the old value. Re-read briefly.
        #    A periodic reconciliation of all customers is the real safety net.
        result = read_until_changed(
            lambda: fetch_entitlement(customer, product),
            load_stored_entitlement(customer),
        )
        if result.changed:
            store_entitlement(customer, result.value)
        processed += 1

    return {"processed": processed}
