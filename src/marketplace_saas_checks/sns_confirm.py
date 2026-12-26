"""Answer the SNS subscription handshake from inside a Lambda function.

A Lambda subscription created in the same account as the topic is confirmed
automatically. When the topic owner, the subscriber and the account that owns
the function are different accounts, SNS sends a ``SubscriptionConfirmation``
message to the function instead and delivers nothing else until the function
answers it. This module answers it, with the guards that fetching a URL taken
from a message body needs.
"""

from __future__ import annotations

import re
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Optional
from urllib.parse import urlsplit

CONFIRMATION_TYPE = "SubscriptionConfirmation"

# The HTTP(S) delivery format spells the field "SubscribeURL". Inside a Lambda
# SNS event the same field is "SubscribeUrl". Read both.
SUBSCRIBE_URL_KEYS = ("SubscribeURL", "SubscribeUrl")

CONFIRMED = "confirmed"
NOT_A_CONFIRMATION = "not_a_confirmation"
WRONG_TOPIC = "wrong_topic"
MISSING_URL = "missing_url"
BAD_URL = "bad_url"

_SNS_HOST = re.compile(r"sns\.[a-z0-9-]+\.amazonaws\.com")


class ConfirmationError(RuntimeError):
    """The confirmation request failed.

    Let this propagate out of the Lambda handler. A failed invocation makes
    SNS retry the delivery, and confirming is the only thing that turns the
    subscription on.
    """


@dataclass(frozen=True)
class ConfirmResult:
    """Outcome of handling one SNS record.

    ``status`` is one of ``confirmed``, ``not_a_confirmation``, ``wrong_topic``,
    ``missing_url`` or ``bad_url``. Only ``confirmed`` means the subscription
    was switched on. The other statuses are returned, not raised, because a
    retry of the same message cannot fix them.
    """

    status: str
    topic_arn: str = ""
    detail: str = ""
    # Keys present on the record, filled in for ``missing_url`` so that a
    # change in the envelope can be diagnosed from one log line.
    keys: tuple[str, ...] = ()
    # Host of the rejected URL, filled in for ``bad_url``.
    host: str = ""

    @property
    def confirmed(self) -> bool:
        return self.status == CONFIRMED


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def default_http_get(url: str, timeout: float = 10.0) -> int:
    """GET ``url`` with the standard library and return the status code.

    Raises on any non-2xx response. Redirects are not followed: the host check
    in :func:`handle_subscription_confirmation` covers the first URL only, so
    a redirect is treated as a failure.
    """
    opener = urllib.request.build_opener(_NoRedirect)
    with opener.open(url, timeout=timeout) as response:
        return int(response.status)


def _sns_body(sns_record: dict) -> dict:
    """Accept either a full ``Records[]`` entry or its inner ``Sns`` dict."""
    inner = sns_record.get("Sns") if isinstance(sns_record, dict) else None
    if isinstance(inner, dict):
        return inner
    return sns_record if isinstance(sns_record, dict) else {}


def is_subscription_confirmation(sns_record: dict) -> bool:
    """True when the record is the SNS handshake, not a notification.

    Check this before parsing ``Message`` as JSON. The handshake's Message is
    a sentence of prose.
    """
    return _sns_body(sns_record).get("Type") == CONFIRMATION_TYPE


def subscribe_url_problem(url: str) -> Optional[str]:
    """Return why ``url`` must not be fetched, or None when it is acceptable.

    Acceptable means: https, host exactly ``sns.<region>.amazonaws.com``, no
    credentials in the URL and no explicit port other than 443.
    """
    try:
        parts = urlsplit(url)
        host = parts.hostname or ""
        port = parts.port
    except ValueError:
        return "URL does not parse"
    if parts.scheme != "https":
        return "scheme is not https"
    if parts.username is not None or parts.password is not None:
        return "URL carries credentials"
    if port not in (None, 443):
        return "unexpected port"
    if not _SNS_HOST.fullmatch(host):
        return "host is not sns.<region>.amazonaws.com"
    return None


def _status_code(result: Any) -> Optional[int]:
    if isinstance(result, bool):
        return None
    if isinstance(result, int):
        return result
    for attr in ("status_code", "status"):
        value = getattr(result, attr, None)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
    return None


def handle_subscription_confirmation(
    sns_record: dict,
    expected_topic_arn: str,
    *,
    http_get: Optional[Callable[[str], Any]] = None,
) -> ConfirmResult:
    """Confirm the subscription if, and only if, the record is safe to act on.

    ``sns_record`` is one entry of ``event["Records"]`` or its ``Sns`` dict.
    ``expected_topic_arn`` must come from your own configuration, never from
    the message.

    ``http_get`` is called with the URL. It should raise on failure. As a
    safety net, a returned int, or a returned object with an int
    ``status_code`` or ``status``, is checked and a non-2xx value raises.
    The default uses ``urllib`` and does not follow redirects.

    Returns a :class:`ConfirmResult`. Raises :class:`ConfirmationError` when
    the request itself fails, and ``ValueError`` when ``expected_topic_arn``
    is empty.
    """
    if not expected_topic_arn:
        raise ValueError("expected_topic_arn must be a non-empty topic ARN from configuration")

    sns = _sns_body(sns_record)
    topic_arn = str(sns.get("TopicArn") or "")

    if sns.get("Type") != CONFIRMATION_TYPE:
        return ConfirmResult(
            NOT_A_CONFIRMATION,
            topic_arn=topic_arn,
            detail=f"record Type is {sns.get('Type')!r}",
        )

    if topic_arn != expected_topic_arn:
        return ConfirmResult(
            WRONG_TOPIC,
            topic_arn=topic_arn,
            detail="TopicArn does not match the configured topic",
        )

    url = ""
    for key in SUBSCRIBE_URL_KEYS:
        value = sns.get(key)
        if isinstance(value, str) and value:
            url = value
            break
    if not url:
        keys = tuple(sorted(str(k) for k in sns))
        return ConfirmResult(
            MISSING_URL,
            topic_arn=topic_arn,
            detail="no SubscribeURL or SubscribeUrl; keys present: " + ",".join(keys),
            keys=keys,
        )

    problem = subscribe_url_problem(url)
    if problem:
        try:
            host = urlsplit(url).hostname or ""
        except ValueError:
            host = ""
        return ConfirmResult(BAD_URL, topic_arn=topic_arn, detail=problem, host=host)

    # The request is unauthenticated on purpose. The token in the URL is the
    # proof of intent. Error text below names the topic, never the URL, so the
    # token does not end up in logs.
    get = http_get if http_get is not None else default_http_get
    try:
        result = get(url)
    except Exception as exc:
        raise ConfirmationError(
            f"confirmation request for {topic_arn} failed: {type(exc).__name__}"
        ) from exc

    status = _status_code(result)
    if status is not None and not 200 <= status < 300:
        raise ConfirmationError(f"confirmation request for {topic_arn} returned HTTP {status}")

    return ConfirmResult(CONFIRMED, topic_arn=topic_arn)
