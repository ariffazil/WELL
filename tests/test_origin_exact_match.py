"""OriginValidationMiddleware must match exactly (or exact + :port), never by prefix."""
import pytest
from server import OriginValidationMiddleware as M

@pytest.mark.parametrize("o", ["https://well.arif-fazil.com", "https://arif-fazil.com",
                               "https://chatgpt.com", "http://localhost:6274", "http://127.0.0.1"])
def test_allowed(o):
    assert M._origin_allowed(o)

@pytest.mark.parametrize("o", ["https://evil.example", "https://arif-fazil.com.evil.example",
                               "https://chatgpt.com.evil.example", "https://claude.ai.evil.example",
                               "http://localhost.evil.example", "http://localhost:80x", "null", ""])
def test_blocked(o):
    assert not M._origin_allowed(o)


@pytest.mark.parametrize("o", ["https://claude.ai", "https://www.claude.ai", "https://claude.com"])
def test_claude_allowed(o):
    assert M._origin_allowed(o)
