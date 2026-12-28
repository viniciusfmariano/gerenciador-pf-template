"""Configuração e carregamento seguro do arquivo .env para o Gerenciador PF."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

BASE_DIR = Path(__file__).resolve().parent.parent
DEFAULT_ENV_PATH = BASE_DIR / ".env"

FORBIDDEN_HOSTS = {"", "0.0.0.0", "::", "[::]", "*"}


def load_env_file(env_path: Path | None = None, *, override: bool = False) -> dict[str, str]:
    """Lê pares CHAVE=VALOR de um arquivo .env sem dependências externas."""
    path = Path(env_path) if env_path is not None else DEFAULT_ENV_PATH
    loaded: dict[str, str] = {}
    if not path.is_file():
        return loaded

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue

        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1]

        loaded[key] = value
        if override or key not in os.environ:
            os.environ[key] = value

    return loaded


def _parse_bool(raw: str | None, default: bool = False) -> bool:
    if raw is None:
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on", "sim"}:
        return True
    if normalized in {"0", "false", "no", "off", "nao", "não"}:
        return False
    return default


def validate_host(host: str) -> str:
    """Garante que o servidor nunca escute em todas as interfaces de rede."""
    cleaned = (host or "").strip()
    if cleaned in FORBIDDEN_HOSTS:
        raise ValueError(
            "Host inseguro: nunca expor em todas as interfaces (0.0.0.0/::). Use 127.0.0.1 ou o IP privado da sua rede/VPN."
        )
    return cleaned


def load_config(env_path: Path | None = None, *, override_env: bool = False) -> dict[str, Any]:
    """Carrega e valida todas as configurações locais PF e garante pastas de dados."""
    resolved_env = Path(env_path) if env_path is not None else DEFAULT_ENV_PATH
    load_env_file(resolved_env, override=override_env)

    host = validate_host(os.environ.get("PF_HOST", "127.0.0.1"))

    raw_port = os.environ.get("PF_PORT", "8150").strip()
    try:
        port = int(raw_port)
    except ValueError as exc:
        raise ValueError(f"PF_PORT inválido: {raw_port!r}") from exc
    if not (1 <= port <= 65535):
        raise ValueError(f"PF_PORT fora da faixa permitida (1-65535): {port}")

    debug = _parse_bool(os.environ.get("PF_DEBUG"), default=False)

    raw_data_dir = os.environ.get("PF_DATA_DIR", "").strip()
    data_dir = Path(raw_data_dir) if raw_data_dir else (Path.home() / ".cofre-pf")
    if not data_dir.is_absolute():
        data_dir = (BASE_DIR / data_dir).resolve()

    db_file = os.environ.get("PF_DB_FILE", "financas_pf.sqlite3").strip() or "financas_pf.sqlite3"
    if Path(db_file).name != db_file:
        raise ValueError("PF_DB_FILE deve conter apenas o nome do arquivo, sem diretórios.")

    if data_dir.anchor and not Path(data_dir.anchor).exists():
        raise RuntimeError(
            f"Unidade de dados PF indisponivel ({data_dir.anchor}). "
            "Verifique se o volume configurado em PF_DATA_DIR está acessível."
        )

    raw_ai_export_dir = os.environ.get("PF_AI_EXPORT_DIR", "").strip()
    ai_export_dir = Path(raw_ai_export_dir) if raw_ai_export_dir else (BASE_DIR / "_temp-dados" / "exports")
    if not ai_export_dir.is_absolute():
        ai_export_dir = (BASE_DIR / ai_export_dir).resolve()

    exports_dir = ai_export_dir
    extratos_dir = data_dir / "extratos"
    data_dir.mkdir(parents=True, exist_ok=True)
    exports_dir.mkdir(parents=True, exist_ok=True)
    extratos_dir.mkdir(parents=True, exist_ok=True)

    app_title = os.environ.get("PF_APP_TITLE", "Central Pessoal PF").strip() or "Central Pessoal PF"
    notion_home_url = os.environ.get("PF_NOTION_HOME_URL", "").strip()
    app_user = os.environ.get("PF_APP_USER", "").strip()
    pin_hash = (
        os.environ.get("PF_APP_PASSWORD_HASH")
        or os.environ.get("PF_APP_PIN_HASH")
        or ""
    ).strip()
    secret_key = os.environ.get("PF_SECRET_KEY", "").strip()
    cookie_secure = _parse_bool(os.environ.get("PF_COOKIE_SECURE"), default=False)

    return {
        "base_dir": BASE_DIR,
        "env_path": resolved_env,
        "host": host,
        "port": port,
        "debug": debug,
        "data_dir": data_dir,
        "exports_dir": exports_dir,
        "ai_export_dir": ai_export_dir,
        "extratos_dir": extratos_dir,
        "db_file": db_file,
        "db_path": data_dir / db_file,
        "app_title": app_title,
        "notion_home_url": notion_home_url,
        "app_user": app_user,
        "pin_hash": pin_hash,
        "secret_key": secret_key,
        "cookie_secure": cookie_secure,
    }
