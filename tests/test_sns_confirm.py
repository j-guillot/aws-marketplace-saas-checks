import http.server
import threading
import urllib.error

import pytest

from marketplace_saas_checks import events
from marketplace_saas_checks.sns_confirm import (
    ConfirmationError,
    default_http_get,
    handle_subscription_confirmation,
    is_subscription_confirmation,
    subscribe_url_problem,
)

TOPIC = "arn:aws:sns:us-east-1:000000000000:example-marketplace-topic"
GOOD_URL = "https://sns.us-east-1.amazonaws.com/?Action=ConfirmSubscription&Token=abc"


class FakeGet:
    def __init__(self, result=None, error=None):
        self.calls = []
        self.result = result
        self.error = error

    def __call__(self, url):
        self.calls.append(url)
        if self.error:
            raise self.error
        return self.result


def sns(**overrides):
    body = {"Type": "SubscriptionConfirmation", "TopicArn": TOPIC, "Message": "prose"}
    body.update(overrides)
    return body


@pytest.mark.parametrize("key", ["SubscribeURL", "SubscribeUrl"])
def test_confirms_with_either_key_spelling(key):
    get = FakeGet()
    result = handle_subscription_confirmation(sns(**{key: GOOD_URL}), TOPIC, http_get=get)
    assert result.confirmed and result.status == "confirmed"
    assert result.topic_arn == TOPIC
    assert get.calls == [GOOD_URL]


def test_accepts_full_record_or_inner_sns_dict():
    get = FakeGet()
    record = {"EventSource": "aws:sns", "Sns": sns(SubscribeUrl=GOOD_URL)}
    assert is_subscription_confirmation(record)
    assert handle_subscription_confirmation(record, TOPIC, http_get=get).confirmed
    assert get.calls == [GOOD_URL]


def test_generated_events_confirm_in_both_spellings():
    for spelling in ("lambda", "http"):
        get = FakeGet()
        record = events.confirmation_event(TOPIC, spelling=spelling)["Records"][0]
        assert handle_subscription_confirmation(record, TOPIC, http_get=get).confirmed
        assert get.calls == [events.subscribe_url(TOPIC)]


def test_is_subscription_confirmation():
    assert is_subscription_confirmation(sns())
    assert not is_subscription_confirmation({"Type": "Notification"})
    assert not is_subscription_confirmation({})
    assert not is_subscription_confirmation({"Sns": {"Type": "Notification"}})


def test_notification_is_not_acted_on():
    get = FakeGet()
    result = handle_subscription_confirmation(
        {"Type": "Notification", "TopicArn": TOPIC, "SubscribeUrl": GOOD_URL}, TOPIC, http_get=get
    )
    assert result.status == "not_a_confirmation" and not result.confirmed
    assert get.calls == []


def test_wrong_topic_rejected_without_fetch():
    get = FakeGet()
    other = TOPIC + "-other"
    result = handle_subscription_confirmation(
        sns(TopicArn=other, SubscribeUrl=GOOD_URL), TOPIC, http_get=get
    )
    assert result.status == "wrong_topic" and not result.confirmed
    assert result.topic_arn == other
    assert get.calls == []


def test_missing_topic_rejected():
    get = FakeGet()
    body = sns(SubscribeUrl=GOOD_URL)
    del body["TopicArn"]
    assert handle_subscription_confirmation(body, TOPIC, http_get=get).status == "wrong_topic"
    assert get.calls == []


def test_empty_expected_topic_is_a_configuration_error():
    with pytest.raises(ValueError):
        handle_subscription_confirmation(sns(TopicArn="", SubscribeUrl=GOOD_URL), "")


def test_missing_url_reports_keys_present():
    get = FakeGet()
    result = handle_subscription_confirmation(sns(SubscribeLink=GOOD_URL), TOPIC, http_get=get)
    assert result.status == "missing_url"
    assert result.keys == ("Message", "SubscribeLink", "TopicArn", "Type")
    assert "SubscribeLink" in result.detail
    assert get.calls == []


def test_empty_url_is_missing():
    result = handle_subscription_confirmation(sns(SubscribeUrl=""), TOPIC, http_get=FakeGet())
    assert result.status == "missing_url"


BAD_URLS = [
    "http://sns.us-east-1.amazonaws.com/?Action=ConfirmSubscription",
    "https://sns.us-east-1.amazonaws.com.evil.example/?Action=ConfirmSubscription",
    "https://evil.example/sns.us-east-1.amazonaws.com",
    "https://evil.example/?next=https://sns.us-east-1.amazonaws.com/",
    "https://sns.us-east-1.amazonaws.com@evil.example/",
    "https://user:pw@sns.us-east-1.amazonaws.com/",
    "https://evil.example#sns.us-east-1.amazonaws.com",
    "https://xsns.us-east-1.amazonaws.com/",
    "https://sns.us-east-1.amazonaws.com.evil.example",
    "https://sns.us-east-1.evil.example/amazonaws.com",
    "https://sns..amazonaws.com/",
    "https://sns.amazonaws.com/",
    "https://sns.us-east-1.amazonaws.com:8443/",
    "https://sns.us-east-1.amazonaws.com:notaport/",
    "https://sns.us-east-1.amazonaws.com\n.evil.example/",
    "https://sqs.us-east-1.amazonaws.com/",
    "https://169.254.169.254/latest/meta-data/",
    "https://[::1]/",
    "https://[bad/",
    "file:///etc/passwd",
    "ftp://sns.us-east-1.amazonaws.com/",
    "//sns.us-east-1.amazonaws.com/",
    "sns.us-east-1.amazonaws.com",
]


@pytest.mark.parametrize("url", BAD_URLS)
def test_bad_urls_rejected_without_fetch(url):
    get = FakeGet()
    result = handle_subscription_confirmation(sns(SubscribeUrl=url), TOPIC, http_get=get)
    assert result.status == "bad_url" and not result.confirmed
    assert get.calls == []
    assert subscribe_url_problem(url)


def test_bad_url_reports_host():
    result = handle_subscription_confirmation(
        sns(SubscribeUrl="https://sns.us-east-1.amazonaws.com.evil.example/x"),
        TOPIC,
        http_get=FakeGet(),
    )
    assert result.host == "sns.us-east-1.amazonaws.com.evil.example"


@pytest.mark.parametrize(
    "url",
    [
        GOOD_URL,
        "https://sns.eu-west-1.amazonaws.com/?Action=ConfirmSubscription",
        "https://SNS.US-EAST-1.AMAZONAWS.COM/?Action=ConfirmSubscription",
        "https://sns.us-east-1.amazonaws.com:443/?Action=ConfirmSubscription",
    ],
)
def test_good_urls_accepted(url):
    assert subscribe_url_problem(url) is None


def test_http_failure_raises_and_hides_the_token():
    get = FakeGet(error=OSError("boom Token=abc"))
    with pytest.raises(ConfirmationError) as info:
        handle_subscription_confirmation(sns(SubscribeUrl=GOOD_URL), TOPIC, http_get=get)
    assert isinstance(info.value.__cause__, OSError)
    assert "Token" not in str(info.value)
    assert get.calls == [GOOD_URL]


class _Resp:
    def __init__(self, status_code):
        self.status_code = status_code


@pytest.mark.parametrize("result", [403, 500, 302, _Resp(403), _Resp(500)])
def test_non_2xx_return_value_raises(result):
    with pytest.raises(ConfirmationError):
        handle_subscription_confirmation(
            sns(SubscribeUrl=GOOD_URL), TOPIC, http_get=FakeGet(result=result)
        )


@pytest.mark.parametrize("result", [None, 200, 204, _Resp(200), "ok", True])
def test_success_return_values(result):
    assert handle_subscription_confirmation(
        sns(SubscribeUrl=GOOD_URL), TOPIC, http_get=FakeGet(result=result)
    ).confirmed


def test_default_http_get_is_used_when_none_injected(monkeypatch):
    calls = []
    monkeypatch.setattr(
        "marketplace_saas_checks.sns_confirm.default_http_get", lambda url: calls.append(url) or 200
    )
    assert handle_subscription_confirmation(sns(SubscribeUrl=GOOD_URL), TOPIC).confirmed
    assert calls == [GOOD_URL]


# default_http_get against a loopback server: no traffic leaves the machine.


class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path == "/ok":
            self.send_response(200)
        elif self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/ok")
        else:
            self.send_response(403)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def loopback(monkeypatch):
    for name in ("http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("no_proxy", "*")
    server = http.server.HTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()


def test_default_http_get_ok(loopback):
    assert default_http_get(loopback + "/ok", timeout=5) == 200


def test_default_http_get_raises_on_403(loopback):
    with pytest.raises(urllib.error.HTTPError):
        default_http_get(loopback + "/denied", timeout=5)


def test_default_http_get_does_not_follow_redirects(loopback):
    with pytest.raises(urllib.error.HTTPError) as info:
        default_http_get(loopback + "/redirect", timeout=5)
    assert info.value.code == 302
