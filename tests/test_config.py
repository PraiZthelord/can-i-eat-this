from pathlib import Path

import pytest
import yaml

from can_i_eat_this.config import Config, ConfigError, load_config

REPO_ROOT = Path(__file__).resolve().parent.parent


def _raw() -> dict:
    return yaml.safe_load((REPO_ROOT / "config.yaml").read_text(encoding="utf-8"))


def _write(tmp_path, raw) -> Path:
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return path


@pytest.fixture(autouse=True)
def _no_ollama_env(monkeypatch):
    monkeypatch.delenv("OLLAMA_HOST", raising=False)


def test_repo_config_loads():
    cfg = load_config(REPO_ROOT / "config.yaml")
    assert isinstance(cfg, Config)
    assert cfg.models.provider == "ollama"
    assert cfg.models.small == "qwen3-vl:4b"
    assert cfg.models.large == "qwen3-vl:8b"
    assert cfg.models.ollama_host == "http://localhost:11434"
    assert cfg.data.country == "united-kingdom"
    assert cfg.data.sample_size == 150
    assert cfg.data.max_pages == 15
    assert 0 < cfg.eval.dev_fraction < 1


def test_budget_is_zero():
    cfg = load_config(REPO_ROOT / "config.yaml")
    assert cfg.budget.max_usd_per_eval_run == 0


def test_nonzero_budget_is_rejected(tmp_path):
    raw = _raw()
    raw["budget"]["max_usd_per_eval_run"] = 5
    with pytest.raises(ConfigError, match="budget.max_usd_per_eval_run"):
        load_config(_write(tmp_path, raw))


def test_paid_provider_is_rejected(tmp_path):
    raw = _raw()
    raw["models"]["provider"] = "openai"
    with pytest.raises(ConfigError, match="models.provider"):
        load_config(_write(tmp_path, raw))


def test_missing_required_key_fails_with_clear_error(tmp_path):
    raw = _raw()
    del raw["budget"]["max_usd_per_eval_run"]
    with pytest.raises(ConfigError) as exc:
        load_config(_write(tmp_path, raw))
    assert "budget.max_usd_per_eval_run" in str(exc.value)


def test_missing_section_fails_with_clear_error(tmp_path):
    raw = _raw()
    del raw["models"]
    with pytest.raises(ConfigError, match="models"):
        load_config(_write(tmp_path, raw))


def test_missing_file_fails_with_clear_error(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "nope.yaml")


def test_invalid_value_is_rejected(tmp_path):
    raw = _raw()
    raw["eval"]["dev_fraction"] = 1.5
    with pytest.raises(ConfigError, match="eval.dev_fraction"):
        load_config(_write(tmp_path, raw))


def test_ollama_host_env_overrides_config(tmp_path, monkeypatch):
    monkeypatch.setenv("OLLAMA_HOST", "http://host.docker.internal:11434")
    cfg = load_config(REPO_ROOT / "config.yaml")
    assert cfg.models.ollama_host == "http://host.docker.internal:11434"


@pytest.mark.parametrize(
    "host",
    [
        "http://localhost:11434",
        "http://127.0.0.1:11434",
        "http://host.docker.internal:11434",
        "http://ollama:11434",
        "http://192.168.1.20:11434",
    ],
)
def test_local_ollama_hosts_are_allowed(tmp_path, host):
    raw = _raw()
    raw["models"]["ollama_host"] = host
    assert load_config(_write(tmp_path, raw)).models.ollama_host == host


@pytest.mark.parametrize(
    "host",
    [
        "https://api.openai.com",
        "https://api.anthropic.com/v1",
        "http://example.com:11434",
        "localhost:11434",
    ],
)
def test_non_local_or_malformed_hosts_are_refused(tmp_path, host):
    raw = _raw()
    raw["models"]["ollama_host"] = host
    with pytest.raises(ConfigError, match="ollama_host"):
        load_config(_write(tmp_path, raw))
