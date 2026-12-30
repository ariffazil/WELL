"""SEC 2026-12-30: anonymous-caller lock for non-read tools."""
import asyncio

import pytest
from fastmcp import Client, FastMCP

import well_anon_tool_lock as lock


def _server():
    m = FastMCP("t")

    @m.tool(name="well_check_repair")
    def locked() -> str:
        return "ran"

    @m.tool(name="well_health_check")
    def open_tool() -> str:
        return "ran"

    m.add_middleware(lock.AnonToolLockMiddleware())
    return m


def _call(name):
    async def go():
        async with Client(_server()) as c:
            return await c.call_tool(name, {}, raise_on_error=False)
    return asyncio.run(go())


@pytest.mark.parametrize(
    "http,token,env,ok",
    [
        (False, None, "", True),           # stdio: no network exposure
        (True, None, "s3cret", False),     # anonymous HTTP
        (True, "wrong", "s3cret", False),  # bad token
        (True, "s3cret", "", False),       # env unset -> fail closed
        (True, "s3cret", "s3cret", True),  # operator
    ],
)
def test_locked_tool(monkeypatch, http, token, env, ok):
    monkeypatch.setattr(lock, "_bearer_from_request", lambda: (http, token))
    monkeypatch.setenv(lock.TOKEN_ENV, env)
    r = _call("well_check_repair")
    assert r.is_error is (not ok)
    if not ok:
        assert "TOOL_LOCKED" in str(r.content[0].text)


def test_unlocked_tool_stays_open(monkeypatch):
    monkeypatch.setattr(lock, "_bearer_from_request", lambda: (True, None))
    monkeypatch.setenv(lock.TOKEN_ENV, "")
    assert _call("well_health_check").is_error is False


def test_allowlist():
    for n in ["well_check_repair", "well_classify_substrate", "brand_new_tool"]:
        assert lock.is_locked(n), n
    for n in ["well_health_check", "well_assess_homeostasis", "well_registry_status"]:
        assert not lock.is_locked(n), n


def test_unlisted_new_tool_locked_over_http(monkeypatch):
    monkeypatch.setattr(lock, "_bearer_from_request", lambda: (True, None))
    monkeypatch.setenv(lock.TOKEN_ENV, "s3cret")
    assert lock.is_authorized("brand_new_tool") is False
