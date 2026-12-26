import boto3
import pytest
from botocore.stub import Stubber

from marketplace_saas_checks.cli import main
from marketplace_saas_checks.subscriptions import (
    AccessDeniedError,
    get_subscription_status,
    is_pending_arn,
    list_topic_subscriptions,
)

TOPIC = "arn:aws:sns:us-east-1:000000000000:example-marketplace-topic"
SUB_A = TOPIC + ":11111111-aaaa-4aaa-8aaa-111111111111"
SUB_B = TOPIC + ":22222222-bbbb-4bbb-8bbb-222222222222"
FN_A = "arn:aws:lambda:us-east-1:222222222222:function:entitlements"
FN_B = "arn:aws:lambda:us-east-1:222222222222:function:subscriptions"


@pytest.fixture
def sns():
    client = boto3.client(
        "sns",
        region_name="us-east-1",
        aws_access_key_id="testing",
        aws_secret_access_key="testing",
    )
    with Stubber(client) as stubber:
        yield client, stubber
        stubber.assert_no_pending_responses()


def listed(arn, endpoint):
    return {
        "SubscriptionArn": arn,
        "Owner": "111111111111",
        "Protocol": "lambda",
        "Endpoint": endpoint,
        "TopicArn": TOPIC,
    }


def attributes(arn, endpoint, pending):
    return {
        "Attributes": {
            "SubscriptionArn": arn,
            "TopicArn": TOPIC,
            "Owner": "111111111111",
            "Protocol": "lambda",
            "Endpoint": endpoint,
            "PendingConfirmation": pending,
        }
    }


def test_is_pending_arn():
    assert is_pending_arn("PendingConfirmation")
    assert is_pending_arn(" PendingConfirmation\n")
    assert not is_pending_arn(SUB_A)
    assert not is_pending_arn("")


def test_list_detects_pending_from_literal_arn(sns):
    client, stubber = sns
    stubber.add_response(
        "list_subscriptions_by_topic",
        {"Subscriptions": [listed(SUB_A, FN_A), listed("PendingConfirmation", FN_B)]},
        {"TopicArn": TOPIC},
    )
    result = list(list_topic_subscriptions(client, TOPIC))
    assert [(s.endpoint, s.protocol, s.pending, s.source) for s in result] == [
        (FN_A, "lambda", False, "list"),
        (FN_B, "lambda", True, "list"),
    ]


def test_list_follows_pagination(sns):
    client, stubber = sns
    stubber.add_response(
        "list_subscriptions_by_topic",
        {"Subscriptions": [listed(SUB_A, FN_A)], "NextToken": "page-2"},
        {"TopicArn": TOPIC},
    )
    stubber.add_response(
        "list_subscriptions_by_topic",
        {"Subscriptions": [], "NextToken": "page-3"},
        {"TopicArn": TOPIC, "NextToken": "page-2"},
    )
    stubber.add_response(
        "list_subscriptions_by_topic",
        {"Subscriptions": [listed("PendingConfirmation", FN_B)]},
        {"TopicArn": TOPIC, "NextToken": "page-3"},
    )
    result = list(list_topic_subscriptions(client, TOPIC))
    assert [s.pending for s in result] == [False, True]


def test_list_access_denied(sns):
    client, stubber = sns
    stubber.add_client_error(
        "list_subscriptions_by_topic", service_error_code="AuthorizationError", http_status_code=403
    )
    with pytest.raises(AccessDeniedError):
        list(list_topic_subscriptions(client, TOPIC))


@pytest.mark.parametrize("raw,expected", [("true", True), ("false", False), ("True", True)])
def test_attributes_pending_flag(sns, raw, expected):
    client, stubber = sns
    stubber.add_response(
        "get_subscription_attributes", attributes(SUB_A, FN_A, raw), {"SubscriptionArn": SUB_A}
    )
    status = get_subscription_status(client, SUB_A)
    assert status.pending is expected
    assert (status.endpoint, status.protocol, status.source) == (FN_A, "lambda", "attributes")


def test_attributes_literal_pending_makes_no_call(sns):
    client, _ = sns
    status = get_subscription_status(client, "PendingConfirmation")
    assert status.pending is True and status.source == "argument"


def test_attributes_error_is_returned_not_raised(sns):
    client, stubber = sns
    stubber.add_client_error("get_subscription_attributes", service_error_code="NotFound")
    status = get_subscription_status(client, SUB_A)
    assert status.pending is None and status.error.startswith("NotFound")


def test_attributes_without_flag_is_unknown(sns):
    client, stubber = sns
    stubber.add_response("get_subscription_attributes", {"Attributes": {"Protocol": "lambda"}})
    status = get_subscription_status(client, SUB_A)
    assert status.pending is None and status.error


# CLI


def test_cli_all_confirmed_exits_zero(sns, capsys):
    client, stubber = sns
    stubber.add_response(
        "list_subscriptions_by_topic", {"Subscriptions": [listed(SUB_A, FN_A)]}, {"TopicArn": TOPIC}
    )
    assert main(["subscriptions", "--topic-arn", TOPIC], sns_client=client) == 0
    out = capsys.readouterr().out
    assert "confirmed" in out and FN_A in out and "protocol=lambda" in out
    assert "1 checked: 1 confirmed, 0 pending, 0 unknown" in out


def test_cli_pending_in_list_exits_one(sns, capsys):
    client, stubber = sns
    stubber.add_response(
        "list_subscriptions_by_topic",
        {"Subscriptions": [listed(SUB_A, FN_A)], "NextToken": "t"},
        {"TopicArn": TOPIC},
    )
    stubber.add_response(
        "list_subscriptions_by_topic",
        {"Subscriptions": [listed("PendingConfirmation", FN_B)]},
        {"TopicArn": TOPIC, "NextToken": "t"},
    )
    assert main(["subscriptions", "--topic-arn", TOPIC], sns_client=client) == 1
    out = capsys.readouterr().out
    assert "PENDING" in out and FN_B in out
    assert "2 checked: 1 confirmed, 1 pending, 0 unknown" in out


def test_cli_pending_by_attributes_exits_one(sns, capsys):
    client, stubber = sns
    stubber.add_response(
        "get_subscription_attributes", attributes(SUB_A, FN_A, "false"), {"SubscriptionArn": SUB_A}
    )
    stubber.add_response(
        "get_subscription_attributes", attributes(SUB_B, FN_B, "true"), {"SubscriptionArn": SUB_B}
    )
    code = main(
        ["subscriptions", "--subscription-arn", SUB_A, "--subscription-arn", SUB_B],
        sns_client=client,
    )
    assert code == 1
    assert "2 checked: 1 confirmed, 1 pending, 0 unknown" in capsys.readouterr().out


def test_cli_literal_pending_arn_exits_one_without_a_client(capsys):
    assert main(["subscriptions", "--subscription-arn", "PendingConfirmation"]) == 1
    assert "PENDING" in capsys.readouterr().out


def test_cli_access_denied_alone_exits_two(sns, capsys):
    client, stubber = sns
    stubber.add_client_error(
        "list_subscriptions_by_topic", service_error_code="AuthorizationError", http_status_code=403
    )
    assert main(["subscriptions", "--topic-arn", TOPIC], sns_client=client) == 2
    out = capsys.readouterr().out
    assert "access denied" in out and "--subscription-arn" in out


def test_cli_access_denied_falls_back_to_given_arns(sns, capsys):
    client, stubber = sns
    stubber.add_client_error(
        "list_subscriptions_by_topic", service_error_code="AuthorizationError", http_status_code=403
    )
    stubber.add_response(
        "get_subscription_attributes", attributes(SUB_A, FN_A, "true"), {"SubscriptionArn": SUB_A}
    )
    code = main(
        ["subscriptions", "--topic-arn", TOPIC, "--subscription-arn", SUB_A], sns_client=client
    )
    assert code == 1
    out = capsys.readouterr().out
    assert "access denied" in out and "PENDING" in out


def test_cli_denied_list_keeps_exit_nonzero_even_if_given_arn_is_confirmed(sns):
    client, stubber = sns
    stubber.add_client_error(
        "list_subscriptions_by_topic", service_error_code="AuthorizationError", http_status_code=403
    )
    stubber.add_response(
        "get_subscription_attributes", attributes(SUB_A, FN_A, "false"), {"SubscriptionArn": SUB_A}
    )
    code = main(
        ["subscriptions", "--topic-arn", TOPIC, "--subscription-arn", SUB_A], sns_client=client
    )
    assert code == 2


def test_cli_empty_topic_is_not_a_pass(sns, capsys):
    client, stubber = sns
    stubber.add_response("list_subscriptions_by_topic", {"Subscriptions": []}, {"TopicArn": TOPIC})
    assert main(["subscriptions", "--topic-arn", TOPIC], sns_client=client) == 2
    assert "Nothing was verified" in capsys.readouterr().out


def test_cli_lookup_error_exits_two(sns, capsys):
    client, stubber = sns
    stubber.add_client_error("get_subscription_attributes", service_error_code="NotFound")
    assert main(["subscriptions", "--subscription-arn", SUB_A], sns_client=client) == 2
    assert "UNKNOWN" in capsys.readouterr().out


def test_cli_requires_an_arn(capsys):
    assert main(["subscriptions"]) == 2
    assert "--topic-arn" in capsys.readouterr().err
