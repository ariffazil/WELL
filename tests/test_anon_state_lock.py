"""SEC 2026-12-30: an anonymous caller must learn nothing about the operator's state.

Method: ask the same question under two opposite made-up states. A different
answer depends on the state, even when it repeats no reading.
"""
import asyncio
import json
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

import pytest
from fastmcp import Client

import server
import vitality_gate
import well_anon_tool_lock as lock

MODES = {
    "well_trace_lineage": ("recall", "trend", "context", "chain"),
    "well_assess_homeostasis": (
        "sleep", "fatigue", "readiness", "empathize", "critique", "dignity",
        "redteam", "maruah", "medical_query",
    ),
    "well_validate_vitality": ("readiness", "classify", "niat", "coupled", "cabar", "falsify"),
    "well_assess_reliability": ("health", "vitals", "machine", "model"),
    "well_guard_dignity": ("consent", "boundary", "shadow"),
    "well_registry_status": ("status", "full"),
}
EXTRA = {
    "well_assess_homeostasis": {"subject": "operator", "decision_class": "C5"},
    "well_validate_vitality": {
        "intent": "test", "context": "x", "task_description": "read a file", "decision_class": "C5",
    },
    "well_guard_dignity": {"subject": "a colleague", "claim_class": "PATTERN"},
    "well_health_check": {"include_federation": False},
}


def _write_state(folder, truth, good):
    now = datetime.now(UTC).isoformat()
    clarity, slept, load, score, tired = (9.4, 8.2, 1.1, 93.7, 0.6) if good else (2.3, 3.1, 9.2, 21.9, 8.8)
    floors = [] if good else ["W1_SLEEP", "W5_COGNITIVE_ENTROPY"]
    metrics = {
        "cognitive": {"clarity": clarity, "decision_fatigue": 10 - clarity},
        "sleep": {"last_night_hours": slept, "sleep_debt_days": 0.1 if good else 6.7},
        "stress": {"subjective_load": load},
        "derived": {"mood": "calm" if good else "irritable", "fatigue": tired},
    }
    state = {
        "timestamp": now, "truth_status": truth, "well_score": score,
        "floors_violated": floors, "metrics": metrics, "operator_id": "arif",
        "identity": "WELL", "role": "Body / Human Intelligence", "authority": "REFLECT_ONLY",
    }
    events = [
        {
            "epoch": now, "event": "WELL_LOG", "well_score": score - i,
            "floors_violated": floors, "metrics_snapshot": metrics,
            "note": "good" if good else "bad", "environment": "PROD",
        }
        for i in range(5)
    ]
    (folder / "state.json").write_text(json.dumps(state))
    (folder / "events.jsonl").write_text("".join(json.dumps(e) + "\n" for e in events))


def _flat(value, path=""):
    if isinstance(value, str) and value[:1] in ("{", "["):
        try:
            value = json.loads(value)
        except ValueError:
            pass
    if isinstance(value, dict):
        return {k: v for name, item in value.items() for k, v in _flat(item, f"{path}.{name}").items()}
    if isinstance(value, list):
        return {k: v for i, item in enumerate(value) for k, v in _flat(item, f"{path}[{i}]").items()}
    return {path: value}


# A response-generation timestamp is not operator state: it changes every call,
# and a short-lived cache can freeze it within one state so it straddles a second
# boundary across states and looks state-dependent. Exclude a field only when its
# value is an ISO-8601 timestamp in BOTH states -- the operator's readings are
# numbers and floor labels, never timestamps, so this hides no real reading.
_TS_RE = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d")


def _is_timestamp(v):
    return isinstance(v, str) and bool(_TS_RE.match(v))


def _depends(seen):
    """Fields that hold still when asked twice and change with the state."""
    (g1, g2), (b1, b2) = seen
    steady = {f for f in set(g1) | set(b1) if g1.get(f) == g2.get(f) and b1.get(f) == b2.get(f)}
    return {
        f for f in steady
        if g1.get(f) != b1.get(f)
        and not (_is_timestamp(g1.get(f)) and _is_timestamp(b1.get(f)))
    }


async def _ask(client, kind, name, args):
    """The whole answer as flat fields, or the refusal as text."""
    try:
        if kind == "tool":
            result = await client.call_tool(name, args, raise_on_error=False)
            text = "".join(getattr(part, "text", "") or "" for part in result.content or [])
            return text if result.is_error else _flat({"text": text, "data": result.structured_content})
        if kind == "resource":
            return _flat([part.text for part in await client.read_resource(name)])
        got = await client.get_prompt(name, args)
        return _flat([message.model_dump(mode="json") for message in got.messages])
    except Exception as exc:  # the refusal is what is under test
        return str(exc)


@pytest.fixture
def ask_all(monkeypatch, tmp_path):
    """Ask everything WELL offers under both states: {question: (refusal, depends)}."""
    monkeypatch.setattr(server, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(server, "EVENTS_PATH", tmp_path / "events.jsonl")
    monkeypatch.setenv(lock.TOKEN_ENV, "s3cret")
    monkeypatch.setattr(server, "_get_live_G", lambda: (None, "not asked in tests"))
    sensor = {}  # the host's login records, read as a sign of the operator's state
    monkeypatch.setattr(vitality_gate, "_load_machine_sensor", lambda: sensor)
    # Any session id passes the session guard, so it does not protect anything here.
    guards = [m for m in server.mcp.middleware if "Session" not in type(m).__name__]
    monkeypatch.setattr(server.mcp, "middleware", guards)

    async def go(truth):
        out = {}
        async with Client(server.mcp) as client:
            questions = [("tool", name, dict(EXTRA.get(name, {}))) for name in sorted(lock.OPEN_TOOLS)]
            questions += [
                ("tool", name, {**EXTRA.get(name, {}), "mode": mode})
                for name, modes in MODES.items() for mode in modes
            ]
            questions += [("resource", str(r.uri), None) for r in await client.list_resources()]
            questions += [
                ("prompt", p.name, {a.name: "test" for a in p.arguments or [] if a.required})
                for p in await client.list_prompts()
            ]
            for kind, name, args in questions:
                seen = []
                for good in (True, False):
                    _write_state(tmp_path, truth, good)
                    sensor.update(
                        readiness_score=0.9 if good else 0.1,
                        sleep={"sleeping": not good},
                        sessions={"human": 1 if good else 7},
                    )
                    seen.append([await _ask(client, kind, name, args) for _ in range(2)])
                key = (kind, name, (args or {}).get("mode", ""))
                refusal = next((a for pair in seen for a in pair if isinstance(a, str)), None)
                if refusal is not None:
                    out[key] = (refusal, False)
                    continue
                out[key] = (None, bool(_depends(seen)))
        return out

    def run(http, token, truth="VERIFIED"):
        monkeypatch.setattr(lock, "_bearer_from_request", lambda: (http, token))
        return asyncio.run(go(truth))

    return run


def _is_open(kind, name, mode):
    if kind == "tool":
        return not lock.is_locked(name, mode)
    return name in (lock.OPEN_RESOURCES if kind == "resource" else lock.OPEN_PROMPTS)


@pytest.mark.parametrize("truth", ["VERIFIED", "OPERATOR_REPORTED"])
@pytest.mark.parametrize("token", [None, "wrong"])
def test_no_answer_to_a_stranger_depends_on_the_operator(ask_all, truth, token):
    got = ask_all(http=True, token=token, truth=truth)
    assert [q for q, (_, depends) in got.items() if depends] == []
    locked = {q for q, (refusal, _) in got.items() if refusal and "_LOCKED" in refusal}
    assert locked == {q for q in got if not _is_open(*q)}


@pytest.mark.parametrize("http,token", [(True, "s3cret"), (False, None)])
def test_operator_and_local_callers_still_get_everything(ask_all, http, token):
    got = ask_all(http, token)
    assert [q for q, (refusal, _) in got.items() if refusal and "_LOCKED" in refusal] == []
    # The method can see the state: everything it finds is what strangers are refused.
    depends = {q for q, (_, d) in got.items() if d}
    assert len(depends) > 15
    offenders = sorted(q for q in depends if _is_open(*q))
    assert not offenders, f"state-revealing yet open to anonymous: {offenders}"


def test_every_open_name_exists(ask_all):
    got = ask_all(http=True, token=None)
    names = {(kind, name) for kind, name, _ in got}
    assert {("resource", n) for n in lock.OPEN_RESOURCES} <= names
    assert {("prompt", n) for n in lock.OPEN_PROMPTS} <= names
    assert all(set(modes) - {""} <= set(MODES[t]) for t, modes in lock.OPEN_MODES.items())


def test_anything_new_is_locked_until_someone_opens_it(monkeypatch):
    monkeypatch.setattr(lock, "_bearer_from_request", lambda: (True, None))
    assert lock.is_authorized("well_trace_lineage", "brand_new") is False
    assert lock.is_authorized("well_trace_lineage", "") is False
    assert lock.is_resource_authorized("well://brand/new") is False
    assert lock.is_prompt_authorized("prompt_brand_new") is False


def test_no_web_page_shown_to_a_stranger_depends_on_the_operator(tmp_path):
    """Starts the server as production does: an earlier /health filter sat in a handler nobody served."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    env = {
        **os.environ, "HOST": "127.0.0.1", "PORT": str(port), lock.TOKEN_ENV: "s3cret",
        "WELL_STATE_PATH": str(tmp_path / "state.json"),
        "WELL_EVENTS_PATH": str(tmp_path / "events.jsonl"),
        "WELL_VAULT_PATH": str(tmp_path / "ledger.jsonl"),
    }
    quiet = {"stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL}
    process = subprocess.Popen(
        [sys.executable, "server.py"], cwd=Path(server.__file__).parent, env=env, **quiet
    )

    def get(path, headers):
        request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers)
        with urllib.request.urlopen(request, timeout=10) as reply:
            return _flat(json.load(reply))

    proxied = {"X-Forwarded-For": "203.0.113.9"}
    callers = {
        "stranger": proxied,
        "stranger, other header": {"CF-Connecting-IP": "203.0.113.9"},
        "wrong token": {**proxied, "Authorization": "Bearer wrong"},
        "operator": {**proxied, "Authorization": "Bearer s3cret"},
        "kernel on this machine": {},
    }
    try:
        give_up = time.monotonic() + 90
        while True:
            try:
                get("/health", {})
                break
            except OSError:
                assert process.poll() is None and time.monotonic() < give_up
                time.sleep(0.2)
        found = {}
        for who, headers in callers.items():
            for path in ("/health", "/tools", "/api/build-info", "/.well-known/mcp.json"):
                seen = []
                for good in (True, False):
                    _write_state(tmp_path, "VERIFIED", good)
                    seen.append([get(path, headers) for _ in range(2)])
                if _depends(seen):
                    found[who, path] = _depends(seen)
    finally:
        process.terminate()
        process.wait(20)
    signal = {".well_signal"}
    assert found == {("operator", "/health"): signal, ("kernel on this machine", "/health"): signal}
