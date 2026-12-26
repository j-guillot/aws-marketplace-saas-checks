"""Command line entry point: ``mp-saas-checks``."""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Optional, Sequence

from . import events, simulate
from .subscriptions import (
    AccessDeniedError,
    SubscriptionStatus,
    get_subscription_status,
    is_pending_arn,
    list_topic_subscriptions,
)

EXIT_OK = 0
EXIT_PENDING = 1
EXIT_ERROR = 2


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mp-saas-checks",
        description="Checks for AWS Marketplace SaaS notification subscriptions (SNS to Lambda).",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    subs = sub.add_parser(
        "subscriptions",
        help="report whether SNS subscriptions are confirmed; exit 1 if any is pending",
    )
    subs.add_argument("--topic-arn", help="list the subscriptions on this topic")
    subs.add_argument(
        "--subscription-arn",
        action="append",
        default=[],
        metavar="ARN",
        help="check this subscription with GetSubscriptionAttributes (repeatable)",
    )
    subs.add_argument("--region", help="defaults to the region in the ARN")
    subs.add_argument("--profile", help="AWS profile name")

    sim = sub.add_parser(
        "simulate-confirmation",
        help="invoke a handler locally with a SubscriptionConfirmation event, HTTP stubbed",
    )
    sim.add_argument("--handler", required=True, metavar="MODULE:FUNCTION")
    sim.add_argument("--topic-arn", required=True, help="the topic ARN the handler is configured for")
    sim.add_argument(
        "--skip-guards",
        action="store_true",
        help="only check that the handler confirms, not that it refuses bad input",
    )

    ev = sub.add_parser("event", help="print a sample Lambda SNS event as JSON")
    ev.add_argument("kind", choices=["confirmation", "notification"])
    ev.add_argument("--topic-arn", required=True)
    ev.add_argument(
        "--spelling",
        choices=["lambda", "http"],
        default="lambda",
        help="spelling of the URL keys (default: lambda, as in SubscribeUrl)",
    )
    return parser


def _make_client(args: argparse.Namespace) -> Any:
    try:
        import boto3
    except ImportError:
        raise RuntimeError(
            "the subscriptions command needs boto3. Install it with: "
            'pip install "aws-marketplace-saas-checks[aws]"'
        ) from None
    region = args.region
    if not region:
        for arn in [args.topic_arn, *args.subscription_arn]:
            if arn and arn.startswith("arn:"):
                region = events.region_of(arn, default="") or None
                if region:
                    break
    session = boto3.Session(profile_name=args.profile, region_name=region)
    return session.client("sns")


def _state(status: SubscriptionStatus) -> str:
    if status.pending is True:
        return "PENDING"
    if status.pending is False:
        return "confirmed"
    return "UNKNOWN"


def _print_status(status: SubscriptionStatus) -> None:
    print(
        f"{_state(status):<9}  protocol={status.protocol or '-'}  "
        f"endpoint={status.endpoint or '-'}"
    )
    print(f"           subscription={status.subscription_arn}  (source: {status.source})")
    if status.error:
        print(f"           error: {status.error}")


def _cmd_subscriptions(args: argparse.Namespace, sns_client: Any) -> int:
    if not args.topic_arn and not args.subscription_arn:
        print("error: give --topic-arn, --subscription-arn, or both", file=sys.stderr)
        return EXIT_ERROR

    needs_client = bool(args.topic_arn) or any(
        not is_pending_arn(arn) for arn in args.subscription_arn
    )
    client = sns_client
    if client is None and needs_client:
        try:
            client = _make_client(args)
        except Exception as exc:
            print(f"error: {exc}", file=sys.stderr)
            return EXIT_ERROR

    statuses: list[SubscriptionStatus] = []
    problems = 0

    if args.topic_arn:
        print(f"Topic {args.topic_arn}")
        try:
            listed = list(list_topic_subscriptions(client, args.topic_arn))
        except AccessDeniedError:
            problems += 1
            print(
                "  Could not list subscriptions: access denied. ListSubscriptionsByTopic must be\n"
                "  run from an account that is allowed to list this topic's subscriptions.\n"
                "  Check your own subscription directly with --subscription-arn, using the ARN\n"
                "  that `sns subscribe` returned."
            )
        except Exception as exc:
            problems += 1
            print(f"  Could not list subscriptions: {type(exc).__name__}: {exc}")
        else:
            if not listed:
                problems += 1
                print("  No subscriptions visible to this caller. Nothing was verified.")
            for status in listed:
                _print_status(status)
            statuses += listed

    if args.subscription_arn:
        print("Subscriptions given by ARN")
        for arn in args.subscription_arn:
            status = get_subscription_status(client, arn)
            _print_status(status)
            statuses.append(status)

    pending = sum(1 for s in statuses if s.pending is True)
    unknown = sum(1 for s in statuses if s.pending is None)
    confirmed = sum(1 for s in statuses if s.pending is False)
    print()
    print(f"{len(statuses)} checked: {confirmed} confirmed, {pending} pending, {unknown} unknown")
    if pending:
        print(
            "A pending subscription delivers nothing and reports no error. The endpoint must\n"
            "answer the SubscriptionConfirmation message. Subscribing again re-sends it."
        )
        return EXIT_PENDING
    if unknown or problems:
        return EXIT_ERROR
    return EXIT_OK


def _cmd_simulate(args: argparse.Namespace) -> int:
    try:
        # Imported under the stubs too, so module-level code cannot reach out.
        with simulate.stub_http(simulate.Recorder()):
            handler = simulate.load_handler(args.handler)
    except Exception as exc:
        print(f"error: could not load {args.handler}: {type(exc).__name__}: {exc}", file=sys.stderr)
        return EXIT_ERROR

    print(f"handler {args.handler}")
    print(f"topic   {args.topic_arn}")
    sys.stdout.flush()
    results = simulate.run_scenarios(handler, args.topic_arn, include_guards=not args.skip_guards)
    sys.stderr.flush()
    for result in results:
        print(f"{'PASS' if result.passed else 'FAIL'}  {result.name}")
        print(f"      {result.detail}")
    passed = sum(1 for r in results if r.passed)
    print(f"{passed} of {len(results)} checks passed")
    return EXIT_OK if passed == len(results) else EXIT_PENDING


def _cmd_event(args: argparse.Namespace) -> int:
    if args.kind == "confirmation":
        event = events.confirmation_event(args.topic_arn, spelling=args.spelling)
    else:
        event = events.entitlement_notification_event(args.topic_arn, spelling=args.spelling)
    print(json.dumps(event, indent=2))
    return EXIT_OK


def main(argv: Optional[Sequence[str]] = None, *, sns_client: Any = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "subscriptions":
        return _cmd_subscriptions(args, sns_client)
    if args.command == "simulate-confirmation":
        return _cmd_simulate(args)
    return _cmd_event(args)


if __name__ == "__main__":
    sys.exit(main())
