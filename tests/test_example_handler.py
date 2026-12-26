import pytest

from examples import handler as example
from examples import naive_handler
from marketplace_saas_checks import events
from marketplace_saas_checks.sns_confirm import ConfirmationError

TOPIC = "arn:aws:sns:us-east-1:000000000000:example-marketplace-topic"


@pytest.fixture(autouse=True)
def env(monkeypatch):
    monkeypatch.setenv("MARKETPLACE_TOPIC_ARN", TOPIC)


def test_confirmation_is_answered_before_json_parsing(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "marketplace_saas_checks.sns_confirm.default_http_get", lambda url: calls.append(url) or 200
    )
    assert example.handler(events.confirmation_event(TOPIC), None) == {"processed": 0}
    assert calls == [events.subscribe_url(TOPIC)]


def test_failed_confirmation_fails_the_invocation(monkeypatch):
    def fail(url):
        raise OSError("down")

    monkeypatch.setattr("marketplace_saas_checks.sns_confirm.default_http_get", fail)
    with pytest.raises(ConfirmationError):
        example.handler(events.confirmation_event(TOPIC), None)


def test_notification_rereads_until_the_value_changes(monkeypatch):
    reads = iter(["starter", "team"])
    stored = {}
    monkeypatch.setattr(example, "fetch_entitlement", lambda customer, product: next(reads))
    monkeypatch.setattr(example, "load_stored_entitlement", lambda customer: "starter")
    monkeypatch.setattr(example, "store_entitlement", stored.__setitem__)
    monkeypatch.setattr("time.sleep", lambda seconds: None)
    monkeypatch.setattr(
        example,
        "read_until_changed",
        lambda fetch, current: __import__(
            "marketplace_saas_checks"
        ).read_until_changed(fetch, current, sleep=lambda s: None),
    )
    result = example.handler(events.entitlement_notification_event(TOPIC), None)
    assert result == {"processed": 1}
    assert stored == {"EXAMPLE-CUSTOMER-ID": "team"}


def test_naive_handler_drops_the_confirmation(capsys):
    assert naive_handler.handler(events.confirmation_event(TOPIC), None) == {"processed": 0}
    assert "unparseable" in capsys.readouterr().out
