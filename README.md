# aws-marketplace-saas-checks

Health checks and a small helper library for AWS Marketplace SaaS sellers who
receive entitlement or subscription notifications over SNS into a Lambda
function.

## The problem

A Lambda function subscribed to a Marketplace notification topic can sit
unconfirmed, and an unconfirmed subscription delivers nothing. No error is
reported anywhere: `sns subscribe` returns a real subscription ARN, Lambda
sees no failed invocations, and no metric moves. The function has to answer a
one-time SNS handshake, and a handler written only for JSON notifications
throws that handshake away.

## The three accounts

SNS confirms a Lambda subscription automatically when everything is in one
account. A Marketplace integration is often spread over three:

| Role | Account (placeholder) | What it owns |
| --- | --- | --- |
| Topic owner | AWS-owned topic account | The notification topic for the listing |
| Subscriber | `111111111111` (seller account) | The call to `sns subscribe` |
| Endpoint owner | `222222222222` (workload account) | The Lambda function that receives messages |

When the subscriber and the endpoint owner differ, SNS does not assume
consent. It sends a `SubscriptionConfirmation` message to the function and
waits for the function to confirm.

Examples in this README use `000000000000` as a stand-in for the AWS-owned
topic account. All ARNs shown are placeholders.

## Install

Python 3.10 or newer. The library has no third-party dependencies. Only the
`subscriptions` command needs boto3, which is an optional extra.

```
git clone https://github.com/j-guillot/aws-marketplace-saas-checks.git
cd aws-marketplace-saas-checks
pip install ".[aws]"     # library, CLI and boto3
pip install .            # library and CLI without boto3
```

The modules a Lambda function imports (`sns_confirm`, `entitlements`) do not
use boto3, so the plain install is enough in a deployment package.

## CLI

### `subscriptions`: is anything pending?

```
mp-saas-checks subscriptions [--topic-arn ARN] [--subscription-arn ARN ...] [--region R] [--profile P]
```

`--topic-arn` lists the subscriptions on the topic with
`ListSubscriptionsByTopic`, following pagination. That call must be run from
an account that is allowed to list the topic's subscriptions. If you are not
allowed, the command says so and carries on with any `--subscription-arn`
values, which are checked one by one with `GetSubscriptionAttributes`. Use the
ARN that `sns subscribe` returned to you.

Exit codes: `0` everything checked is confirmed, `1` at least one subscription
is pending, `2` nothing could be verified or a lookup failed. An empty list
and a denied list both count as `2`, never as a pass.

The output below was captured from runs against a stubbed SNS client
(botocore `Stubber`), not from AWS.

```
$ mp-saas-checks subscriptions --topic-arn arn:aws:sns:us-east-1:000000000000:example-marketplace-topic
Topic arn:aws:sns:us-east-1:000000000000:example-marketplace-topic
confirmed  protocol=lambda  endpoint=arn:aws:lambda:us-east-1:222222222222:function:entitlements
           subscription=arn:aws:sns:us-east-1:000000000000:example-marketplace-topic:11111111-aaaa-4aaa-8aaa-111111111111  (source: list)
PENDING    protocol=lambda  endpoint=arn:aws:lambda:us-east-1:222222222222:function:subscriptions
           subscription=PendingConfirmation  (source: list)

2 checked: 1 confirmed, 1 pending, 0 unknown
A pending subscription delivers nothing and reports no error. The endpoint must
answer the SubscriptionConfirmation message. Subscribing again re-sends it.
exit code: 1
```

With the list call denied and one subscription given by ARN:

```
$ mp-saas-checks subscriptions --topic-arn arn:aws:sns:us-east-1:000000000000:example-marketplace-topic \
    --subscription-arn arn:aws:sns:us-east-1:000000000000:example-marketplace-topic:22222222-bbbb-4bbb-8bbb-222222222222
Topic arn:aws:sns:us-east-1:000000000000:example-marketplace-topic
  Could not list subscriptions: access denied. ListSubscriptionsByTopic must be
  run from an account that is allowed to list this topic's subscriptions.
  Check your own subscription directly with --subscription-arn, using the ARN
  that `sns subscribe` returned.
Subscriptions given by ARN
PENDING    protocol=lambda  endpoint=arn:aws:lambda:us-east-1:222222222222:function:subscriptions
           subscription=arn:aws:sns:us-east-1:000000000000:example-marketplace-topic:22222222-bbbb-4bbb-8bbb-222222222222  (source: attributes)

1 checked: 0 confirmed, 1 pending, 0 unknown
A pending subscription delivers nothing and reports no error. The endpoint must
answer the SubscriptionConfirmation message. Subscribing again re-sends it.
exit code: 1
```

After the function has confirmed:

```
$ mp-saas-checks subscriptions --subscription-arn arn:aws:sns:us-east-1:000000000000:example-marketplace-topic:22222222-bbbb-4bbb-8bbb-222222222222
Subscriptions given by ARN
confirmed  protocol=lambda  endpoint=arn:aws:lambda:us-east-1:222222222222:function:subscriptions
           subscription=arn:aws:sns:us-east-1:000000000000:example-marketplace-topic:22222222-bbbb-4bbb-8bbb-222222222222  (source: attributes)

1 checked: 1 confirmed, 0 pending, 0 unknown
exit code: 0
```

(The `exit code:` lines were added by the capture script.)

### `simulate-confirmation`: does my handler answer the handshake?

```
mp-saas-checks simulate-confirmation --handler module:function --topic-arn ARN [--skip-guards]
```

Imports your handler from the current directory and invokes it locally with
constructed `SubscriptionConfirmation` events. Nothing is sent: `urllib`,
`requests` and `httpx` are stubbed to return 200, and any other socket use is
blocked and recorded. Pass the topic ARN your handler is configured to expect,
and set whatever environment variables your handler needs to import.

Five checks run:

1. A confirmation with the Lambda key spelling (`SubscribeUrl`). The handler must fetch the URL.
2. The same with the HTTP key spelling (`SubscribeURL`). The handler must fetch the URL.
3. A confirmation for a different topic. The handler must make no request.
4. A confirmation whose URL host is `sns.<region>.amazonaws.com.evil.example`. No request.
5. A confirmation whose URL is `http://`. No request.

`--skip-guards` runs only the first two. Exit code is `0` when every check
passes, `1` otherwise, `2` if the handler could not be loaded.

Real output, run from the repository root against `examples/handler.py`. The
`sns confirmation:` lines are printed by the handler itself.

```
$ MARKETPLACE_TOPIC_ARN=arn:aws:sns:us-east-1:000000000000:example-marketplace-topic \
    mp-saas-checks simulate-confirmation --handler examples.handler:handler \
    --topic-arn arn:aws:sns:us-east-1:000000000000:example-marketplace-topic
handler examples.handler:handler
topic   arn:aws:sns:us-east-1:000000000000:example-marketplace-topic
sns confirmation: confirmed
sns confirmation: confirmed
sns confirmation: wrong_topic TopicArn does not match the configured topic
sns confirmation: bad_url host is not sns.<region>.amazonaws.com
sns confirmation: bad_url scheme is not https
PASS  confirmation, Lambda key spelling (SubscribeUrl)
      fetched the subscribe URL
PASS  confirmation, HTTP key spelling (SubscribeURL)
      fetched the subscribe URL
PASS  guard: confirmation for a different topic
      no request made
PASS  guard: lookalike host
      no request made
PASS  guard: http instead of https
      no request made
5 of 5 checks passed
```

And against `examples/naive_handler.py`, which parses every message as JSON:

```
$ mp-saas-checks simulate-confirmation --handler examples.naive_handler:handler \
    --topic-arn arn:aws:sns:us-east-1:000000000000:example-marketplace-topic
handler examples.naive_handler:handler
topic   arn:aws:sns:us-east-1:000000000000:example-marketplace-topic
unparseable message
unparseable message
unparseable message
unparseable message
unparseable message
FAIL  confirmation, Lambda key spelling (SubscribeUrl)
      returned {'processed': 0} without attempting to confirm
FAIL  confirmation, HTTP key spelling (SubscribeURL)
      returned {'processed': 0} without attempting to confirm
PASS  guard: confirmation for a different topic
      no request made
PASS  guard: lookalike host
      no request made
PASS  guard: http instead of https
      no request made
3 of 5 checks passed
```

A handler that confirms through a client the tool does not stub is still
detected, at the socket layer, by the host it tried to reach. The connection
is refused, so such a handler is reported as having attempted to confirm.

### `event`: sample events for your own tests

```
mp-saas-checks event confirmation --topic-arn ARN [--spelling lambda|http]
mp-saas-checks event notification --topic-arn ARN [--spelling lambda|http]
```

Prints a Lambda SNS event as JSON. Use it when your handler is awkward to
import locally. Real output, shortened to the `Sns` part:

```
$ mp-saas-checks event confirmation --topic-arn arn:aws:sns:us-east-1:000000000000:example-marketplace-topic
      "Sns": {
        "Type": "SubscriptionConfirmation",
        "MessageId": "00000000-0000-4000-8000-000000000000",
        "TopicArn": "arn:aws:sns:us-east-1:000000000000:example-marketplace-topic",
        "Subject": null,
        "Message": "You have chosen to subscribe to the topic arn:aws:sns:us-east-1:000000000000:example-marketplace-topic.\nTo confirm the subscription, visit the SubscribeURL included in this message.",
        "Timestamp": "1970-01-01T00:00:00.000Z",
        "SignatureVersion": "1",
        "Signature": "EXAMPLE",
        "SigningCertUrl": "https://sns.us-east-1.amazonaws.com/SimpleNotificationService-EXAMPLE.pem",
        "SubscribeUrl": "https://sns.us-east-1.amazonaws.com/?Action=ConfirmSubscription&TopicArn=arn%3Aaws%3Asns%3Aus-east-1%3A000000000000%3Aexample-marketplace-topic&Token=EXAMPLETOKEN0000000000000000000000000000",
        "Token": "EXAMPLETOKEN0000000000000000000000000000",
        "MessageAttributes": {}
      }
```

These events are constructed, not captured. The parts that matter for the
checks are the `Type`, a `Message` that is not JSON, and the spelling of the
URL keys. Other fields are filled with placeholders and may not match a live
delivery field for field.

## Library

### Answering the handshake

```python
import json
import os

from marketplace_saas_checks.sns_confirm import (
    handle_subscription_confirmation,
    is_subscription_confirmation,
)

def handler(event, context):
    topic_arn = os.environ["MARKETPLACE_TOPIC_ARN"]
    for record in event.get("Records", []):
        sns = record.get("Sns", {})
        if is_subscription_confirmation(sns):      # first
            result = handle_subscription_confirmation(sns, topic_arn)
            print(result.status, result.detail)
            continue
        message = json.loads(sns["Message"])       # only then
        ...
```

`handle_subscription_confirmation(sns_record, expected_topic_arn, *, http_get=None)`
returns a `ConfirmResult` with a `status`:

| `status` | Meaning | Request made |
| --- | --- | --- |
| `confirmed` | The subscribe URL was fetched successfully | yes |
| `not_a_confirmation` | The record's `Type` is something else | no |
| `wrong_topic` | `TopicArn` is not the configured one | no |
| `missing_url` | Neither `SubscribeURL` nor `SubscribeUrl` is present. `result.keys` lists the keys that were | no |
| `bad_url` | Not https, or host is not `sns.<region>.amazonaws.com`. `result.host` has the host | no |

`result.confirmed` is true only for the first. These outcomes are returned
because retrying the same message cannot change them. Log them.

A request that fails raises `ConfirmationError`. Do not catch it. A failed
invocation makes SNS retry the delivery.

`http_get` is any callable that takes the URL. It should raise on failure. If
it returns an int, or an object with an int `status_code` or `status`, a
non-2xx value raises `ConfirmationError` as well. The default uses `urllib`
with a 10 second timeout and does not follow redirects.

The URL check also rejects URLs with credentials in them and ports other than
443. Hosts outside `amazonaws.com` are rejected, which includes endpoints
under other domain suffixes. Adjust the pattern if your topic lives there.

### Re-reading a value that lags

```python
from marketplace_saas_checks.entitlements import read_until_changed

result = read_until_changed(
    fetch=lambda: get_current_entitlement(customer_id),   # your GetEntitlements call
    current_value=stored_entitlement,
)
if result.changed:
    save(customer_id, result.value)
```

`read_until_changed(fetch, current_value, delays=(2, 4, 8), sleep=time.sleep)`
calls `fetch` once, then again after each delay, and stops at the first value
that is not equal to `current_value`. It returns `ReadResult(value, changed,
attempts)`. With the defaults the worst case is four reads and 14 seconds of
sleep, so check your Lambda timeout.

`examples/handler.py` puts both pieces together.

## Gotchas

**A. Cross-account Lambda subscriptions are not auto-confirmed.** When the
topic owner, the subscriber and the endpoint owner are different accounts, SNS
sends a `SubscriptionConfirmation` to the function. Until it is answered,
`PendingConfirmation` is `true` and nothing is delivered. Nothing reports an
error.

**B. `json.loads` on the handshake drops it.** The confirmation's `Message`
is prose. A handler that parses every message as JSON logs "unparseable",
returns success, and has used up the delivery that could have confirmed.
Check `Type` first.

**C. Lambda spells the URL keys differently.** In a Lambda SNS event the keys
are `SubscribeUrl`, `SigningCertUrl` and `UnsubscribeUrl`. The HTTP delivery
format documents `SubscribeURL`, `SigningCertURL` and `UnsubscribeURL`. Read
both spellings.

**D. Fetching the subscribe URL needs two guards.** Compare `TopicArn` with
the ARN from your configuration, never with anything else in the payload. And
require https with a host matching `sns.<region>.amazonaws.com`: the URL
arrives inside a message body, so fetching it unchecked is an SSRF risk. A
failed confirmation must raise so that SNS retries.

**E. Re-subscribing re-sends the confirmation.** If the handshake was dropped,
deploy a handler that answers it and subscribe again. Pending tokens expire
after about 3 days.

**F. `GetEntitlements` can lag the notification.** A read made about a second
after an `entitlement-updated` message has returned the old value, and the
notification is published once. Re-read on a short bounded backoff while the
fetched value equals the stored one, and run a periodic reconciliation sweep
over all customers as the real safety net. Renewals notify with an unchanged
value, so running out of retries is harmless.

## What is and is not tested

Tested, offline, with pytest:

- The confirmation logic, with a fake `http_get`: both key spellings, wrong
  topic, missing URL, a list of hostile URLs, failures and non-2xx results.
- The default `urllib` fetcher, against an HTTP server on 127.0.0.1: success,
  403, and a redirect that is not followed.
- `read_until_changed`, with a fake `sleep`.
- The `subscriptions` command, against a botocore `Stubber`: both ways a
  pending subscription shows up, pagination, access denied, lookup errors.
- The `simulate-confirmation` and `event` commands, against the example
  handlers and against small handlers using `urllib`, `requests` and `httpx`.

Not tested:

- None of this generalized code has been run against live AWS. The behaviour
  in the Gotchas section was observed in a private integration that this code
  was extracted from. The extraction itself has only been exercised with stubs.
- The stubbed SNS responses are shaped to botocore's service model. Whether a
  given account is allowed to call `ListSubscriptionsByTopic` on an AWS-owned
  topic, and what that call shows to it, has not been checked here.
- The sample events are built by hand. See the note under `event`.
- SNS message signatures are not verified. The guards are the topic ARN
  comparison and the URL host check.
- The simulator stubs synchronous `urllib`, `requests` and `httpx`. Other
  clients are only detected at the socket layer.

AWS has been moving SaaS notifications toward EventBridge for newer listings.
Check which delivery your listing uses before relying on anything here. This
project covers the SNS path only.

## Development

```
uv venv
uv pip install -e ".[dev]"
.venv/bin/python -m pytest
```

## License

MIT. See `LICENSE`.
