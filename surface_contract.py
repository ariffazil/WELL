"""WELL public output contract — the signal enum, the legacy-word map, the T02 boundary.

Tracker T02 (WELL-FIX-PLAN-COMPILED-20261212): grep all 10 tool outputs — no
HOLD / SEAL / VOID / SABAR / verdict outside the constraints text. WELL's authority
ceiling is REFLECT_ONLY (AGENTS.md sections 3 and 5): it never issues constitutional
verdicts.

One owner for that rule: this module.
- scan_banned()  — the negative test (the live probe and tests call it).
- to_surface()   — the public boundary. The call-time conformance middleware applies it
                   to every tool result: legacy verdict KEYS become signal/state keys and
                   legacy verdict WORDS become the signal enum. Internal code may keep its
                   vocabulary; what leaves the organ is translated here, once.

Signal enum is the tracker's: GREEN | AMBER | RED | UNKNOWN (uppercase).

Token rules:
- "_" and "-" are separators, so WELL_HOLD and 888_HOLD are verdict tokens.
- a verdict word with any uppercase letter is a hard hit; all-lowercase prose
  ("hold the line") is a soft hit — reported when asked for, never a failure.
- any key or value token starting with "verdict" is a hard hit.
- a field whose name contains "constraint" is the one place the words may appear.
"""

from __future__ import annotations

import re
from typing import Any

SIGNAL_ENUM = ("GREEN", "AMBER", "RED", "UNKNOWN")
BANNED_WORDS = ("HOLD", "SEAL", "VOID", "SABAR")

# Legacy internal words -> signal enum. Moved here from server._WELL_ADVISORY_SIGNAL_MAP
# (which lowercased the enum); values are the tracker's uppercase enum.
LEGACY_SIGNAL_MAP: dict[str, str] = {
    "SEAL": "GREEN",
    "PASS": "GREEN",
    "WELL_PASS": "GREEN",
    "GREEN": "GREEN",
    "PROCEED": "GREEN",
    "NOMINAL": "GREEN",
    "CLEAN": "GREEN",
    "HEALTHY": "GREEN",
    "PRESERVED": "GREEN",
    "ADVISORY_READY": "GREEN",
    "STABLE": "GREEN",
    "OPTIMAL": "GREEN",
    "READY": "GREEN",
    "REGISTRY_PASS": "GREEN",
    "PROVISIONAL": "AMBER",
    "HOLD": "AMBER",
    "888-HOLD": "AMBER",
    "QUALIFY": "AMBER",
    "SABAR": "AMBER",
    "WARNING": "AMBER",
    "COMPULSORY_REALLOCATION": "AMBER",
    "AMBER": "AMBER",
    "PAUSED": "AMBER",
    "REDUCE_LOAD": "AMBER",
    "RECOVER": "AMBER",
    "DEFER": "AMBER",
    "STRAINED": "AMBER",
    "REGISTRY_DRIFT": "AMBER",
    "CLAIM_CLASS_DIGNITY_HOLD": "AMBER",
    "WARN": "RED",
    "VOID": "RED",
    "VOID_TELEMETRY": "RED",
    "FAIL": "RED",
    "SYSTEM_HOLD": "RED",
    "RED": "RED",
    "DIRTY": "RED",
    "FRAGMENTED": "RED",
    "ADVISORY_BLOCKED": "RED",
    "UNKNOWN": "UNKNOWN",
    "INSUFFICIENT_DATA": "UNKNOWN",
    "UNAVAILABLE": "UNKNOWN",
    "UNREACHABLE": "UNKNOWN",
    "MIGRATION_IN_FLIGHT": "UNKNOWN",
}

_BANNED_LOWER = tuple(w.lower() for w in BANNED_WORDS)
_CONSTRAINT_TOKENS = ("constraint",)
_SPLIT = re.compile(r"[^A-Za-z0-9]+")
_KEY_VERDICT = re.compile(r"verdict", re.IGNORECASE)
_KEY_BANNED = re.compile(r"(?i)(?<![A-Za-z0-9])(hold|seal|void|sabar)(?![A-Za-z0-9])")
_KEY_BANNED_RENAME = {
    "hold": "paused",
    "seal": "locked",
    "void": "invalid",
    "sabar": "waiting",
}
_SEVERITY_ORDER = {"UNKNOWN": 0, "GREEN": 1, "AMBER": 2, "RED": 3}


def is_signal(value: Any) -> bool:
    """True only for the four canonical signal values."""
    return isinstance(value, str) and value in SIGNAL_ENUM


def _hit(path: str, token: str, where: str, severity: str = "hard") -> dict[str, str]:
    return {"path": path, "token": token, "where": where, "severity": severity}


def _scan_string(s: str, path: str, include_soft: bool) -> list[dict[str, str]]:
    hits: list[dict[str, str]] = []
    for tok in _SPLIT.split(s):
        if not tok:
            continue
        if tok.lower().startswith("verdict"):
            hits.append(_hit(path, tok, "value"))
            continue
        if tok.upper() in BANNED_WORDS:
            if tok.islower():
                if include_soft:
                    hits.append(_hit(path, tok, "value", "soft"))
            else:
                hits.append(_hit(path, tok, "value"))
    return hits


def scan_banned(
    obj: Any, path: str = "$", include_soft: bool = False
) -> list[dict[str, str]]:
    """Walk a decoded tool output and return every banned token with its path."""
    hits: list[dict[str, str]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            key = str(k)
            p = f"{path}.{key}"
            kl = key.lower()
            if any(t in kl for t in _CONSTRAINT_TOKENS):
                continue
            if any(
                tok.startswith("verdict") or tok in _BANNED_LOWER
                for tok in _SPLIT.split(kl)
            ):
                hits.append(_hit(p, key, "key"))
            hits.extend(scan_banned(v, p, include_soft))
    elif isinstance(obj, (list, tuple)):
        for i, v in enumerate(obj):
            hits.extend(scan_banned(v, f"{path}[{i}]", include_soft))
    elif isinstance(obj, str):
        hits.extend(_scan_string(obj, path, include_soft))
    return hits


def legacy_to_signal(value: Any) -> str | None:
    """Map a legacy verdict word (or a compound like SYSTEM_HOLD) to the enum; else None.

    A bare banned word is mapped only as the WHOLE value, so ordinary prose and
    identifiers are never rewritten ("hold the line" and "threshold" stay untouched).
    """
    if not isinstance(value, str):
        return None
    v = value.strip()
    if not v:
        return None
    up = v.upper()
    if up in LEGACY_SIGNAL_MAP:
        return LEGACY_SIGNAL_MAP[up]
    toks = [t for t in _SPLIT.split(v) if t]
    if len(toks) > 1:
        # a compound verdict token (SYSTEM_HOLD, WELL_HOLD): the banned word must
        # itself be a verdict token (carry an uppercase letter) — "hold the line" is prose.
        mapped = [
            LEGACY_SIGNAL_MAP[t.upper()]
            for t in toks
            if t.upper() in BANNED_WORDS and not t.islower()
        ]
        if mapped:
            return max(mapped, key=lambda s: _SEVERITY_ORDER[s])
    return None


def _rename_key(key: str, verdict_repl: str) -> str:
    new = _KEY_VERDICT.sub(verdict_repl, key)
    return _KEY_BANNED.sub(lambda m: _KEY_BANNED_RENAME[m.group(1).lower()], new)


def _put(
    out: dict, path: str, old_key: str, new_key: str, value: Any, changes: list[dict]
) -> None:
    nk = new_key
    if nk in out:  # never overwrite a real field: keep both, legacy last
        nk = f"{new_key}_legacy"
        while nk in out:
            nk += "_"
    out[nk] = value
    changes.append(
        {
            "path": path,
            "old_key": old_key,
            "new_key": nk,
            "new_value": value
            if isinstance(value, (str, int, float, bool, type(None)))
            else type(value).__name__,
        }
    )


def to_surface(obj: Any, path: str = "$") -> tuple[Any, list[dict]]:
    """Translate one decoded tool output to the public contract. Pure: input is not mutated.

    - a key containing "verdict": value maps to the enum -> key token becomes "signal";
      an unmappable value (a state word such as REGISTRY_DRIFT) is kept under "state".
    - a key holding a bare verdict word (dignity_hold): the word is renamed, value kept.
    - a bare banned word as a value under any other key: replaced by the enum.
    - anything under a "constraint" field is left alone.
    """
    changes: list[dict] = []

    def walk(o: Any, p: str) -> Any:
        if isinstance(o, dict):
            out: dict = {}
            for k, v in o.items():
                key = str(k)
                kp = f"{p}.{key}"
                if any(t in key.lower() for t in _CONSTRAINT_TOKENS):
                    out[key] = v
                    continue
                v = walk(v, kp)
                if _KEY_VERDICT.search(key):
                    sig = legacy_to_signal(v) if isinstance(v, str) else None
                    if sig is not None:
                        _put(out, kp, key, _rename_key(key, "signal"), sig, changes)
                    else:
                        _put(out, kp, key, _rename_key(key, "state"), v, changes)
                elif _KEY_BANNED.search(key):
                    _put(out, kp, key, _rename_key(key, "signal"), v, changes)
                elif isinstance(v, str) and v.strip().upper() in BANNED_WORDS:
                    nv = LEGACY_SIGNAL_MAP[v.strip().upper()]
                    out[key] = nv
                    changes.append(
                        {"path": kp, "old_key": key, "new_key": key, "new_value": nv}
                    )
                else:
                    out[key] = v
            return out
        if isinstance(o, (list, tuple)):
            return [walk(x, f"{p}[{i}]") for i, x in enumerate(o)]
        return o

    return walk(obj, path), changes
