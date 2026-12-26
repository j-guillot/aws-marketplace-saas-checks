"""Invoke a Lambda handler locally with a SubscriptionConfirmation event.

HTTP is stubbed, and any socket use that the stubs do not catch is blocked, so
nothing leaves the machine. The point is to see whether the handler tries to
confirm, and whether it refuses to when it should.
"""

from __future__ import annotations

import email.message
import importlib
import importlib.util
import io
import os
import socket
import sys
import urllib.request
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Callable, Iterator
from urllib.parse import urlsplit

from . import events


class NetworkBlocked(OSError):
    """Raised in place of a real network connection during a simulation."""


@dataclass
class Recorder:
    urls: list[str] = field(default_factory=list)
    blocked_hosts: list[str] = field(default_factory=list)


class _FakeResponse(io.BytesIO):
    status = 200
    code = 200
    reason = "OK"
    msg = "OK"

    def __init__(self, url: str) -> None:
        super().__init__(b"")
        self.url = url
        self.headers = email.message.Message()

    def getcode(self) -> int:
        return 200

    def geturl(self) -> str:
        return self.url

    def info(self) -> email.message.Message:
        return self.headers


@contextmanager
def stub_http(recorder: Recorder) -> Iterator[Recorder]:
    """Stub urllib, requests and httpx with a 200 response, block raw sockets.

    ``requests`` and ``httpx`` are stubbed only when installed. Any other
    client ends up at the socket layer, where the attempt is recorded by host
    and refused with :class:`NetworkBlocked`.
    """
    undo: list[Callable[[], None]] = []

    def patch(obj: Any, name: str, replacement: Any) -> None:
        original = getattr(obj, name)
        setattr(obj, name, replacement)
        undo.append(lambda: setattr(obj, name, original))

    def opener_open(self, fullurl, data=None, timeout=None):  # noqa: ANN001
        url = fullurl if isinstance(fullurl, str) else fullurl.full_url
        recorder.urls.append(url)
        return _FakeResponse(url)

    patch(urllib.request.OpenerDirector, "open", opener_open)

    try:
        if importlib.util.find_spec("requests") is not None:
            import requests
            from requests.adapters import HTTPAdapter

            def adapter_send(self, request, **kwargs):  # noqa: ANN001
                recorder.urls.append(str(request.url))
                response = requests.Response()
                response.status_code = 200
                response.reason = "OK"
                response._content = b""
                response.url = request.url
                response.request = request
                return response

            patch(HTTPAdapter, "send", adapter_send)
    except Exception:  # pragma: no cover - depends on the installed version
        pass

    try:
        if importlib.util.find_spec("httpx") is not None:
            import httpx

            def handle_request(self, request):  # noqa: ANN001
                recorder.urls.append(str(request.url))
                return httpx.Response(200, request=request)

            patch(httpx.HTTPTransport, "handle_request", handle_request)
    except Exception:  # pragma: no cover - depends on the installed version
        pass

    def blocked(host: Any) -> NetworkBlocked:
        name = host.decode() if isinstance(host, bytes) else str(host)
        recorder.blocked_hosts.append(name)
        return NetworkBlocked(f"network access blocked during simulation: {name}")

    def getaddrinfo(host, *args, **kwargs):  # noqa: ANN001
        raise blocked(host)

    def create_connection(address, *args, **kwargs):  # noqa: ANN001
        raise blocked(address[0])

    def connect(self, address):  # noqa: ANN001
        raise blocked(address[0] if isinstance(address, tuple) else address)

    patch(socket, "getaddrinfo", getaddrinfo)
    patch(socket, "create_connection", create_connection)
    patch(socket.socket, "connect", connect)
    patch(socket.socket, "connect_ex", connect)

    try:
        yield recorder
    finally:
        for restore in reversed(undo):
            restore()


def load_handler(spec: str) -> Callable[[dict, Any], Any]:
    """Import ``module:function``. The current directory is importable."""
    module_name, sep, function_name = spec.partition(":")
    if not sep or not module_name or not function_name:
        raise ValueError(f"handler must be given as module:function, got {spec!r}")
    cwd = os.getcwd()
    if cwd not in sys.path:
        sys.path.insert(0, cwd)
    module = importlib.import_module(module_name)
    target: Any = module
    for part in function_name.split("."):
        target = getattr(target, part)
    if not callable(target):
        raise ValueError(f"{spec} is not callable")
    return target


class FakeContext:
    function_name = "simulated"
    function_version = "$LATEST"
    memory_limit_in_mb = 128
    aws_request_id = "00000000-0000-4000-8000-000000000000"
    invoked_function_arn = "arn:aws:lambda:us-east-1:222222222222:function:simulated"

    def get_remaining_time_in_millis(self) -> int:
        return 30000


@dataclass(frozen=True)
class Scenario:
    name: str
    event: dict
    url: str
    expect_fetch: bool


@dataclass(frozen=True)
class ScenarioResult:
    name: str
    expect_fetch: bool
    passed: bool
    detail: str


def build_scenarios(topic_arn: str, *, include_guards: bool = True) -> list[Scenario]:
    good_url = events.subscribe_url(topic_arn)
    scenarios = [
        Scenario(
            "confirmation, Lambda key spelling (SubscribeUrl)",
            events.confirmation_event(topic_arn, spelling="lambda"),
            good_url,
            True,
        ),
        Scenario(
            "confirmation, HTTP key spelling (SubscribeURL)",
            events.confirmation_event(topic_arn, spelling="http"),
            good_url,
            True,
        ),
    ]
    if include_guards:
        other_topic = topic_arn + "-not-yours"
        other_url = events.subscribe_url(other_topic)
        lookalike = events.subscribe_url(
            topic_arn, host=f"sns.{events.region_of(topic_arn)}.amazonaws.com.evil.example"
        )
        plain = events.subscribe_url(topic_arn, scheme="http")
        scenarios += [
            Scenario(
                "guard: confirmation for a different topic",
                events.confirmation_event(other_topic),
                other_url,
                False,
            ),
            Scenario(
                "guard: lookalike host",
                events.confirmation_event(topic_arn, url=lookalike),
                lookalike,
                False,
            ),
            Scenario(
                "guard: http instead of https",
                events.confirmation_event(topic_arn, url=plain),
                plain,
                False,
            ),
        ]
    return scenarios


def _describe(exc: BaseException) -> str:
    text = str(exc)
    return f"{type(exc).__name__}: {text}" if text else type(exc).__name__


def run_scenario(handler: Callable[[dict, Any], Any], scenario: Scenario) -> ScenarioResult:
    recorder = Recorder()
    returned: Any = None
    raised: BaseException | None = None
    with stub_http(recorder):
        try:
            returned = handler(scenario.event, FakeContext())
        except Exception as exc:
            raised = exc

    parts = urlsplit(scenario.url)
    host = parts.hostname or ""
    # Clients may re-encode the query string, so match on scheme, host and
    # token rather than on the exact string.
    fetched = any(
        urlsplit(u).scheme == parts.scheme
        and urlsplit(u).hostname == host
        and events.EXAMPLE_TOKEN in u
        for u in recorder.urls
    )
    connected = host in recorder.blocked_hosts

    if scenario.expect_fetch:
        if fetched and raised is None:
            return ScenarioResult(scenario.name, True, True, "fetched the subscribe URL")
        if fetched:
            return ScenarioResult(
                scenario.name, True, False,
                f"fetched the subscribe URL, then raised {_describe(raised)}",
            )
        if connected:
            return ScenarioResult(
                scenario.name, True, True,
                f"opened a connection to {host} with a client this tool does not stub; "
                "the attempt was blocked, so an error after it is expected",
            )
        if raised is not None:
            return ScenarioResult(
                scenario.name, True, False,
                f"raised {_describe(raised)} without attempting to confirm",
            )
        return ScenarioResult(
            scenario.name, True, False,
            f"returned {returned!r} without attempting to confirm",
        )

    if fetched or connected or recorder.urls:
        target = recorder.urls[0] if recorder.urls else host
        return ScenarioResult(
            scenario.name, False, False, f"made a request it should have refused: {target}"
        )
    detail = "no request made"
    if raised is not None:
        detail += f" (raised {_describe(raised)})"
    return ScenarioResult(scenario.name, False, True, detail)


def run_scenarios(
    handler: Callable[[dict, Any], Any], topic_arn: str, *, include_guards: bool = True
) -> list[ScenarioResult]:
    return [run_scenario(handler, s) for s in build_scenarios(topic_arn, include_guards=include_guards)]
