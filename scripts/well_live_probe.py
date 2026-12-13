#!/usr/bin/env python3
"""Read-only probe of the live WELL MCP surface (:18083) for the T02 negative test.

Calls every tool that tools/list advertises (plus the argument cases below), saves each
raw output under --out, and prints the surface_contract.scan_banned() summary.

- Never prints the bearer token or the session id: credentials come from
  WELL_MCP_URL / WELL_MCP_TOKEN or the [well] section of ~/.mcps/credentials.
- Writes nothing to WELL: every tool called is a REFLECT_ONLY assessment.
- No named human is passed to any tool (well_guard_dignity may log the sentence it reads).

Transport facts (witnessed 2026-12-12): the route is /mcp with NO trailing slash (/mcp/
answers 307); tools/list and tools/call need the Mcp-Session-Id header that initialize
issues, so the probe opens a session and deletes it when done.

Usage:
  python3 scripts/well_live_probe.py --out /tmp/opencode/well_probe [--quiet]

Exit code 0 = probe ran (read the summary for hits); 2 = the surface was not measured.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import surface_contract as sc  # noqa: E402

CREDS = Path("~/.mcps/credentials").expanduser()

# Argument cases per advertised tool. A tool missing here is still called with {}.
CASES: dict[str, list[dict]] = {
    "well_machine_diagnose": [{}, {"task_id": "recovery:well"}],
    "well_machine_recommend": [{}, {"issue_type": "zombie"}, {"issue_type": "all"}],
    "well_assess_reliability": [{}, {"mode": "machine"}, {"mode": "vitals"}],
    "well_assess_homeostasis": [
        {},
        {"mode": "fatigue", "sleep_hours": -5},
        {"decision_class": "C4"},
    ],
    "well_validate_vitality": [{}, {"mode": "readiness"}, {"decision_class": "C4"}],
    "well_classify_substrate": [{"subject": "the server"}, {"subject": "civilization"}],
    "well_trace_lineage": [{}, {"limit": 5}],
    "well_check_repair": [{}, {"decision_class": "C2", "task_description": "probe"}],
    "well_guard_dignity": [
        {"mode": "consent"},
        {
            "mode": "dignity",
            "subject": "a person",
            "dignity_preservation": 0.6,
            "coercion_signals": [],
            "reductionism_risk": 0.2,
            "claim_class": "PATTERN",
        },
    ],
    "well_registry_status": [{}, {"mode": "full"}],
}


def _creds() -> tuple[str, str]:
    url = os.environ.get("WELL_MCP_URL", "")
    token = os.environ.get("WELL_MCP_TOKEN", "")
    if url and token:
        return url, token
    section, found = None, {}
    for line in CREDS.read_text().splitlines():
        s = line.strip()
        if s.startswith("[") and s.endswith("]"):
            section = s[1:-1].strip().lower()
            continue
        if section == "well" and "=" in s and not s.startswith("#"):
            k, v = s.split("=", 1)
            found[k.strip().lower()] = v.strip()
    url, token = found.get("url", ""), found.get("token", "")
    if not url or not token:
        raise SystemExit("no WELL MCP url/token in env or ~/.mcps/credentials [well]")
    return url, token


def _decoded(payload: object) -> object:
    """Return the tool's own JSON (content[0].text decoded) or the error envelope."""
    if not isinstance(payload, dict):
        return payload
    if "error" in payload:
        return payload
    res = payload.get("result")
    if not isinstance(res, dict):
        return payload
    content = res.get("content")
    if isinstance(content, list) and content and isinstance(content[0], dict):
        t = content[0].get("text")
        if isinstance(t, str):
            try:
                return json.loads(t)
            except json.JSONDecodeError:
                return {"_text": t}
    if res.get("structuredContent") is not None:
        return res["structuredContent"]
    return payload


def _body_json(text: str) -> object:
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("data:"):
            text = line[5:].strip()
            break
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        return {"unparsed": text[:600]}


class Client:
    """Session-aware JSON-RPC client for one probe run."""

    def __init__(self, url: str, token: str):
        self.ep = url.rstrip("/")
        self._token = token
        self.sid: str | None = None

    def _request(
        self, body: dict | None, method: str = "POST"
    ) -> tuple[int, dict, str]:
        headers = {
            "Authorization": f"Bearer {self._token}",
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
            "MCP-Protocol-Version": "2025-06-18",
        }
        if self.sid:
            headers["Mcp-Session-Id"] = self.sid
        req = urllib.request.Request(
            self.ep,
            data=json.dumps(body).encode() if body is not None else None,
            method=method,
            headers=headers,
        )
        try:
            with urllib.request.urlopen(req, timeout=45) as r:
                return (
                    r.status,
                    {k.lower(): v for k, v in r.headers.items()},
                    r.read().decode(errors="replace"),
                )
        except urllib.error.HTTPError as e:
            return (
                e.code,
                {k.lower(): v for k, v in e.headers.items()},
                e.read().decode(errors="replace"),
            )
        except Exception as e:  # noqa: BLE001 - a timeout is a recorded result, never a crash
            return 0, {}, json.dumps({"transport_error": f"{type(e).__name__}: {e}"})

    def open(self) -> None:
        code, headers, text = self._request(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "well-live-probe", "version": "1"},
                },
            }
        )
        self.sid = headers.get("mcp-session-id") or None
        if code != 200 or not self.sid:
            raise RuntimeError(
                f"initialize failed: http={code} session={'yes' if self.sid else 'no'}"
            )
        self._request({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def call(self, method: str, params: dict | None) -> tuple[int, object]:
        code, _headers, text = self._request(
            {"jsonrpc": "2.0", "id": 2, "method": method, "params": params or {}}
        )
        return code, _body_json(text)

    def close(self) -> None:
        if self.sid:
            try:
                self._request(None, method="DELETE")
            except Exception:  # noqa: BLE001 - best-effort session cleanup
                pass


def probe(outdir: Path, quiet: bool = False) -> dict:
    url, token = _creds()
    outdir.mkdir(parents=True, exist_ok=True)
    client = Client(url, token)
    client.open()
    try:
        http_list, listed = client.call("tools/list", None)
        tools = (
            listed.get("result", {}).get("tools", [])
            if isinstance(listed, dict) and isinstance(listed.get("result"), dict)
            else []
        )
        names = [t.get("name") for t in tools if isinstance(t, dict)]
        (outdir / "tools_list.json").write_text(
            json.dumps({"http": http_list, "reply": listed}, indent=1)[:900000]
        )

        results = []
        for name in names:
            for args in CASES.get(name, [{}]):
                t0 = time.time()
                http, payload = client.call(
                    "tools/call", {"name": name, "arguments": args}
                )
                decoded = _decoded(payload)
                hard = sc.scan_banned(decoded)
                # FastMCP serialises the return value a SECOND time as structuredContent;
                # scan that channel too (555-ASI finding, 2026-12-12).
                _struct = (
                    payload.get("result", {}).get("structuredContent")
                    if isinstance(payload, dict) and isinstance(payload.get("result"), dict)
                    else None
                )
                hard_struct = sc.scan_banned(_struct) if isinstance(_struct, dict) else []
                soft = [
                    h
                    for h in sc.scan_banned(decoded, include_soft=True)
                    if h["severity"] == "soft"
                ]
                rec = {
                    "tool": name,
                    "args": args,
                    "http": http,
                    "ms": int((time.time() - t0) * 1000),
                    "is_error": bool(
                        isinstance(payload, dict)
                        and isinstance(payload.get("result"), dict)
                        and payload["result"].get("isError")
                    ),
                    "hard_hits": hard,
                    "hard_hits_structured": hard_struct,
                    "soft_hits": soft,
                    "decoded": decoded,
                }
                fn = f"{name}__{'_'.join(f'{k}.{v}' for k, v in sorted(args.items())) or 'default'}.json"
                (outdir / fn).write_text(
                    json.dumps(rec, indent=1, default=str)[:600000]
                )
                results.append(rec)
                if not quiet:
                    print(
                        f"{name:28s} {json.dumps(args)[:44]:46s} http={http} err={rec['is_error']!s:5s} "
                        f"hard={len(hard)} hard_struct={len(hard_struct)} soft={len(soft)}"
                    )
    finally:
        client.close()

    summary = {
        "probed_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "tools_list_http": http_list,
        "tools_listed": len(names),
        "tool_names": names,
        "calls": len(results),
        "tools_with_hard_hits": sorted({r["tool"] for r in results if r["hard_hits"]}),
        "hard_hit_count": sum(len(r["hard_hits"]) for r in results),
        "hard_hit_count_structured": sum(
            len(r.get("hard_hits_structured", [])) for r in results
        ),
        "tools_with_hard_hits_structured": sorted(
            {r["tool"] for r in results if r.get("hard_hits_structured")}
        ),
        "http_errors": [
            {"tool": r["tool"], "args": r["args"], "http": r["http"]}
            for r in results
            if r["http"] != 200
        ],
        "error_calls": [
            {"tool": r["tool"], "args": r["args"]} for r in results if r["is_error"]
        ],
    }
    (outdir / "summary.json").write_text(json.dumps(summary, indent=1))
    return summary


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", required=True)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    try:
        s = probe(Path(a.out), a.quiet)
    except SystemExit as e:
        print(f"PROBE FAILED: {e}")
        return 2
    except Exception as e:  # noqa: BLE001 - report, never hide the cause
        print(f"PROBE FAILED: {type(e).__name__}: {e}")
        return 2
    print(json.dumps(s, indent=1))
    if s["tools_listed"] == 0:
        # An empty list proves only "nothing resolved" — never a clean scan.
        print("PROBE FAILED: tools/list returned 0 tools — see tools_list.json")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
