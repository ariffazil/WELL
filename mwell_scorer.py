"""THE single M-WELL scorer — one owner (tracker T01 · FED-REPAIR-RUN2-20261212).

Moved out of server.py so vitality_gate can import it without loading the 23k-line
server module. diagnose / reliability / recommend / vitality_gate all read the same
function, so no tool can answer CRITICAL while another answers AMBER for one snapshot.

Signal enum: GREEN | AMBER | RED | UNKNOWN — observational only; WELL never emits
constitutional verdict words (T02).
"""

from __future__ import annotations

import datetime
import json
from typing import Any

__all__ = ["SIGNAL_ORDER", "worse", "assess_snapshot"]


# ═══ T01 (WELL-REALITY-CLOSURE-20261212): THE single M-WELL scorer ═════════
# One machine_state.json snapshot -> one signal + score + issues, consumed by
# well_machine_diagnose / _build_machine_enrichment (reliability) /
# well_machine_recommend / validate_vitality(machine plane).
# Signal enum: GREEN | AMBER | RED | UNKNOWN — observational only; WELL never
# emits constitutional verdict words (T02). Rules ported verbatim from the
# diagnose sections so per-tool severity can no longer diverge.
SIGNAL_ORDER = {"UNKNOWN": -1, "GREEN": 0, "AMBER": 1, "RED": 2}


def worse(a: str, b: str) -> str:
    """Return the more severe of two M-WELL signals (UNKNOWN is not worse)."""
    return max(a, b, key=lambda s: SIGNAL_ORDER.get(s, -1))


def assess_snapshot(ms: Any, now: float | None = None) -> dict[str, Any]:
    """Score one immutable machine_state.json snapshot.

    Returns {signal, score(0-100|None), issues[], state_digest, detail{}}.
    Identical snapshots + policy version => identical severity and issue list
    (T01 acceptance). Missing/stale telemetry => UNKNOWN, never a guess.
    """
    now = (
        now
        if now is not None
        else datetime.datetime.now(datetime.timezone.utc).timestamp()
    )
    if not isinstance(ms, dict) or not ms:
        return {
            "signal": "UNKNOWN",
            "score": None,
            "issues": ["machine telemetry unavailable"],
            "state_digest": None,
            "detail": {},
        }
    # ── T03 staleness gate: fresh machine evidence only ──
    age_s: float | None = None
    try:
        _ts = ms.get("timestamp")
        if _ts:
            from datetime import datetime as _dt

            _t = _dt.fromisoformat(str(_ts).replace("Z", "+00:00"))
            if _t.tzinfo is None:
                _t = _t.replace(tzinfo=datetime.timezone.utc)
            age_s = max(0.0, now - _t.timestamp())
    except Exception:
        age_s = None
    if age_s is None or age_s > 1800:
        return {
            "signal": "UNKNOWN",
            "score": None,
            "issues": [f"machine telemetry stale or unparseable (age_seconds={age_s})"],
            "state_digest": None,
            "detail": {"telemetry_age_seconds": age_s},
        }
    import hashlib as _hl_mw

    try:
        digest = (
            "sha256:"
            + _hl_mw.sha256(
                json.dumps(ms, sort_keys=True, default=str).encode("utf-8")
            ).hexdigest()
        )
    except Exception:
        digest = None

    cpu = ms.get("cpu", {}) or {}
    mem = ms.get("memory", {}) or {}
    disk = ms.get("disk", {}) or {}
    pressure = ms.get("pressure", {}) or {}
    services = ms.get("services", {}) or {}
    docker_list = ms.get("docker", []) or []
    if not isinstance(docker_list, list):
        docker_list = []
    zombies = ms.get("zombies")
    # Snapshot shape: collectors may store zombies as an int count or a dict.
    if isinstance(zombies, dict):
        _z_raw = zombies.get("count", ms.get("zombie_count", 0))
    else:
        _z_raw = zombies if zombies is not None else ms.get("zombie_count", 0)
    try:
        z_count = int(_z_raw or 0)
    except (TypeError, ValueError):
        z_count = 0

    issues: list[str] = []
    signal = "GREEN"
    score = 100.0

    def _hit(sev: str, pts: float, msg: str) -> None:
        nonlocal signal, score
        signal = worse(signal, sev)
        score = max(0.0, score - pts)
        issues.append(msg)

    # ── CPU (same thresholds as the former diagnose section) ──
    try:
        import os as _os_mw

        _cores_default = _os_mw.cpu_count() or 4
    except Exception:
        _cores_default = 4
    cores = int(cpu.get("cores") or _cores_default)
    load_1m = cpu.get("load_1m", 0) or 0
    load_ratio = load_1m / max(cores, 1)
    iowait = cpu.get("iowait_pct", 0) or 0
    if load_ratio > 4 or iowait > 20:
        _hit(
            "RED",
            25,
            f"CPU strained: load={load_1m:.1f} ({load_ratio:.1f}/core) iowait={iowait:.0f}%",
        )
    elif load_ratio > 2:
        _hit("AMBER", 10, f"CPU moderately loaded: {load_ratio:.1f}/core")

    # ── Memory pressure (PSI-gated, zram-aware — never occupancy alone) ──
    total_kb = max(mem.get("total_kb", 1) or 1, 1)
    avail_pct = (mem.get("available_kb", 0) or 0) / total_kb * 100
    mem_psi_some = pressure.get("memory_some_avg10", 0) or 0
    mem_psi_full = pressure.get("memory_full_avg10", 0) or 0
    if mem_psi_full >= 5 or mem_psi_some >= 20:
        _hit(
            "RED",
            25,
            f"Memory pressure RED: PSI some={mem_psi_some:.1f} full={mem_psi_full:.1f}",
        )
    elif mem_psi_some >= 5:
        _hit("AMBER", 10, f"Memory pressure AMBER: PSI some={mem_psi_some:.1f}")
    if avail_pct < 10:
        _hit("RED", 30, f"Memory CRITICAL: {avail_pct:.0f}% available")

    # ── Disk (percentage + evidence reconciliation lives in diagnose display) ──
    disk_pct = disk.get("root_used_pct", 0) or 0
    if disk_pct > 95:
        _hit("RED", 20, f"Disk {disk_pct:.0f}% used -- critical")
    elif disk_pct > 85:
        _hit("AMBER", 10, f"Disk {disk_pct:.0f}% used -- investigate growth")

    # ── CPU PSI contention ──
    cpu_psi = pressure.get("cpu_some_avg10")
    if isinstance(cpu_psi, (int, float)):
        if cpu_psi > 40.0:
            _hit(
                "RED",
                15,
                f"CPU PSI contention high: cpu_some_avg10={cpu_psi:.1f}% (>40%)",
            )
        elif cpu_psi > 25.0:
            _hit("AMBER", 8, f"CPU PSI elevated: cpu_some_avg10={cpu_psi:.1f}% (>25%)")

    # ── Services ──
    dead_services: list[str] = []
    for name, svc in sorted(services.items()) if isinstance(services, dict) else []:
        active = svc.get("active", False) if isinstance(svc, dict) else False
        restarts = svc.get("restart_count", 0) if isinstance(svc, dict) else 0
        if not active:
            dead_services.append(str(name))
            _hit("RED", 25, f"Service DOWN: {name}")
        elif isinstance(restarts, (int, float)) and restarts > 5:
            _hit("AMBER", 5, f"Service {name}: {int(restarts)} restarts (unstable)")

    # ── Docker ──
    unhealthy = [
        str(c.get("name", "?"))
        for c in docker_list
        if isinstance(c, dict) and c.get("health_status") == "unhealthy"
    ]
    if unhealthy:
        _hit("AMBER", 8, f"Docker UNHEALTHY: {', '.join(unhealthy[:5])}")

    # ── Zombies (NEW: the contradiction ChatGPT/Claude caught — one scorer
    #    owns zombie evidence so no tool can silently omit or inflate it) ──
    if z_count > 100:
        _hit(
            "RED",
            15,
            f"Zombie processes: {z_count} (unreaped children -- parent service wedged)",
        )
    elif z_count > 0:
        _hit(
            "AMBER",
            8,
            f"Zombie processes: {z_count} (unreaped children -- parent service wedged)",
        )

    # ── T01 (FED-REPAIR-RUN2-20261212): detections ported from the retired legacy
    #    scorer (_well_assess_machine_telemetry) so that one scorer loses nothing.
    #    Thresholds and hysteresis are verbatim; legacy CRITICAL -> RED, DEGRADED -> AMBER. ──
    history = ms.get("history") or []
    if not isinstance(history, list):
        history = []
    recent = history[-3:] if len(history) >= 3 else history

    def _persists(check_fn, required: int = 3) -> bool:
        if len(recent) < required:
            return bool(history) and check_fn(history[-1])
        return sum(1 for h in recent if isinstance(h, dict) and check_fn(h)) >= required

    cpu_idle = cpu.get("idle_pct", 100)
    if _persists(lambda h: h.get("cpu_idle_pct", 100) < 5):
        _hit("RED", 25, f"CPU idle sustained at {cpu_idle}% (<5%)")
    elif _persists(lambda h: h.get("cpu_idle_pct", 100) < 20):
        _hit("AMBER", 10, f"CPU idle sustained at {cpu_idle}% (<20%)")

    cpu_psi_60 = pressure.get("cpu_some_avg60")
    if isinstance(cpu_psi_60, (int, float)) and cpu_psi_60 > 50:
        _hit("RED", 15, f"CPU PSI some_avg60={cpu_psi_60:.1f}% (>50%)")

    for _res_name, _psi_key in (
        ("Memory", "memory_full_avg60"),
        ("I/O", "io_full_avg60"),
    ):
        _full_60 = pressure.get(_psi_key)
        if not isinstance(_full_60, (int, float)):
            continue
        if _full_60 >= 25:
            _hit(
                "RED",
                20,
                f"{_res_name} FULL pressure: {_psi_key}={_full_60:.1f}% of the window",
            )
        elif _full_60 >= 5:
            _hit(
                "AMBER",
                10,
                f"{_res_name} FULL pressure: {_psi_key}={_full_60:.1f}% of the window",
            )

    if _persists(
        lambda h: (h.get("mem_available_kb", total_kb) or total_kb) / total_kb * 100 < 5
    ):
        _hit("RED", 25, f"Memory available sustained below 5% ({avail_pct:.1f}%)")

    _entropy = ms.get("entropy_avail")
    if isinstance(_entropy, (int, float)) and _entropy < 100:
        _hit(
            "RED",
            15,
            f"Entropy low: {_entropy} bits (<100) -- TLS/SSH operations may hang",
        )

    # Disk-swap share: zram is compressed RAM, not disk pressure. The collector may
    # supply zram_used_kb; /proc/swaps is the fallback when it does not.
    _swap_total_kb = max(mem.get("swap_total_kb", 1) or 1, 1)
    _swap_used_pct = (mem.get("swap_used_kb", 0) or 0) / _swap_total_kb * 100
    _zram_kb = mem.get("zram_used_kb")
    if not isinstance(_zram_kb, (int, float)):
        _zram_kb = 0
        try:
            for _ln in open("/proc/swaps").read().splitlines()[1:]:
                _f = _ln.split()
                if len(_f) >= 4 and _f[0].startswith("/dev/zram"):
                    _zram_kb += int(_f[3])
        except (OSError, ValueError, IndexError):
            _zram_kb = 0
    _disk_swap_pct = max(_swap_used_pct - _zram_kb / _swap_total_kb * 100, 0)
    if _disk_swap_pct > 50 or (mem_psi_full >= 5 and _swap_used_pct > 80):
        _hit(
            "AMBER",
            10,
            f"Swap pressure: {_swap_used_pct:.0f}% used "
            f"(disk-swap {_disk_swap_pct:.0f}%)",
        )

    if not issues:
        issues = ["no issues detected"]
    return {
        "signal": signal,
        "score": round(score, 1),
        "issues": issues,
        "state_digest": digest,
        "detail": {
            "telemetry_age_seconds": round(age_s, 1) if age_s is not None else None,
            "zombie_count": z_count,
            "dead_services": dead_services,
            "disk_used_pct": disk_pct,
            "cpu_psi_some_avg10": cpu_psi,
            "mem_psi_some_avg10": mem_psi_some,
            "mem_psi_full_avg10": mem_psi_full,
            "unhealthy_containers": unhealthy,
        },
    }
