"""Sample Lambda SNS events for tests.

These are constructed from the field names described in the README, not
captured from a live delivery. Every value is a placeholder.
"""

from __future__ import annotations

import json
from typing import Optional
from urllib.parse import urlencode

EXAMPLE_TOKEN = "EXAMPLETOKEN0000000000000000000000000000"
_MESSAGE_ID = "00000000-0000-4000-8000-000000000000"
_TIMESTAMP = "1970-01-01T00:00:00.000Z"

_URL_KEYS = {
    # Spelling inside a Lambda SNS event.
    "lambda": ("SubscribeUrl", "SigningCertUrl", "UnsubscribeUrl"),
    # Spelling in the HTTP(S) delivery format.
    "http": ("SubscribeURL", "SigningCertURL", "UnsubscribeURL"),
}


def region_of(arn: str, default: str = "us-east-1") -> str:
    parts = arn.split(":")
    return parts[3] if len(parts) >= 6 and parts[3] else default


def subscribe_url(topic_arn: str, *, scheme: str = "https", host: Optional[str] = None) -> str:
    host = host or f"sns.{region_of(topic_arn)}.amazonaws.com"
    query = urlencode(
        {"Action": "ConfirmSubscription", "TopicArn": topic_arn, "Token": EXAMPLE_TOKEN}
    )
    return f"{scheme}://{host}/?{query}"


def _record(topic_arn: str, sns: dict) -> dict:
    return {
        "Records": [
            {
                "EventSource": "aws:sns",
                "EventVersion": "1.0",
                "EventSubscriptionArn": f"{topic_arn}:{_MESSAGE_ID}",
                "Sns": sns,
            }
        ]
    }


def confirmation_event(
    topic_arn: str,
    *,
    spelling: str = "lambda",
    url: Optional[str] = None,
) -> dict:
    """A ``SubscriptionConfirmation`` as a Lambda function receives it."""
    subscribe_key, cert_key, _ = _URL_KEYS[spelling]
    region = region_of(topic_arn)
    return _record(
        topic_arn,
        {
            "Type": "SubscriptionConfirmation",
            "MessageId": _MESSAGE_ID,
            "TopicArn": topic_arn,
            "Subject": None,
            "Message": (
                f"You have chosen to subscribe to the topic {topic_arn}.\n"
                "To confirm the subscription, visit the SubscribeURL included in this message."
            ),
            "Timestamp": _TIMESTAMP,
            "SignatureVersion": "1",
            "Signature": "EXAMPLE",
            cert_key: f"https://sns.{region}.amazonaws.com/SimpleNotificationService-EXAMPLE.pem",
            subscribe_key: url or subscribe_url(topic_arn),
            "Token": EXAMPLE_TOKEN,
            "MessageAttributes": {},
        },
    )


def entitlement_notification_event(
    topic_arn: str,
    *,
    action: str = "entitlement-updated",
    customer_identifier: str = "EXAMPLE-CUSTOMER-ID",
    product_code: str = "EXAMPLE-PRODUCT-CODE",
    spelling: str = "lambda",
) -> dict:
    """A normal notification. Its Message is a JSON document in a string."""
    _, cert_key, unsubscribe_key = _URL_KEYS[spelling]
    region = region_of(topic_arn)
    return _record(
        topic_arn,
        {
            "Type": "Notification",
            "MessageId": _MESSAGE_ID,
            "TopicArn": topic_arn,
            "Subject": None,
            "Message": json.dumps(
                {
                    "action": action,
                    "customer-identifier": customer_identifier,
                    "product-code": product_code,
                }
            ),
            "Timestamp": _TIMESTAMP,
            "SignatureVersion": "1",
            "Signature": "EXAMPLE",
            cert_key: f"https://sns.{region}.amazonaws.com/SimpleNotificationService-EXAMPLE.pem",
            unsubscribe_key: (
                f"https://sns.{region}.amazonaws.com/?Action=Unsubscribe"
                f"&SubscriptionArn={topic_arn}:{_MESSAGE_ID}"
            ),
            "MessageAttributes": {},
        },
    )
