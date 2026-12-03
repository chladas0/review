import pytest

from review import config


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    """Every test gets its own config and cache directories and a fresh config."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    monkeypatch.delenv("REVIEW_LANG", raising=False)
    monkeypatch.delenv("REVIEW_CLAUDE_MODEL", raising=False)
    monkeypatch.delenv("REVIEW_DIR", raising=False)
    config.get.cache_clear()
    yield
    config.get.cache_clear()
