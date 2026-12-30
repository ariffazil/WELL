"""Every mode documented for well_classify_substrate must be accepted (regression: scan)."""
import asyncio, json, sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def test_scan_mode_accepted():
    from fastmcp import Client
    import server

    async def run():
        async with Client(server.mcp) as c:
            for mode in ("classification", "classify", "substrate", "boundary", "scan", "medical"):
                r = await c.call_tool("well_classify_substrate",
                                      {"mode": mode, "subject": "a rock", "session_id": "t"},
                                      raise_on_error=False)
                body = r.content[0].text
                assert "UNKNOWN_MODE" not in body, (mode, body[:200])
    asyncio.run(run())
