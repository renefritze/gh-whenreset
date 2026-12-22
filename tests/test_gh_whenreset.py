import io
import json
import re
import subprocess
import sys
from datetime import datetime
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
from pathlib import Path

import pytest
from zoneinfo import ZoneInfo


SCRIPT_PATH = Path(__file__).resolve().parents[1] / "gh-whenreset"


def load_script_module():
    loader = SourceFileLoader("gh_whenreset_script", str(SCRIPT_PATH))
    spec = spec_from_loader(loader.name, loader)
    module = module_from_spec(spec)
    loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def mod():
    return load_script_module()


def test_parser_defaults_and_flags(mod):
    args = mod.build_parser().parse_args([])
    assert args.all is False
    assert args.tz is None

    args = mod.build_parser().parse_args(["--all", "--tz", "UTC"])
    assert args.all is True
    assert args.tz == "UTC"


@pytest.mark.parametrize(
    "seconds,expected",
    [
        (59, "in 59s"),
        (60, "in 1min"),
        (3599, "in 59min"),
        (3600, "in 1h"),
        (86400, "in 1d"),
        (-45, "45s ago"),
        (-7200, "2h ago"),
    ],
)
def test_format_relative(mod, seconds, expected):
    assert mod.format_relative(seconds) == expected


@pytest.mark.parametrize(
    "remaining,limit,expected",
    [
        (1, 30, "3.3%"),
        (30, 30, "100%"),
        (0, 30, None),
        (1, 0, None),
        (1, None, None),
    ],
)
def test_format_percentage_remaining(mod, remaining, limit, expected):
    assert mod.format_percentage_remaining(remaining, limit) == expected


def test_considered_buckets_default_filters_not_full(mod):
    resources = {
        "core": {"limit": 5000, "remaining": 5000, "reset": 100},
        "search": {"limit": 30, "remaining": 1, "reset": 200},
        "graphql": {"limit": 5000, "remaining": 0, "reset": 150},
        "invalid_type": "nope",
        "invalid_shape": {"remaining": "0", "reset": 300},
        "missing_limit": {"remaining": 2, "reset": 120},
    }
    assert list(mod.considered_buckets(resources, include_all=False)) == [
        ("search", 1, 30, 200),
        ("graphql", 0, 5000, 150),
    ]


def test_considered_buckets_all_includes_all_valid(mod):
    resources = {
        "core": {"remaining": 0, "reset": 100},
        "search": {"remaining": 1, "reset": 200},
        "graphql": {"remaining": 2, "reset": 150},
    }
    assert list(mod.considered_buckets(resources, include_all=True)) == [
        ("core", 0, None, 100),
        ("search", 1, None, 200),
        ("graphql", 2, None, 150),
    ]


def test_load_input_valid_json_object(mod):
    payload = {"resources": {"core": {"remaining": 0, "reset": 1}}}
    assert mod.load_input(json.dumps(payload)) == payload


def test_load_input_invalid_json_exits_1(mod, capsys):
    with pytest.raises(SystemExit) as exc:
        mod.load_input("not-json")

    assert exc.value.code == mod.EXIT_ERROR
    assert "Failed to parse JSON from stdin" in capsys.readouterr().err


def test_load_input_non_object_exits_1(mod, capsys):
    with pytest.raises(SystemExit) as exc:
        mod.load_input("[]")

    assert exc.value.code == mod.EXIT_ERROR
    assert "Input JSON must be an object" in capsys.readouterr().err


def test_load_payload_uses_gh_api_when_stdin_is_tty(mod, monkeypatch):
    class DummyTTY:
        def isatty(self):
            return True

    monkeypatch.setattr(sys, "stdin", DummyTTY())
    monkeypatch.setattr(
        mod,
        "load_from_gh_api",
        lambda: {"resources": {"core": {"remaining": 0, "reset": 1}}},
    )
    assert mod.load_payload() == {"resources": {"core": {"remaining": 0, "reset": 1}}}


def test_load_payload_uses_stdin_when_not_tty(mod, monkeypatch):
    expected = {"resources": {"search": {"remaining": 1, "reset": 2}}}
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(expected)))
    assert mod.load_payload() == expected


@pytest.mark.parametrize("stdin", [None, io.StringIO(""), io.StringIO("\n")])
def test_load_payload_uses_gh_api_when_stdin_is_empty(mod, monkeypatch, stdin):
    expected = {"resources": {}}
    monkeypatch.setattr(sys, "stdin", stdin)
    monkeypatch.setattr(mod, "load_from_gh_api", lambda: expected)
    assert mod.load_payload() == expected


def test_load_from_gh_api_failure_exits_1(mod, monkeypatch, capsys):
    result = subprocess.CompletedProcess([], 2, stdout="", stderr="boom")
    monkeypatch.setattr(mod.subprocess, "run", lambda *args, **kwargs: result)
    with pytest.raises(SystemExit) as exc:
        mod.load_from_gh_api()

    assert exc.value.code == mod.EXIT_ERROR
    assert "boom" in capsys.readouterr().err


def test_usage_error_exits_1(mod, capsys):
    with pytest.raises(SystemExit) as exc:
        mod.build_parser().parse_args(["--bogus"])

    assert exc.value.code == mod.EXIT_ERROR
    assert "unrecognized arguments: --bogus" in capsys.readouterr().err


@pytest.mark.parametrize("tz_name", ["No/Such_TZ", "../x", "/etc/passwd", "America", ""])
def test_resolve_timezone_invalid_exits_1(mod, capsys, tz_name):
    with pytest.raises(SystemExit) as exc:
        mod.resolve_timezone(tz_name)

    assert exc.value.code == mod.EXIT_ERROR
    assert f"Invalid timezone: {tz_name}" in capsys.readouterr().err


def run_main(mod, monkeypatch, capsys, payload, *args):
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(payload)))
    monkeypatch.setattr(sys, "argv", ["gh-whenreset", *args])
    code = mod.main()
    captured = capsys.readouterr()
    return code, captured.out.strip(), captured.err.strip()


def split_columns(line: str) -> list[str]:
    return re.split(r"\s{2,}", line.strip())


def test_format_local_display_time(mod):
    tz = ZoneInfo("UTC")
    now_local = datetime(2026, 2, 19, 23, 50, tzinfo=tz)
    same_day = datetime(2026, 2, 19, 23, 59, tzinfo=tz)
    next_day = datetime(2026, 2, 20, 0, 10, tzinfo=tz)

    assert mod.format_local_display_time(same_day, now_local) == "23:59"
    assert mod.format_local_display_time(next_day, now_local) == "2026-02-20 00:10"


def test_main_default_prints_all_not_full_buckets(mod, monkeypatch, capsys):
    now = int(datetime.now(tz=ZoneInfo("UTC")).timestamp())
    payload = {
        "resources": {
            "core": {"limit": 5000, "remaining": 5000, "reset": now + 300},
            "search": {"limit": 30, "remaining": 1, "reset": now + 1000},
            "graphql": {"limit": 5000, "remaining": 0, "reset": now + 600},
        }
    }

    code, out, err = run_main(mod, monkeypatch, capsys, payload, "--tz", "UTC")
    assert code == 0
    assert err == ""

    lines = out.splitlines()
    assert len(lines) == 2

    first = split_columns(lines[0])
    second = split_columns(lines[1])
    assert first[1] == "graphql"
    assert second[1] == "search"

    for parts in (first, second):
        assert len(parts) == 3
        display_time, _bucket, _relative = parts
        assert re.match(r"^(\d{2}:\d{2}|\d{4}-\d{2}-\d{2} \d{2}:\d{2})$", display_time)

    assert re.match(r"^(in \d+(s|min|h|d)|\d+(s|min|h|d) ago)$", first[2])
    assert re.match(
        r"^(in \d+(s|min|h|d)|\d+(s|min|h|d) ago) \(\d+(\.\d+)?% remaining\)$",
        second[2],
    )


def test_main_all_considers_all_buckets(mod, monkeypatch, capsys):
    now = int(datetime.now(tz=ZoneInfo("UTC")).timestamp())
    payload = {
        "resources": {
            "core": {"limit": 5000, "remaining": 5000, "reset": now + 120},
            "search": {"limit": 30, "remaining": 2, "reset": now + 900},
        }
    }

    code, out, err = run_main(mod, monkeypatch, capsys, payload, "--all", "--tz", "UTC")
    assert code == 0
    assert err == ""
    lines = out.splitlines()
    assert len(lines) == 2
    first = split_columns(lines[0])
    second = split_columns(lines[1])
    assert first[1] == "core"
    assert second[1] == "search"
    assert first[2].endswith("(100% remaining)")
    assert second[2].endswith("(6.7% remaining)")


def test_main_no_not_full_bucket_exits_2(mod, monkeypatch, capsys):
    payload = {
        "resources": {
            "core": {"limit": 5000, "remaining": 5000, "reset": 1700000000},
            "search": {"limit": 30, "remaining": 30, "reset": 1700000300},
        }
    }

    code, out, err = run_main(mod, monkeypatch, capsys, payload, "--tz", "UTC")
    assert code == mod.EXIT_NO_MATCH
    assert out == ""
    assert "No rate limit buckets matched" in err


def test_main_missing_resources_exits_1(mod, monkeypatch, capsys):
    code, out, err = run_main(mod, monkeypatch, capsys, {"rate": {}}, "--tz", "UTC")
    assert code == mod.EXIT_ERROR
    assert out == ""
    assert "missing object field: resources" in err


def test_main_json(mod, monkeypatch, capsys):
    payload = {
        "resources": {
            "search": {"limit": 30, "remaining": 1, "reset": 1700000200},
            "graphql": {"limit": 5000, "remaining": 0, "reset": 1700000100},
            "core": {"limit": 5000, "remaining": 5000, "reset": 1700000000},
        }
    }
    code, out, err = run_main(mod, monkeypatch, capsys, payload, "--json", "--tz", "UTC")
    assert code == 0
    assert err == ""
    data = json.loads(out)
    assert [bucket["name"] for bucket in data] == ["graphql", "search"]
    assert data[0] == {
        "name": "graphql",
        "limit": 5000,
        "remaining": 0,
        "reset": 1700000100,
        "reset_at": "2023-11-14T22:15:00+00:00",
        "seconds_until_reset": 0,
    }


def test_main_json_no_match_prints_empty_array(mod, monkeypatch, capsys):
    code, out, err = run_main(mod, monkeypatch, capsys, {"resources": {}}, "--json")
    assert code == mod.EXIT_NO_MATCH
    assert json.loads(out) == []
    assert "No rate limit buckets matched" in err


@pytest.fixture
def clock(mod, monkeypatch):
    """Replace time.time/time.sleep with a fake clock that starts at the current time."""

    class Clock:
        now = float(int(datetime.now().timestamp()))

        def sleep(self, seconds):
            self.sleeps.append(seconds)
            self.now += seconds

    fake = Clock()
    fake.sleeps = []
    monkeypatch.setattr(mod.time, "time", lambda: fake.now)
    monkeypatch.setattr(mod.time, "sleep", fake.sleep)
    return fake


def test_main_wait_sleeps_until_reset(mod, monkeypatch, capsys, clock):
    reset = int(clock.now) + 600
    payload = {"resources": {"graphql": {"limit": 5000, "remaining": 10, "reset": reset}}}
    code, out, err = run_main(mod, monkeypatch, capsys, payload, "--wait", "graphql", "--tz", "UTC")
    assert code == 0
    assert out == ""
    assert "Waiting for graphql to reset at" in err
    assert clock.now == reset + 1
    assert max(clock.sleeps) <= 30


@pytest.mark.parametrize("remaining,offset", [(5000, 600), (0, -5)])
def test_main_wait_returns_at_once_when_full_or_already_reset(
    mod, monkeypatch, capsys, clock, remaining, offset
):
    bucket = {"limit": 5000, "remaining": remaining, "reset": int(clock.now) + offset}
    code, out, err = run_main(mod, monkeypatch, capsys, {"resources": {"core": bucket}}, "--wait", "core")
    assert (code, out, err) == (0, "", "")
    assert clock.sleeps == []


def test_main_wait_unknown_bucket_exits_1(mod, monkeypatch, capsys):
    payload = {"resources": {"core": {"limit": 1, "remaining": 0, "reset": 1}}}
    code, out, err = run_main(mod, monkeypatch, capsys, payload, "--wait", "nope")
    assert code == mod.EXIT_ERROR
    assert "Unknown bucket: nope (available: core)" in err


def test_main_wait_interrupted(mod, monkeypatch, capsys, clock):
    def interrupt(_seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(mod.time, "sleep", interrupt)
    payload = {"resources": {"core": {"limit": 1, "remaining": 0, "reset": int(clock.now) + 600}}}
    code, _out, _err = run_main(mod, monkeypatch, capsys, payload, "--wait", "core")
    assert code == mod.EXIT_INTERRUPTED


@pytest.mark.parametrize("other", ["--all", "--json"])
def test_main_wait_rejects_other_modes(mod, monkeypatch, capsys, other):
    with pytest.raises(SystemExit) as exc:
        run_main(mod, monkeypatch, capsys, {"resources": {}}, "--wait", "core", other)
    assert exc.value.code == mod.EXIT_ERROR
