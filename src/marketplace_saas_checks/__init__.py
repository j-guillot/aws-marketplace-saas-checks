"""Health checks and helpers for AWS Marketplace SaaS notifications over SNS."""

from .entitlements import ReadResult, read_until_changed
from .sns_confirm import (
    ConfirmationError,
    ConfirmResult,
    handle_subscription_confirmation,
    is_subscription_confirmation,
)

__version__ = "0.1.0"

__all__ = [
    "ConfirmResult",
    "ConfirmationError",
    "ReadResult",
    "handle_subscription_confirmation",
    "is_subscription_confirmation",
    "read_until_changed",
]
