import pytest

from marketplace_saas_checks.entitlements import read_until_changed


class Source:
    def __init__(self, values):
        self.values = list(values)
        self.calls = 0

    def __call__(self):
        self.calls += 1
        return self.values[min(self.calls - 1, len(self.values) - 1)]


def test_returns_immediately_when_first_read_differs():
    sleeps = []
    fetch = Source(["team"])
    result = read_until_changed(fetch, "starter", sleep=sleeps.append)
    assert (result.value, result.changed, result.attempts) == ("team", True, 1)
    assert sleeps == [] and fetch.calls == 1


def test_stops_early_on_change():
    sleeps = []
    fetch = Source(["starter", "starter", "team", "never-read"])
    result = read_until_changed(fetch, "starter", sleep=sleeps.append)
    assert (result.value, result.changed, result.attempts) == ("team", True, 3)
    assert sleeps == [2, 4]
    assert fetch.calls == 3


def test_exhausts_cleanly_when_unchanged():
    sleeps = []
    fetch = Source(["starter"])
    result = read_until_changed(fetch, "starter", sleep=sleeps.append)
    assert (result.value, result.changed, result.attempts) == ("starter", False, 4)
    assert sleeps == [2, 4, 8]
    assert fetch.calls == 4


def test_custom_delays_and_no_delays():
    sleeps = []
    result = read_until_changed(Source([1]), 1, delays=(0.5,), sleep=sleeps.append)
    assert not result.changed and result.attempts == 2 and sleeps == [0.5]

    result = read_until_changed(Source([1]), 1, delays=(), sleep=sleeps.append)
    assert not result.changed and result.attempts == 1 and sleeps == [0.5]


def test_change_to_none_counts_as_a_change():
    result = read_until_changed(Source(["team", None]), "team", sleep=lambda _: None)
    assert result.value is None and result.changed and result.attempts == 2


def test_compares_by_equality_not_identity():
    result = read_until_changed(
        Source([{"plan": "team"}]), {"plan": "team"}, delays=(1,), sleep=lambda _: None
    )
    assert not result.changed


def test_fetch_errors_propagate():
    def fetch():
        raise RuntimeError("api down")

    with pytest.raises(RuntimeError):
        read_until_changed(fetch, "starter", sleep=lambda _: None)
