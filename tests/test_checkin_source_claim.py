"""The check-in `source` must not name a channel the tool cannot witness.

The CLI constant claimed `telegram_checkin` for every check-in, including the
ones that arrived from the operator shell — a record asserting a channel the
tool never witnessed. The default is now the truthful `operator_checkin`; a
specific channel is written only when the caller declares it (explicit
argument → `WELL_CHECKIN_SOURCE` → default).

(FI-003, 2026-11-24 — sovereign order "betulkan #2 dan #3".)
"""

from __future__ import annotations

import json

from human_checkin import intake


def test_default_source_names_no_channel_it_cannot_witness():
    assert intake.SOURCE == "operator_checkin", intake.SOURCE
    assert "telegram" not in intake.SOURCE.lower()


def test_resolve_source_precedence(monkeypatch):
    monkeypatch.delenv(intake.SOURCE_ENV, raising=False)
    assert intake.resolve_source() == intake.SOURCE
    assert intake.resolve_source("telegram") == "telegram"
    monkeypatch.setenv(intake.SOURCE_ENV, "cli_session")
    assert intake.resolve_source() == "cli_session"
    assert intake.resolve_source("telegram") == "telegram"


def test_ingest_records_the_resolved_source(monkeypatch, tmp_path):
    monkeypatch.delenv(intake.SOURCE_ENV, raising=False)
    log = tmp_path / "human_checkins.jsonl"
    receipt = intake.ingest("7,7,6", event_log=str(log))
    assert receipt["status"] == "accepted", receipt
    written = json.loads(log.read_text().strip().splitlines()[-1])
    assert written["source"] == "operator_checkin", written["source"]

    monkeypatch.setenv(intake.SOURCE_ENV, "cli_session")
    log2 = tmp_path / "human_checkins2.jsonl"
    receipt2 = intake.ingest("6.5,5,8", event_log=str(log2))
    assert receipt2["status"] == "accepted", receipt2
    written2 = json.loads(log2.read_text().strip().splitlines()[-1])
    assert written2["source"] == "cli_session", written2["source"]


def test_cli_rejects_unknown_option_without_writing():
    from human_checkin.__main__ import main

    assert main(["--bogus", "7,7,6"]) == 1
    assert main(["--source"]) == 1
