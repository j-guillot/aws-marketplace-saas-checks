"""Read the confirmation state of SNS subscriptions.

Takes an SNS client (boto3) as an argument and never creates one, so this
module imports without boto3 installed.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterator, Optional

# ListSubscriptionsByTopic puts this literal string where the subscription ARN
# would be for a subscription that has not been confirmed.
PENDING_ARN = "PendingConfirmation"

ACCESS_DENIED_CODES = frozenset({"AuthorizationError", "AccessDenied", "AccessDeniedException"})


class AccessDeniedError(Exception):
    """The caller is not allowed to make this SNS call."""


@dataclass(frozen=True)
class SubscriptionStatus:
    subscription_arn: str
    protocol: str = ""
    endpoint: str = ""
    # True or False when known, None when it could not be determined.
    pending: Optional[bool] = None
    # "list" for ListSubscriptionsByTopic, "attributes" for
    # GetSubscriptionAttributes, "argument" when no call was needed.
    source: str = ""
    error: str = ""


def is_pending_arn(subscription_arn: str) -> bool:
    return subscription_arn.strip() == PENDING_ARN


def error_code(exc: BaseException) -> str:
    response = getattr(exc, "response", None)
    if isinstance(response, dict):
        return str(response.get("Error", {}).get("Code", ""))
    return ""


def list_topic_subscriptions(client: Any, topic_arn: str) -> Iterator[SubscriptionStatus]:
    """Yield every subscription on the topic visible to the caller.

    Follows ``NextToken`` to the end. Raises :class:`AccessDeniedError` when
    the caller may not list the topic's subscriptions.
    """
    token: Optional[str] = None
    while True:
        kwargs = {"TopicArn": topic_arn}
        if token:
            kwargs["NextToken"] = token
        try:
            page = client.list_subscriptions_by_topic(**kwargs)
        except Exception as exc:
            if error_code(exc) in ACCESS_DENIED_CODES:
                raise AccessDeniedError(str(exc)) from exc
            raise
        for sub in page.get("Subscriptions", []):
            arn = str(sub.get("SubscriptionArn", ""))
            yield SubscriptionStatus(
                subscription_arn=arn,
                protocol=str(sub.get("Protocol", "")),
                endpoint=str(sub.get("Endpoint", "")),
                pending=is_pending_arn(arn),
                source="list",
            )
        token = page.get("NextToken")
        if not token:
            return


def get_subscription_status(client: Any, subscription_arn: str) -> SubscriptionStatus:
    """Check one subscription with GetSubscriptionAttributes.

    Never raises for an AWS error: the error is returned on the status with
    ``pending=None`` so that one bad ARN does not hide the others.
    """
    if is_pending_arn(subscription_arn):
        return SubscriptionStatus(subscription_arn=PENDING_ARN, pending=True, source="argument")
    try:
        response = client.get_subscription_attributes(SubscriptionArn=subscription_arn)
    except Exception as exc:
        code = error_code(exc)
        return SubscriptionStatus(
            subscription_arn=subscription_arn,
            source="attributes",
            error=f"{code}: {exc}" if code else f"{type(exc).__name__}: {exc}",
        )
    attributes = response.get("Attributes", {})
    raw = attributes.get("PendingConfirmation")
    pending = None if raw is None else str(raw).strip().lower() == "true"
    return SubscriptionStatus(
        subscription_arn=subscription_arn,
        protocol=str(attributes.get("Protocol", "")),
        endpoint=str(attributes.get("Endpoint", "")),
        pending=pending,
        source="attributes",
        error="" if raw is not None else "response has no PendingConfirmation attribute",
    )
