"""CLI seguro para configurar o PIN/senha local do Gerenciador PF sem salvar texto puro."""

from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import os
import secrets
from pathlib import Path

PBKDF2_ALGORITHM = "sha256"
PBKDF2_ITERATIONS = 600_000
DEFAULT_ENV_PATH = Path(__file__).resolve().parent.parent / ".env"


def hash_pin(pin: str, iterations: int = PBKDF2_ITERATIONS) -> str:
    """Gera hash PBKDF2-HMAC-SHA256 com salt aleatorio de 16 bytes."""
    cleaned = str(pin or "")
    if len(cleaned) < 4:
        raise ValueError("Use um PIN/senha com pelo menos 4 caracteres.")
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM,
        cleaned.encode("utf-8"),
        salt,
        iterations,
    )
    return f"pbkdf2_sha256${iterations}${salt.hex()}${digest.hex()}"


def verify_pin(pin: str, stored_hash: str) -> bool:
    """Valida PIN/senha em texto contra hash PBKDF2 em tempo constante."""
    try:
        scheme, iter_str, salt_hex, hash_hex = str(stored_hash or "").split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(hash_hex)
    except (ValueError, TypeError):
        return False

    candidate = hashlib.pbkdf2_hmac(
        PBKDF2_ALGORITHM,
        str(pin or "").encode("utf-8"),
        salt,
        iterations,
    )
    return hmac.compare_digest(candidate, expected)


def update_env_keys(env_path: Path, updates: dict[str, str | None]) -> None:
    """Atualiza ou remove chaves especificas no .env preservando comentarios e demais linhas."""
    lines = env_path.read_text(encoding="utf-8").splitlines() if env_path.is_file() else []
    pending = dict(updates)
    new_lines: list[str] = []

    for line in lines:
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            new_lines.append(line)
            continue
        key = stripped.split("=", 1)[0].strip()
        if key in pending:
            val = pending.pop(key)
            if val is not None:
                new_lines.append(f"{key}={val}")
        else:
            new_lines.append(line)

    for key, val in pending.items():
        if val is not None:
            new_lines.append(f"{key}={val}")

    env_path.parent.mkdir(parents=True, exist_ok=True)
    content = "\n".join(new_lines).rstrip("\n") + "\n"
    env_path.write_text(content, encoding="utf-8")


def _read_user_interactive(cli_user: str | None = None) -> str:
    env_user = (cli_user or os.environ.get("PF_NEW_USER", "")).strip()
    if env_user:
        if len(env_user) < 3:
            raise SystemExit("Erro: o usuário (login) deve ter pelo menos 3 caracteres.")
        return env_user
    user = input("Usuário (login) do Gerenciador PF (min. 3 caracteres): ").strip()
    if len(user) < 3:
        raise SystemExit("Erro: o usuário (login) deve ter pelo menos 3 caracteres.")
    return user


def _read_pin_interactive() -> str:
    env_pin = os.environ.get("PF_NEW_PASSWORD") or os.environ.get("PF_NEW_PIN", "")
    if env_pin:
        return env_pin
    first = getpass.getpass("Nova senha/PIN do Gerenciador PF (min. 4 caracteres): ")
    confirm = getpass.getpass("Confirme a senha/PIN: ")
    if first != confirm:
        raise SystemExit("Erro: os valores digitados nao coincidem.")
    if len(first) < 4:
        raise SystemExit("Erro: use pelo menos 4 caracteres.")
    return first


def main() -> None:
    parser = argparse.ArgumentParser(description="Configura login (usuário) e senha local do Gerenciador PF (.env).")
    parser.add_argument("--env", type=Path, default=DEFAULT_ENV_PATH, help="Caminho do arquivo .env.")
    parser.add_argument("--user", type=str, default=None, help="Usuário (login) para acesso ao Gerenciador PF.")
    parser.add_argument("--clear", action="store_true", help="Remove a exigencia de login e senha do .env.")
    args = parser.parse_args()

    if args.clear:
        update_env_keys(
            args.env,
            {
                "PF_APP_USER": None,
                "PF_APP_PIN_HASH": None,
                "PF_APP_PASSWORD_HASH": None,
            },
        )
        print(f"Login e senha removidos de: {args.env}")
        return

    user = _read_user_interactive(args.user)
    pin = _read_pin_interactive()
    pin_hash = hash_pin(pin)

    # Garante PF_SECRET_KEY forte se ainda nao existir no .env
    updates: dict[str, str | None] = {
        "PF_APP_USER": user,
        "PF_APP_PIN_HASH": pin_hash,
    }
    existing_text = args.env.read_text(encoding="utf-8") if args.env.is_file() else ""
    has_secret = any(
        ln.strip().startswith("PF_SECRET_KEY=") and len(ln.strip().split("=", 1)[1].strip()) >= 32
        for ln in existing_text.splitlines()
    )
    if not has_secret:
        updates["PF_SECRET_KEY"] = secrets.token_hex(32)

    update_env_keys(args.env, updates)
    print(f"Login '{user}' e senha hash configurados com sucesso em: {args.env}")


if __name__ == "__main__":
    main()
