import json
import socket
import urllib.request

import pytest

from marketplace_saas_checks import events, simulate
from marketplace_saas_checks.cli import main
from marketplace_saas_checks.sns_confirm import handle_subscription_confirmation

TOPIC = "arn:aws:sns:us-east-1:000000000000:example-marketplace-topic"


def good_handler(event, context):
    for record in event["Records"]:
        handle_subscription_confirmation(record, TOPIC)
    return {"ok": True}


def naive_handler(event, context):
    for record in event["Records"]:
        try:
            json.loads(record["Sns"]["Message"])
        except json.JSONDecodeError:
            pass
    return {"processed": 0}


def lambda_spelling_blind_handler(event, context):
    for record in event["Records"]:
        sns = record["Sns"]
        if sns["Type"] == "SubscriptionConfirmation" and sns.get("SubscribeURL"):
            urllib.request.urlopen(sns["SubscribeURL"])


def unguarded_handler(event, context):
    for record in event["Records"]:
        sns = record["Sns"]
        urllib.request.urlopen(sns.get("SubscribeURL") or sns.get("SubscribeUrl"))


def crashing_handler(event, context):
    raise KeyError("settings")


def raw_socket_handler(event, context):
    socket.create_connection(("sns.us-east-1.amazonaws.com", 443), timeout=1)


def by_name(results):
    return {r.name.split(",")[0] + ("/http" if "SubscribeURL" in r.name else ""): r for r in results}


def test_good_handler_passes_everything():
    results = simulate.run_scenarios(good_handler, TOPIC)
    assert len(results) == 5
    assert all(r.passed for r in results), results


def test_naive_handler_fails_both_confirmations():
    results = simulate.run_scenarios(naive_handler, TOPIC)
    assert [r.passed for r in results] == [False, False, True, True, True]
    assert "without attempting to confirm" in results[0].detail


def test_handler_reading_only_http_spelling_fails_lambda_spelling():
    results = simulate.run_scenarios(lambda_spelling_blind_handler, TOPIC, include_guards=False)
    assert [r.passed for r in results] == [False, True]


def test_unguarded_handler_fails_the_guards():
    results = simulate.run_scenarios(unguarded_handler, TOPIC)
    assert [r.passed for r in results] == [True, True, False, False, False]
    assert "should have refused" in results[3].detail


def test_crashing_handler_reported():
    results = simulate.run_scenarios(crashing_handler, TOPIC, include_guards=False)
    assert not results[0].passed and "KeyError" in results[0].detail


def test_unstubbed_client_is_blocked_and_counted_as_an_attempt():
    results = simulate.run_scenarios(raw_socket_handler, TOPIC, include_guards=False)
    assert results[0].passed and "blocked" in results[0].detail


def test_stub_blocks_sockets_and_restores_them():
    original_open = urllib.request.OpenerDirector.open
    original_connect = socket.socket.connect
    recorder = simulate.Recorder()
    with simulate.stub_http(recorder):
        with pytest.raises(simulate.NetworkBlocked):
            socket.getaddrinfo("example.invalid", 443)
        with pytest.raises(simulate.NetworkBlocked):
            socket.socket().connect(("192.0.2.1", 443))
        with urllib.request.urlopen("https://example.invalid/x") as response:
            assert response.status == 200
    assert recorder.urls == ["https://example.invalid/x"]
    assert recorder.blocked_hosts == ["example.invalid", "192.0.2.1"]
    assert urllib.request.OpenerDirector.open is original_open
    assert socket.socket.connect is original_connect


def test_requests_is_stubbed():
    requests = pytest.importorskip("requests")

    def handler(event, context):
        sns = event["Records"][0]["Sns"]
        requests.get(sns.get("SubscribeUrl") or sns["SubscribeURL"], timeout=5).raise_for_status()

    results = simulate.run_scenarios(handler, TOPIC, include_guards=False)
    assert [r.detail for r in results] == ["fetched the subscribe URL"] * 2


def test_httpx_is_stubbed():
    httpx = pytest.importorskip("httpx")

    def handler(event, context):
        sns = event["Records"][0]["Sns"]
        httpx.get(sns.get("SubscribeUrl") or sns["SubscribeURL"], timeout=5).raise_for_status()

    results = simulate.run_scenarios(handler, TOPIC, include_guards=False)
    assert [r.detail for r in results] == ["fetched the subscribe URL"] * 2


def test_load_handler_errors():
    with pytest.raises(ValueError):
        simulate.load_handler("no_colon")
    with pytest.raises(ModuleNotFoundError):
        simulate.load_handler("no_such_module_xyz:handler")
    with pytest.raises(AttributeError):
        simulate.load_handler("json:no_such_function")


def test_cli_simulate_example_handler(monkeypatch, capsys):
    monkeypatch.setenv("MARKETPLACE_TOPIC_ARN", TOPIC)
    code = main(["simulate-confirmation", "--handler", "examples.handler:handler", "--topic-arn", TOPIC])
    out = capsys.readouterr().out
    assert code == 0, out
    assert "5 of 5 checks passed" in out


def test_cli_simulate_naive_handler(capsys):
    code = main(
        ["simulate-confirmation", "--handler", "examples.naive_handler:handler", "--topic-arn", TOPIC]
    )
    out = capsys.readouterr().out
    assert code == 1
    assert "FAIL  confirmation, Lambda key spelling" in out
    assert "3 of 5 checks passed" in out


def test_cli_simulate_skip_guards(monkeypatch, capsys):
    monkeypatch.setenv("MARKETPLACE_TOPIC_ARN", TOPIC)
    code = main(
        [
            "simulate-confirmation",
            "--handler",
            "examples.handler:handler",
            "--topic-arn",
            TOPIC,
            "--skip-guards",
        ]
    )
    assert code == 0
    assert "2 of 2 checks passed" in capsys.readouterr().out


def test_cli_simulate_unloadable_handler(capsys):
    code = main(["simulate-confirmation", "--handler", "no_such_module_xyz:h", "--topic-arn", TOPIC])
    assert code == 2
    assert "could not load" in capsys.readouterr().err


def test_cli_event_confirmation_uses_lambda_spelling(capsys):
    assert main(["event", "confirmation", "--topic-arn", TOPIC]) == 0
    sns = json.loads(capsys.readouterr().out)["Records"][0]["Sns"]
    assert sns["Type"] == "SubscriptionConfirmation"
    assert "SubscribeUrl" in sns and "SubscribeURL" not in sns
    assert "SigningCertUrl" in sns
    assert sns["SubscribeUrl"].startswith("https://sns.us-east-1.amazonaws.com/?")
    with pytest.raises(json.JSONDecodeError):
        json.loads(sns["Message"])


def test_cli_event_http_spelling(capsys):
    assert main(["event", "confirmation", "--topic-arn", TOPIC, "--spelling", "http"]) == 0
    sns = json.loads(capsys.readouterr().out)["Records"][0]["Sns"]
    assert "SubscribeURL" in sns and "SubscribeUrl" not in sns


def test_cli_event_notification(capsys):
    assert main(["event", "notification", "--topic-arn", TOPIC]) == 0
    sns = json.loads(capsys.readouterr().out)["Records"][0]["Sns"]
    assert sns["Type"] == "Notification" and "UnsubscribeUrl" in sns
    message = json.loads(sns["Message"])
    assert message["action"] == "entitlement-updated"
    assert set(message) == {"action", "customer-identifier", "product-code"}


def test_event_region_follows_the_topic():
    arn = "arn:aws:sns:eu-west-1:000000000000:example-marketplace-topic"
    assert events.subscribe_url(arn).startswith("https://sns.eu-west-1.amazonaws.com/?")
