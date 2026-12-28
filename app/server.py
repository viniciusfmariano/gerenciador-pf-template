"""Servidor Flask 100% offline para o Gerenciador Pessoal (PF) via Rede Local / VPN Privada."""

from __future__ import annotations

import hmac
import re
import secrets
import sqlite3
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from flask import (
    Flask,
    Response,
    abort,
    jsonify,
    redirect,
    render_template,
    request,
    session,
)

if __package__ in {None, ""}:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import load_config
from app.db import (
    DEFAULT_ORCAMENTO_INICIAL_PJ,
    EXPORT_FILENAMES,
    build_ai_summary,
    current_month_str,
    get_config_float,
    get_connection,
    get_contas_com_saldo,
    get_dashboard_summary,
    init_db,
    list_categorias_com_uso,
    list_checklist,
    list_export_files,
    list_ia_audit,
    list_lancamentos,
    list_metas,
    log_ia_access,
    now_iso,
    render_export_on_demand,
    set_config_value,
    sync_exports,
)
from app.importer import (
    StatementParseError,
    list_statement_files,
    parse_statement,
)
from app.set_pin import verify_pin

MONTH_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")

ROTINA_SEMANAL_PF = (
    {
        "indice": 0,
        "dia": "Segunda-feira",
        "curto": "Seg",
        "foco": "Revisar agenda financeira e vencimentos da semana",
    },
    {
        "indice": 1,
        "dia": "Terça-feira",
        "curto": "Ter",
        "foco": "Organizar documentos e comprovantes pendentes",
    },
    {
        "indice": 2,
        "dia": "Quarta-feira",
        "curto": "Qua",
        "foco": "Acompanhar cotações, assinaturas e metas do mês",
    },
    {
        "indice": 3,
        "dia": "Quinta-feira",
        "curto": "Qui",
        "foco": "Conferir extrato pessoal separado de contas empresariais",
    },
    {
        "indice": 4,
        "dia": "Sexta-feira",
        "curto": "Sex",
        "foco": "Revisão fiscal e financeira (30 min): faturas, impostos e saldo consolidado",
    },
    {
        "indice": 5,
        "dia": "Sábado",
        "curto": "Sáb",
        "foco": "Manutenção de equipamentos e conferência de backups criptografados",
    },
    {
        "indice": 6,
        "dia": "Domingo",
        "curto": "Dom",
        "foco": "Planejar metas curtas e orçamento da semana seguinte",
    },
)

ALLOWED_CONTA_TIPOS = {"corrente", "carteira", "reserva", "investimento", "dinheiro"}
ALLOWED_CONTA_STATUS = {"ativa", "planejada", "arquivada"}
ALLOWED_LANC_TIPOS = {"entrada", "saida", "transferencia"}
ALLOWED_LANC_STATUS = {"confirmado", "pendente"}
ALLOWED_ESFERAS = {"pf", "pj_aporte_inicial", "pj_operacional"}
ALLOWED_META_PRIORIDADES = {"alta", "media", "baixa"}
ALLOWED_META_STATUS = {"em_andamento", "concluida", "pausada"}


class ApiValidationError(ValueError):
    """Erro de validação de payload convertido em HTTP 400."""


def _json_payload() -> dict[str, Any]:
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        raise ApiValidationError("Corpo JSON inválido ou ausente.")
    return data


def _require_text(data: dict[str, Any], key: str, label: str, max_len: int = 200) -> str:
    raw = str(data.get(key) or "").strip()
    if not raw:
        raise ApiValidationError(f"O campo '{label}' é obrigatório.")
    if len(raw) > max_len:
        raise ApiValidationError(f"O campo '{label}' excede {max_len} caracteres.")
    return raw


def _optional_text(data: dict[str, Any], key: str, max_len: int = 500) -> str:
    raw = str(data.get(key) or "").strip()
    if len(raw) > max_len:
        raise ApiValidationError(f"O campo '{key}' excede {max_len} caracteres.")
    return raw


def _parse_float(value: Any, label: str, *, default: float | None = None, min_value: float | None = None) -> float:
    if value is None or value == "":
        if default is not None:
            return default
        raise ApiValidationError(f"O campo '{label}' é obrigatório.")
    try:
        parsed = float(value)
    except (TypeError, ValueError) as exc:
        raise ApiValidationError(f"Valor numérico inválido para '{label}'.") from exc
    if min_value is not None and parsed < min_value:
        raise ApiValidationError(f"'{label}' deve ser maior ou igual a {min_value}.")
    return round(parsed, 2)


def _parse_positive_float(value: Any, label: str) -> float:
    parsed = _parse_float(value, label)
    if parsed <= 0:
        raise ApiValidationError(f"'{label}' deve ser maior que zero.")
    return parsed


def _parse_int_id(value: Any, label: str) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError) as exc:
        raise ApiValidationError(f"Identificador inválido para '{label}'.") from exc
    if parsed <= 0:
        raise ApiValidationError(f"Identificador inválido para '{label}'.")
    return parsed


def _validate_date_iso(raw: Any, label: str = "data", *, allow_empty: bool = False) -> str:
    text = str(raw or "").strip()
    if not text:
        if allow_empty:
            return ""
        raise ApiValidationError(f"O campo '{label}' é obrigatório (AAAA-MM-DD).")
    try:
        date.fromisoformat(text)
    except ValueError as exc:
        raise ApiValidationError(f"Data inválida em '{label}': use AAAA-MM-DD.") from exc
    return text


def _validate_month(raw: str | None) -> str:
    if not raw:
        return current_month_str()
    cleaned = raw.strip()
    if not MONTH_RE.match(cleaned):
        raise ApiValidationError("Mês inválido: use o formato AAAA-MM.")
    return cleaned


def _validate_choice(value: Any, allowed: set[str], label: str, default: str | None = None) -> str:
    cleaned = str(value or (default or "")).strip()
    if cleaned not in allowed:
        opts = ", ".join(sorted(allowed))
        raise ApiValidationError(f"Valor inválido para '{label}'. Opções: {opts}.")
    return cleaned


def _bool_int(value: Any, default: bool = False) -> int:
    if value is None:
        return 1 if default else 0
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, float)):
        return 1 if value else 0
    return 1 if str(value).strip().lower() in {"1", "true", "sim", "yes", "on"} else 0


def _validate_lancamento_payload(conn: sqlite3.Connection, data: dict[str, Any]) -> dict[str, Any]:
    tipo = _validate_choice(data.get("tipo"), ALLOWED_LANC_TIPOS, "tipo")
    data_str = _validate_date_iso(data.get("data"), "data")
    descricao = _require_text(data, "descricao", "descrição", max_len=160)
    valor = _parse_positive_float(data.get("valor"), "valor")
    conta_id = _parse_int_id(data.get("conta_id"), "conta")
    status = _validate_choice(data.get("status"), ALLOWED_LANC_STATUS, "status", default="confirmado")
    esfera = _validate_choice(data.get("esfera"), ALLOWED_ESFERAS, "esfera", default="pf")
    recorrente = _bool_int(data.get("recorrente"), default=False)
    observacao = _optional_text(data, "observacao", max_len=400)

    conta_orig = conn.execute("SELECT id FROM contas WHERE id = ?", (conta_id,)).fetchone()
    if conta_orig is None:
        raise ApiValidationError("Conta de origem não encontrada.")

    conta_destino_id: int | None = None
    categoria_id: int | None = None

    if tipo == "transferencia":
        esfera = "pf"
        if data.get("conta_destino_id") in (None, ""):
            raise ApiValidationError("Transferência exige uma conta de destino.")
        conta_destino_id = _parse_int_id(data.get("conta_destino_id"), "conta de destino")
        if conta_destino_id == conta_id:
            raise ApiValidationError("A conta de destino deve ser diferente da conta de origem.")
        conta_dest = conn.execute("SELECT id FROM contas WHERE id = ?", (conta_destino_id,)).fetchone()
        if conta_dest is None:
            raise ApiValidationError("Conta de destino não encontrada.")
    else:
        raw_cat = data.get("categoria_id")
        if raw_cat not in (None, ""):
            categoria_id = _parse_int_id(raw_cat, "categoria")
            cat_row = conn.execute(
                "SELECT id, tipo FROM categorias WHERE id = ?",
                (categoria_id,),
            ).fetchone()
            if cat_row is None:
                raise ApiValidationError("Categoria não encontrada.")
            if cat_row["tipo"] != tipo:
                raise ApiValidationError("Categoria selecionada não pertence ao mesmo tipo do lançamento.")

    return {
        "data": data_str,
        "tipo": tipo,
        "descricao": descricao,
        "valor": valor,
        "conta_id": conta_id,
        "conta_destino_id": conta_destino_id,
        "categoria_id": categoria_id,
        "status": status,
        "esfera": esfera,
        "recorrente": recorrente,
        "observacao": observacao,
    }


def _parse_id_list(raw_ids: Any, label: str = "itens") -> list[int]:
    if not isinstance(raw_ids, list) or not raw_ids:
        raise ApiValidationError(f"Selecione ao menos um item em '{label}'.")
    seen: set[int] = set()
    parsed_ids: list[int] = []
    for raw in raw_ids:
        item_id = _parse_int_id(raw, label)
        if item_id not in seen:
            seen.add(item_id)
            parsed_ids.append(item_id)
    return parsed_ids


def _static_asset_version(static_dir: Path) -> str:
    mtimes: list[int] = []
    for name in ("style.css", "app.js", "login.js", "theme.js"):
        asset = static_dir / name
        if asset.is_file():
            mtimes.append(int(asset.stat().st_mtime))
    return str(max(mtimes)) if mtimes else "1"


def _today_focus() -> dict[str, Any]:
    weekday = date.today().weekday()
    hoje_info = ROTINA_SEMANAL_PF[weekday]
    return {
        "data_hoje": date.today().isoformat(),
        "dia_semana": hoje_info["dia"],
        "foco_hoje": hoje_info["foco"],
        "semana": list(ROTINA_SEMANAL_PF),
    }


def create_app(config_override: dict[str, Any] | None = None) -> Flask:
    """Fábrica da aplicação Flask 100% offline."""
    cfg = config_override or load_config()
    init_db(cfg)
    export_state: dict[str, Any] = sync_exports(cfg)

    app_dir = Path(__file__).resolve().parent
    app = Flask(
        __name__,
        template_folder=str(app_dir / "templates"),
        static_folder=str(app_dir / "static"),
    )
    app.config["JSON_AS_ASCII"] = False
    app.config["PF_CONFIG"] = cfg
    app.config["PF_EXPORT_STATE"] = export_state
    raw_secret = str(cfg.get("secret_key") or "").strip()
    app.config["SECRET_KEY"] = raw_secret if len(raw_secret) >= 16 else secrets.token_hex(32)
    app.config["SESSION_COOKIE_HTTPONLY"] = True
    app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
    app.config["SESSION_COOKIE_SECURE"] = bool(cfg.get("cookie_secure", False))

    app_user = str(cfg.get("app_user") or "").strip()
    pin_hash = str(cfg.get("pin_hash") or "").strip()
    auth_mode = "login_senha" if (pin_hash and app_user) else ("pin" if pin_hash else "desativada")
    login_failures: dict[str, list[float]] = {}
    login_window = 300
    login_max_attempts = 5

    def refresh_exports(mes_ref: str | None = None) -> dict[str, Any]:
        info = sync_exports(cfg, mes_referencia=mes_ref)
        app.config["PF_EXPORT_STATE"] = info
        return info

    @app.errorhandler(ApiValidationError)
    def handle_validation_error(err: ApiValidationError):
        return jsonify({"erro": str(err)}), 400

    @app.before_request
    def enforce_security_and_pin():
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("Origin", "").strip()
            if origin:
                if origin.lower() == "null" or urlparse(origin).netloc.lower() != request.host.lower():
                    return jsonify({"erro": "Origem da requisição não permitida."}), 403

        if not pin_hash:
            return None

        path = request.path
        if (
            path.startswith("/static/")
            or path in {"/login", "/api/auth/login", "/api/auth/logout", "/api/health", "/api/ia/resumo"}
        ):
            return None

        if session.get("pf_auth") is True:
            return None

        if path.startswith("/api/"):
            return jsonify({"erro": "Autenticação por PIN obrigatória."}), 401
        return redirect("/login")

    @app.after_request
    def apply_security_headers(response):
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "style-src 'self' 'unsafe-inline'; "
            "script-src 'self'; "
            "img-src 'self' data:; "
            "connect-src 'self'; "
            "font-src 'self'; "
            "object-src 'none'; "
            "frame-ancestors 'none'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        if request.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.get("/login")
    def login_page():
        if not pin_hash or session.get("pf_auth") is True:
            return redirect("/")
        return render_template(
            "login.html",
            app_title=cfg["app_title"],
            host=cfg["host"],
            port=cfg["port"],
            user_required=bool(app_user),
            asset_v=_static_asset_version(app_dir / "static"),
        )

    @app.post("/api/auth/login")
    def api_auth_login():
        if not pin_hash:
            session["pf_auth"] = True
            session["pf_user"] = app_user or "local"
            return jsonify({"ok": True, "pin_enabled": False, "auth_mode": auth_mode})

        data = _json_payload()
        usuario = str(data.get("usuario") or data.get("login") or "").strip()
        pin = str(data.get("senha") or data.get("pin") or "")
        if app_user and (not usuario or not pin):
            return jsonify({"erro": "Informe usuário e senha locais."}), 400
        if not pin:
            return jsonify({"erro": "Informe o PIN ou senha local."}), 400

        client_ip = (request.remote_addr or "local").strip()
        now_ts = time.monotonic()
        recent = [t for t in login_failures.get(client_ip, []) if now_ts - t < login_window]
        if len(recent) >= login_max_attempts:
            login_failures[client_ip] = recent
            return jsonify({"erro": "Muitas tentativas. Aguarde 5 minutos para tentar novamente."}), 429

        user_ok = True if not app_user else hmac.compare_digest(usuario.lower(), app_user.lower())
        pass_ok = verify_pin(pin, pin_hash)
        if not (user_ok and pass_ok):
            recent.append(now_ts)
            login_failures[client_ip] = recent
            msg = "Usuário ou senha inválidos." if app_user else "PIN ou senha incorreta."
            return jsonify({"erro": msg}), 401

        login_failures.pop(client_ip, None)
        session.clear()
        session["pf_auth"] = True
        session["pf_user"] = app_user or "local"
        return jsonify({"ok": True, "pin_enabled": True, "auth_mode": auth_mode})

    @app.post("/api/auth/logout")
    def api_auth_logout():
        session.clear()
        return jsonify({"ok": True})

    @app.get("/")
    def index():
        return render_template(
            "index.html",
            app_title=cfg["app_title"],
            host=cfg["host"],
            port=cfg["port"],
            notion_home_url=cfg["notion_home_url"],
            data_dir=str(cfg["data_dir"]),
            exports_dir=str(cfg["exports_dir"]),
            extratos_dir=str(cfg["extratos_dir"]),
            pin_enabled=bool(pin_hash),
            user_required=bool(app_user),
            auth_user=session.get("pf_user", ""),
            current_month=current_month_str(),
            today_iso=date.today().isoformat(),
            asset_v=_static_asset_version(app_dir / "static"),
        )

    @app.get("/api/health")
    def api_health():
        state = app.config["PF_EXPORT_STATE"]
        is_authed = (not pin_hash) or (session.get("pf_auth") is True)
        payload: dict[str, Any] = {
            "status": "ok",
            "offline": True,
            "pin_enabled": bool(pin_hash),
            "auth_mode": auth_mode,
            "host": cfg["host"],
            "port": cfg["port"],
            "exports_dir": str(cfg["exports_dir"]),
            "last_export_at": state.get("gerado_em"),
            "arquivos_export": state.get("arquivos", []),
        }
        if is_authed:
            payload["db_path"] = str(cfg["db_path"])
            payload["extratos_dir"] = str(cfg["extratos_dir"])
        return jsonify(payload)

    @app.get("/api/ia/resumo")
    def api_ia_resumo():
        mes = _validate_month(request.args.get("mes"))
        with get_connection(cfg["db_path"]) as conn:
            payload = build_ai_summary(conn, mes)
            log_ia_access(
                conn,
                origem_ip=(request.remote_addr or "local").strip(),
                mes_referencia=payload["mes_referencia"],
                campos_retornados=payload["privacidade_ia"]["campos_expostos"],
                user_agent=request.headers.get("User-Agent", "")[:160],
            )
            conn.commit()
        return jsonify(payload)

    @app.get("/api/ia/auditoria")
    def api_ia_auditoria():
        with get_connection(cfg["db_path"]) as conn:
            items = list_ia_audit(conn, limit=30)
        return jsonify({"items": items})

    @app.get("/api/dashboard")
    def api_dashboard():
        mes = _validate_month(request.args.get("mes"))
        with get_connection(cfg["db_path"]) as conn:
            summary = get_dashboard_summary(conn, mes)
            categorias = list_categorias_com_uso(conn, mes)
            ia_auditoria = list_ia_audit(conn, limit=20)
        state = app.config["PF_EXPORT_STATE"]
        summary["categorias"] = categorias
        summary["rotina_hoje"] = _today_focus()
        summary["auth_mode"] = auth_mode
        summary["ia_auditoria"] = ia_auditoria
        summary["exports"] = {
            "data_dir": str(cfg["data_dir"]),
            "db_path": str(cfg["db_path"]),
            "exports_dir": str(cfg["exports_dir"]),
            "extratos_dir": str(cfg["extratos_dir"]),
            "last_export_at": state.get("gerado_em"),
            "arquivos": list_export_files(cfg["exports_dir"]),
        }
        return jsonify(summary)

    # ---- Lançamentos ----
    @app.get("/api/lancamentos")
    def api_list_lancamentos():
        raw_mes = request.args.get("mes")
        mes = _validate_month(raw_mes) if raw_mes else None
        raw_tipo = request.args.get("tipo")
        tipo = _validate_choice(raw_tipo, ALLOWED_LANC_TIPOS, "tipo") if raw_tipo else None
        raw_conta = request.args.get("conta_id")
        conta_id = _parse_int_id(raw_conta, "conta_id") if raw_conta else None
        raw_cat = request.args.get("categoria_id")
        categoria_id = _parse_int_id(raw_cat, "categoria_id") if raw_cat else None
        raw_status = request.args.get("status")
        status = _validate_choice(raw_status, ALLOWED_LANC_STATUS, "status") if raw_status else None
        raw_esfera = request.args.get("esfera")
        esfera = _validate_choice(raw_esfera, ALLOWED_ESFERAS, "esfera") if raw_esfera else None
        busca = request.args.get("busca", "").strip() or None

        with get_connection(cfg["db_path"]) as conn:
            items = list_lancamentos(
                conn,
                mes=mes,
                tipo=tipo,
                conta_id=conta_id,
                categoria_id=categoria_id,
                status=status,
                esfera=esfera,
                busca=busca,
            )
        return jsonify({"items": items})

    @app.post("/api/lancamentos")
    def api_create_lancamento():
        data = _json_payload()
        with get_connection(cfg["db_path"]) as conn:
            clean = _validate_lancamento_payload(conn, data)
            cur = conn.execute(
                """
                INSERT INTO lancamentos
                    (data, tipo, descricao, valor, conta_id, conta_destino_id, categoria_id, status, esfera, recorrente, observacao, criado_em)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    clean["data"],
                    clean["tipo"],
                    clean["descricao"],
                    clean["valor"],
                    clean["conta_id"],
                    clean["conta_destino_id"],
                    clean["categoria_id"],
                    clean["status"],
                    clean["esfera"],
                    clean["recorrente"],
                    clean["observacao"],
                    now_iso(),
                ),
            )
            conn.commit()
            new_id = int(cur.lastrowid)
            created = [row for row in list_lancamentos(conn) if row["id"] == new_id][0]
        export_info = refresh_exports(clean["data"][:7])
        return jsonify({"item": created, "last_export_at": export_info["gerado_em"]}), 201

    @app.put("/api/lancamentos/<int:item_id>")
    def api_update_lancamento(item_id: int):
        data = _json_payload()
        with get_connection(cfg["db_path"]) as conn:
            existing = conn.execute(
                "SELECT id, conta_id, import_hash FROM lancamentos WHERE id = ?",
                (item_id,),
            ).fetchone()
            if existing is None:
                return jsonify({"erro": "Lançamento não encontrado."}), 404
            clean = _validate_lancamento_payload(conn, data)
            clear_hash = int(existing["conta_id"]) != clean["conta_id"] and bool(existing["import_hash"])
            new_import_hash = "" if clear_hash else (existing["import_hash"] or "")
            conn.execute(
                """
                UPDATE lancamentos
                SET data = ?, tipo = ?, descricao = ?, valor = ?, conta_id = ?,
                    conta_destino_id = ?, categoria_id = ?, status = ?, esfera = ?, recorrente = ?, observacao = ?, import_hash = ?
                WHERE id = ?
                """,
                (
                    clean["data"],
                    clean["tipo"],
                    clean["descricao"],
                    clean["valor"],
                    clean["conta_id"],
                    clean["conta_destino_id"],
                    clean["categoria_id"],
                    clean["status"],
                    clean["esfera"],
                    clean["recorrente"],
                    clean["observacao"],
                    new_import_hash,
                    item_id,
                ),
            )
            conn.commit()
            updated = [row for row in list_lancamentos(conn) if row["id"] == item_id][0]
        export_info = refresh_exports(clean["data"][:7])
        return jsonify({"item": updated, "last_export_at": export_info["gerado_em"]})

    @app.patch("/api/lancamentos/lote")
    def api_batch_update_lancamentos():
        data = _json_payload()
        ids = _parse_id_list(data.get("ids"), "ids")
        has_conta = "conta_id" in data and data.get("conta_id") not in (None, "")
        has_esfera = "esfera" in data and data.get("esfera") not in (None, "")
        has_status = "status" in data and data.get("status") not in (None, "")
        has_cat = "categoria_id" in data
        if not any((has_conta, has_esfera, has_status, has_cat)):
            raise ApiValidationError("Informe ao menos um campo para atualizar em lote.")

        with get_connection(cfg["db_path"]) as conn:
            placeholders = ",".join("?" for _ in ids)
            rows = conn.execute(
                f"""
                SELECT id, data, tipo, conta_id, conta_destino_id, categoria_id, esfera, status, import_hash
                FROM lancamentos
                WHERE id IN ({placeholders})
                """,
                ids,
            ).fetchall()
            if not rows:
                return jsonify({"erro": "Nenhum lançamento encontrado."}), 404

            new_conta_id: int | None = None
            if has_conta:
                new_conta_id = _parse_int_id(data.get("conta_id"), "conta")
                if conn.execute("SELECT id FROM contas WHERE id = ?", (new_conta_id,)).fetchone() is None:
                    raise ApiValidationError("Conta selecionada não encontrada.")
                for row in rows:
                    if row["tipo"] == "transferencia" and row["conta_destino_id"] == new_conta_id:
                        raise ApiValidationError(
                            "Uma ou mais transferências selecionadas já possuem esta conta como destino."
                        )

            new_esfera: str | None = None
            if has_esfera:
                new_esfera = _validate_choice(data.get("esfera"), ALLOWED_ESFERAS, "esfera")

            new_status: str | None = None
            if has_status:
                new_status = _validate_choice(data.get("status"), ALLOWED_LANC_STATUS, "status")

            new_categoria_id: int | None = None
            if has_cat:
                raw_cat = data.get("categoria_id")
                if raw_cat not in (None, ""):
                    new_categoria_id = _parse_int_id(raw_cat, "categoria")
                    cat_row = conn.execute(
                        "SELECT id, tipo FROM categorias WHERE id = ?",
                        (new_categoria_id,),
                    ).fetchone()
                    if cat_row is None:
                        raise ApiValidationError("Categoria não encontrada.")
                    for row in rows:
                        if row["tipo"] != "transferencia" and row["tipo"] != cat_row["tipo"]:
                            raise ApiValidationError(
                                "A categoria selecionada não é compatível com todos os lançamentos marcados."
                            )

            for row in rows:
                target_conta_id = new_conta_id if new_conta_id is not None else int(row["conta_id"])
                target_esfera = (
                    "pf"
                    if row["tipo"] == "transferencia"
                    else (new_esfera if new_esfera is not None else row["esfera"])
                )
                target_status = new_status if new_status is not None else row["status"]
                target_categoria_id = (
                    None
                    if row["tipo"] == "transferencia"
                    else (new_categoria_id if has_cat else row["categoria_id"])
                )
                clear_hash = has_conta and int(row["conta_id"]) != target_conta_id and bool(row["import_hash"])
                target_hash = "" if clear_hash else (row["import_hash"] or "")
                conn.execute(
                    """
                    UPDATE lancamentos
                    SET conta_id = ?, esfera = ?, status = ?, categoria_id = ?, import_hash = ?
                    WHERE id = ?
                    """,
                    (target_conta_id, target_esfera, target_status, target_categoria_id, target_hash, row["id"]),
                )
            conn.commit()
            mes_ref = max(str(row["data"])[:7] for row in rows)

        export_info = refresh_exports(mes_ref)
        return jsonify({"atualizados": len(rows), "last_export_at": export_info["gerado_em"]})

    @app.post("/api/lancamentos/lote-excluir")
    def api_batch_delete_lancamentos():
        data = _json_payload()
        ids = _parse_id_list(data.get("ids"), "ids")
        with get_connection(cfg["db_path"]) as conn:
            placeholders = ",".join("?" for _ in ids)
            rows = conn.execute(
                f"SELECT id, data FROM lancamentos WHERE id IN ({placeholders})",
                ids,
            ).fetchall()
            if not rows:
                return jsonify({"erro": "Nenhum lançamento encontrado."}), 404
            deleted_ids = [int(row["id"]) for row in rows]
            mes_ref = max(str(row["data"])[:7] for row in rows)
            del_placeholders = ",".join("?" for _ in deleted_ids)
            conn.execute(f"DELETE FROM lancamentos WHERE id IN ({del_placeholders})", deleted_ids)
            conn.commit()
        export_info = refresh_exports(mes_ref)
        return jsonify(
            {
                "removidos": len(deleted_ids),
                "ids": deleted_ids,
                "last_export_at": export_info["gerado_em"],
            }
        )

    @app.delete("/api/lancamentos/<int:item_id>")
    def api_delete_lancamento(item_id: int):
        with get_connection(cfg["db_path"]) as conn:
            existing = conn.execute("SELECT id, data FROM lancamentos WHERE id = ?", (item_id,)).fetchone()
            if existing is None:
                return jsonify({"erro": "Lançamento não encontrado."}), 404
            mes_ref = str(existing["data"])[:7]
            conn.execute("DELETE FROM lancamentos WHERE id = ?", (item_id,))
            conn.commit()
        export_info = refresh_exports(mes_ref)
        return jsonify({"removido": True, "id": item_id, "last_export_at": export_info["gerado_em"]})

    # ---- Contas ----
    @app.get("/api/contas")
    def api_list_contas():
        with get_connection(cfg["db_path"]) as conn:
            return jsonify({"items": get_contas_com_saldo(conn)})

    @app.post("/api/contas")
    def api_create_conta():
        data = _json_payload()
        nome = _require_text(data, "nome", "nome", max_len=80)
        instituicao = _require_text(data, "instituicao", "instituição", max_len=80)
        tipo = _validate_choice(data.get("tipo"), ALLOWED_CONTA_TIPOS, "tipo", default="corrente")
        saldo_inicial = _parse_float(data.get("saldo_inicial"), "saldo inicial", default=0.0)
        status = _validate_choice(data.get("status"), ALLOWED_CONTA_STATUS, "status", default="ativa")
        observacao = _optional_text(data, "observacao", max_len=300)

        with get_connection(cfg["db_path"]) as conn:
            try:
                cur = conn.execute(
                    """
                    INSERT INTO contas (nome, instituicao, tipo, saldo_inicial, status, observacao, criado_em)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (nome, instituicao, tipo, saldo_inicial, status, observacao, now_iso()),
                )
                conn.commit()
            except sqlite3.IntegrityError:
                return jsonify({"erro": f"Já existe uma conta com o nome '{nome}'."}), 409
            new_id = int(cur.lastrowid)
            created = [c for c in get_contas_com_saldo(conn) if c["id"] == new_id][0]
        export_info = refresh_exports()
        return jsonify({"item": created, "last_export_at": export_info["gerado_em"]}), 201

    @app.put("/api/contas/<int:item_id>")
    def api_update_conta(item_id: int):
        data = _json_payload()
        nome = _require_text(data, "nome", "nome", max_len=80)
        instituicao = _require_text(data, "instituicao", "instituição", max_len=80)
        tipo = _validate_choice(data.get("tipo"), ALLOWED_CONTA_TIPOS, "tipo", default="corrente")
        saldo_inicial = _parse_float(data.get("saldo_inicial"), "saldo inicial", default=0.0)
        status = _validate_choice(data.get("status"), ALLOWED_CONTA_STATUS, "status", default="ativa")
        observacao = _optional_text(data, "observacao", max_len=300)

        with get_connection(cfg["db_path"]) as conn:
            existing = conn.execute("SELECT id FROM contas WHERE id = ?", (item_id,)).fetchone()
            if existing is None:
                return jsonify({"erro": "Conta não encontrada."}), 404
            try:
                conn.execute(
                    """
                    UPDATE contas
                    SET nome = ?, instituicao = ?, tipo = ?, saldo_inicial = ?, status = ?, observacao = ?
                    WHERE id = ?
                    """,
                    (nome, instituicao, tipo, saldo_inicial, status, observacao, item_id),
                )
                conn.commit()
            except sqlite3.IntegrityError:
                return jsonify({"erro": f"Já existe uma conta com o nome '{nome}'."}), 409
            updated = [c for c in get_contas_com_saldo(conn) if c["id"] == item_id][0]
        export_info = refresh_exports()
        return jsonify({"item": updated, "last_export_at": export_info["gerado_em"]})

    @app.delete("/api/contas/<int:item_id>")
    def api_delete_conta(item_id: int):
        with get_connection(cfg["db_path"]) as conn:
            existing = conn.execute("SELECT id FROM contas WHERE id = ?", (item_id,)).fetchone()
            if existing is None:
                return jsonify({"erro": "Conta não encontrada."}), 404
            linked = conn.execute(
                "SELECT COUNT(*) AS qtd FROM lancamentos WHERE conta_id = ? OR conta_destino_id = ?",
                (item_id, item_id),
            ).fetchone()
            if int(linked["qtd"]) > 0:
                return jsonify(
                    {
                        "erro": "Esta conta possui lançamentos vinculados e não pode ser excluída. Arquive a conta ou remova os lançamentos antes."
                    }
                ), 409
            conn.execute("DELETE FROM contas WHERE id = ?", (item_id,))
            conn.commit()
        export_info = refresh_exports()
        return jsonify({"removido": True, "id": item_id, "last_export_at": export_info["gerado_em"]})

    # ---- Categorias ----
    @app.get("/api/categorias")
    def api_list_categorias():
        mes = _validate_month(request.args.get("mes"))
        with get_connection(cfg["db_path"]) as conn:
            return jsonify({"items": list_categorias_com_uso(conn, mes)})

    @app.post("/api/categorias")
    def api_create_categoria():
        data = _json_payload()
        nome = _require_text(data, "nome", "nome", max_len=80)
        tipo = _validate_choice(data.get("tipo"), {"entrada", "saida"}, "tipo")
        cor = str(data.get("cor") or "#10b981").strip()
        if not COLOR_RE.match(cor):
            raise ApiValidationError("Cor inválida: use formato hexadecimal (#RRGGBB).")
        orcamento = _parse_float(data.get("orcamento_mensal"), "orçamento mensal", default=0.0, min_value=0.0)
        ativa = _bool_int(data.get("ativa"), default=True)

        with get_connection(cfg["db_path"]) as conn:
            try:
                cur = conn.execute(
                    """
                    INSERT INTO categorias (nome, tipo, cor, orcamento_mensal, ativa)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (nome, tipo, cor, orcamento, ativa),
                )
                conn.commit()
            except sqlite3.IntegrityError:
                return jsonify({"erro": f"Já existe a categoria '{nome}' para '{tipo}'."}), 409
            new_id = int(cur.lastrowid)
            created = [c for c in list_categorias_com_uso(conn) if c["id"] == new_id][0]
        export_info = refresh_exports()
        return jsonify({"item": created, "last_export_at": export_info["gerado_em"]}), 201

    @app.put("/api/categorias/<int:item_id>")
    def api_update_categoria(item_id: int):
        data = _json_payload()
        nome = _require_text(data, "nome", "nome", max_len=80)
        tipo = _validate_choice(data.get("tipo"), {"entrada", "saida"}, "tipo")
        cor = str(data.get("cor") or "#10b981").strip()
        if not COLOR_RE.match(cor):
            raise ApiValidationError("Cor inválida: use formato hexadecimal (#RRGGBB).")
        orcamento = _parse_float(data.get("orcamento_mensal"), "orçamento mensal", default=0.0, min_value=0.0)
        ativa = _bool_int(data.get("ativa"), default=True)

        with get_connection(cfg["db_path"]) as conn:
            existing = conn.execute("SELECT id, tipo FROM categorias WHERE id = ?", (item_id,)).fetchone()
            if existing is None:
                return jsonify({"erro": "Categoria não encontrada."}), 404
            if existing["tipo"] != tipo:
                linked = conn.execute(
                    "SELECT COUNT(*) AS qtd FROM lancamentos WHERE categoria_id = ?",
                    (item_id,),
                ).fetchone()
                if int(linked["qtd"]) > 0:
                    return jsonify(
                        {"erro": "Não é possível alterar o tipo de uma categoria com lançamentos vinculados."}
                    ), 409
            try:
                conn.execute(
                    """
                    UPDATE categorias
                    SET nome = ?, tipo = ?, cor = ?, orcamento_mensal = ?, ativa = ?
                    WHERE id = ?
                    """,
                    (nome, tipo, cor, orcamento, ativa, item_id),
                )
                conn.commit()
            except sqlite3.IntegrityError:
                return jsonify({"erro": f"Já existe a categoria '{nome}' para '{tipo}'."}), 409
            updated = [c for c in list_categorias_com_uso(conn) if c["id"] == item_id][0]
        export_info = refresh_exports()
        return jsonify({"item": updated, "last_export_at": export_info["gerado_em"]})

    @app.delete("/api/categorias/<int:item_id>")
    def api_delete_categoria(item_id: int):
        with get_connection(cfg["db_path"]) as conn:
            existing = conn.execute("SELECT id FROM categorias WHERE id = ?", (item_id,)).fetchone()
            if existing is None:
                return jsonify({"erro": "Categoria não encontrada."}), 404
            linked = conn.execute(
                "SELECT COUNT(*) AS qtd FROM lancamentos WHERE categoria_id = ?",
                (item_id,),
            ).fetchone()
            if int(linked["qtd"]) > 0:
                return jsonify(
                    {
                        "erro": "Esta categoria possui lançamentos vinculados e não pode ser excluída. Desative-a ou reclassifique os lançamentos."
                    }
                ), 409
            conn.execute("DELETE FROM categorias WHERE id = ?", (item_id,))
            conn.commit()
        export_info = refresh_exports()
        return jsonify({"removido": True, "id": item_id, "last_export_at": export_info["gerado_em"]})

    # ---- Metas ----
    @app.get("/api/metas")
    def api_list_metas():
        with get_connection(cfg["db_path"]) as conn:
            return jsonify({"items": list_metas(conn)})

    @app.post("/api/metas")
    def api_create_meta():
        data = _json_payload()
        titulo = _require_text(data, "titulo", "título", max_len=140)
        fase = _optional_text(data, "fase", max_len=80) or "Fase A - Liquidez"
        valor_alvo = _parse_float(data.get("valor_alvo"), "valor alvo", default=0.0, min_value=0.0)
        valor_atual = _parse_float(data.get("valor_atual"), "valor atual", default=0.0, min_value=0.0)
        prazo = _validate_date_iso(data.get("prazo"), "prazo", allow_empty=True)
        prioridade = _validate_choice(data.get("prioridade"), ALLOWED_META_PRIORIDADES, "prioridade", default="alta")
        status = _validate_choice(data.get("status"), ALLOWED_META_STATUS, "status", default="em_andamento")
        observacao = _optional_text(data, "observacao", max_len=400)

        with get_connection(cfg["db_path"]) as conn:
            cur = conn.execute(
                """
                INSERT INTO metas (titulo, fase, valor_alvo, valor_atual, prazo, prioridade, status, observacao, atualizado_em)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (titulo, fase, valor_alvo, valor_atual, prazo, prioridade, status, observacao, now_iso()),
            )
            conn.commit()
            new_id = int(cur.lastrowid)
            created = [m for m in list_metas(conn) if m["id"] == new_id][0]
        export_info = refresh_exports()
        return jsonify({"item": created, "last_export_at": export_info["gerado_em"]}), 201

    @app.put("/api/metas/<int:item_id>")
    def api_update_meta(item_id: int):
        data = _json_payload()
        with get_connection(cfg["db_path"]) as conn:
            existing = conn.execute("SELECT * FROM metas WHERE id = ?", (item_id,)).fetchone()
            if existing is None:
                return jsonify({"erro": "Meta não encontrada."}), 404

            # Suporta aporte rápido via {"aporte": 250} ou atualização completa
            if "aporte" in data and len(data) <= 2:
                aporte = _parse_float(data.get("aporte"), "aporte")
                novo_valor = round(max(0.0, float(existing["valor_atual"]) + aporte), 2)
                novo_status = existing["status"]
                if float(existing["valor_alvo"]) > 0 and novo_valor >= float(existing["valor_alvo"]):
                    novo_status = "concluida"
                conn.execute(
                    "UPDATE metas SET valor_atual = ?, status = ?, atualizado_em = ? WHERE id = ?",
                    (novo_valor, novo_status, now_iso(), item_id),
                )
            else:
                titulo = _require_text(data, "titulo", "título", max_len=140)
                fase = _optional_text(data, "fase", max_len=80) or "Fase A - Liquidez"
                valor_alvo = _parse_float(data.get("valor_alvo"), "valor alvo", default=0.0, min_value=0.0)
                valor_atual = _parse_float(data.get("valor_atual"), "valor atual", default=0.0, min_value=0.0)
                prazo = _validate_date_iso(data.get("prazo"), "prazo", allow_empty=True)
                prioridade = _validate_choice(data.get("prioridade"), ALLOWED_META_PRIORIDADES, "prioridade", default="alta")
                status = _validate_choice(data.get("status"), ALLOWED_META_STATUS, "status", default="em_andamento")
                observacao = _optional_text(data, "observacao", max_len=400)
                conn.execute(
                    """
                    UPDATE metas
                    SET titulo = ?, fase = ?, valor_alvo = ?, valor_atual = ?, prazo = ?,
                        prioridade = ?, status = ?, observacao = ?, atualizado_em = ?
                    WHERE id = ?
                    """,
                    (titulo, fase, valor_alvo, valor_atual, prazo, prioridade, status, observacao, now_iso(), item_id),
                )
            conn.commit()
            updated = [m for m in list_metas(conn) if m["id"] == item_id][0]
        export_info = refresh_exports()
        return jsonify({"item": updated, "last_export_at": export_info["gerado_em"]})

    @app.delete("/api/metas/<int:item_id>")
    def api_delete_meta(item_id: int):
        with get_connection(cfg["db_path"]) as conn:
            existing = conn.execute("SELECT id FROM metas WHERE id = ?", (item_id,)).fetchone()
            if existing is None:
                return jsonify({"erro": "Meta não encontrada."}), 404
            conn.execute("DELETE FROM metas WHERE id = ?", (item_id,))
            conn.commit()
        export_info = refresh_exports()
        return jsonify({"removido": True, "id": item_id, "last_export_at": export_info["gerado_em"]})

    # ---- Checklist de Rotina ----
    @app.get("/api/checklist")
    def api_list_checklist():
        with get_connection(cfg["db_path"]) as conn:
            return jsonify({"items": list_checklist(conn)})

    @app.post("/api/checklist")
    def api_create_checklist():
        data = _json_payload()
        titulo = _require_text(data, "titulo", "título", max_len=160)
        grupo = _optional_text(data, "grupo", max_len=80) or "Rotina PF"
        with get_connection(cfg["db_path"]) as conn:
            max_ord_row = conn.execute("SELECT COALESCE(MAX(ordem), 0) + 1 AS next_ord FROM checklist_rotina").fetchone()
            cur = conn.execute(
                "INSERT INTO checklist_rotina (titulo, grupo, concluido, ordem) VALUES (?, ?, 0, ?)",
                (titulo, grupo, int(max_ord_row["next_ord"])),
            )
            conn.commit()
            new_id = int(cur.lastrowid)
            created = [i for i in list_checklist(conn) if i["id"] == new_id][0]
        export_info = refresh_exports()
        return jsonify({"item": created, "last_export_at": export_info["gerado_em"]}), 201

    @app.patch("/api/checklist/<int:item_id>")
    def api_patch_checklist(item_id: int):
        data = _json_payload()
        with get_connection(cfg["db_path"]) as conn:
            existing = conn.execute("SELECT * FROM checklist_rotina WHERE id = ?", (item_id,)).fetchone()
            if existing is None:
                return jsonify({"erro": "Item de checklist não encontrado."}), 404
            concluido = (
                _bool_int(data["concluido"])
                if "concluido" in data
                else (0 if int(existing["concluido"]) else 1)
            )
            titulo = _require_text(data, "titulo", "título", max_len=160) if "titulo" in data else existing["titulo"]
            grupo = (_optional_text(data, "grupo", max_len=80) or "Rotina PF") if "grupo" in data else existing["grupo"]
            conn.execute(
                "UPDATE checklist_rotina SET titulo = ?, grupo = ?, concluido = ? WHERE id = ?",
                (titulo, grupo, concluido, item_id),
            )
            conn.commit()
            updated = [i for i in list_checklist(conn) if i["id"] == item_id][0]
        export_info = refresh_exports()
        return jsonify({"item": updated, "last_export_at": export_info["gerado_em"]})

    @app.delete("/api/checklist/<int:item_id>")
    def api_delete_checklist(item_id: int):
        with get_connection(cfg["db_path"]) as conn:
            existing = conn.execute("SELECT id FROM checklist_rotina WHERE id = ?", (item_id,)).fetchone()
            if existing is None:
                return jsonify({"erro": "Item de checklist não encontrado."}), 404
            conn.execute("DELETE FROM checklist_rotina WHERE id = ?", (item_id,))
            conn.commit()
        export_info = refresh_exports()
        return jsonify({"removido": True, "id": item_id, "last_export_at": export_info["gerado_em"]})

    # ---- Exports ----
    @app.post("/api/exports/sync")
    def api_sync_exports():
        mes = _validate_month(request.args.get("mes")) if request.args.get("mes") else None
        info = refresh_exports(mes)
        return jsonify(info)

    @app.get("/api/exports/download/<filename>")
    def api_download_export(filename: str):
        if filename not in EXPORT_FILENAMES:
            abort(404)
        mes = _validate_month(request.args.get("mes")) if request.args.get("mes") else None
        with get_connection(cfg["db_path"]) as conn:
            content_bytes, mimetype = render_export_on_demand(conn, filename, mes)
        return Response(
            content_bytes,
            mimetype=mimetype,
            headers={
                "Content-Disposition": f'attachment; filename="{filename}"',
                "Cache-Control": "no-store",
            },
        )

    # ---- Configuracao Aporte Inicial PJ (R$ 4k) ----
    @app.get("/api/config/aporte-pj")
    def api_get_aporte_pj():
        with get_connection(cfg["db_path"]) as conn:
            summary = get_dashboard_summary(conn)
        return jsonify(summary["aporte_inicial_pj"])

    @app.put("/api/config/aporte-pj")
    def api_update_aporte_pj():
        data = _json_payload()
        orcamento = _parse_float(
            data.get("orcamento_aprovado"),
            "orçamento aprovado PJ",
            min_value=0.0,
        )
        with get_connection(cfg["db_path"]) as conn:
            set_config_value(conn, "orcamento_inicial_pj", f"{orcamento:.2f}")
            conn.commit()
            summary = get_dashboard_summary(conn)
        export_info = refresh_exports()
        return jsonify(
            {
                "aporte_inicial_pj": summary["aporte_inicial_pj"],
                "last_export_at": export_info["gerado_em"],
            }
        )

    # ---- Importador Offline OFX / CSV ----
    @app.get("/api/importar/arquivos")
    def api_list_extratos():
        return jsonify(
            {
                "extratos_dir": str(cfg["extratos_dir"]),
                "arquivos": list_statement_files(cfg["extratos_dir"]),
            }
        )

    @app.post("/api/importar/preview")
    def api_import_preview():
        if request.content_type and "multipart/form-data" in request.content_type.lower():
            conta_id = _parse_int_id(request.form.get("conta_id"), "conta")
            upload = request.files.get("file")
            if upload is None or not upload.filename:
                raise ApiValidationError("Selecione um arquivo .OFX ou .CSV para pré-visualizar.")
            filename = Path(upload.filename).name
            raw_bytes = upload.read()
        else:
            data = _json_payload()
            conta_id = _parse_int_id(data.get("conta_id"), "conta")
            raw_name = _require_text(data, "filename", "arquivo", max_len=255)
            filename = Path(raw_name).name
            if filename != raw_name or ".." in filename:
                raise ApiValidationError("Nome de arquivo inválido.")
            target_path = (cfg["extratos_dir"] / filename).resolve()
            if not target_path.is_file() or target_path.parent != cfg["extratos_dir"].resolve():
                return jsonify({"erro": f"Arquivo '{filename}' não encontrado na pasta de extratos."}), 404
            raw_bytes = target_path.read_bytes()

        if not raw_bytes:
            raise ApiValidationError("O arquivo selecionado está vazio.")

        with get_connection(cfg["db_path"]) as conn:
            conta_row = conn.execute("SELECT id, nome FROM contas WHERE id = ?", (conta_id,)).fetchone()
            if conta_row is None:
                return jsonify({"erro": "Conta bancária não encontrada."}), 404

            try:
                formato, parsed_items = parse_statement(filename, raw_bytes, conta_id)
            except StatementParseError as exc:
                raise ApiValidationError(str(exc)) from exc

            existing_hashes = {
                r["import_hash"]
                for r in conn.execute(
                    "SELECT import_hash FROM lancamentos WHERE import_hash <> ''"
                ).fetchall()
            }
            existing_sigs = {
                (r["data"], r["tipo"], round(float(r["valor"]), 2), str(r["descricao"]).strip().lower())
                for r in conn.execute(
                    "SELECT data, tipo, valor, descricao FROM lancamentos WHERE conta_id = ?",
                    (conta_id,),
                ).fetchall()
            }
            existing_sigs.update(
                (r["data"], "entrada", round(float(r["valor"]), 2), str(r["descricao"]).strip().lower())
                for r in conn.execute(
                    "SELECT data, valor, descricao FROM lancamentos WHERE tipo = 'transferencia' AND conta_destino_id = ?",
                    (conta_id,),
                ).fetchall()
            )
            existing_sigs.update(
                (r["data"], "saida", round(float(r["valor"]), 2), str(r["descricao"]).strip().lower())
                for r in conn.execute(
                    "SELECT data, valor, descricao FROM lancamentos WHERE tipo = 'transferencia' AND conta_id = ?",
                    (conta_id,),
                ).fetchall()
            )

        preview_items: list[dict[str, Any]] = []
        duplicados = 0
        for item in parsed_items:
            sig = (item["data"], item["tipo"], item["valor"], item["descricao"].strip().lower())
            is_dup = (item["import_hash"] in existing_hashes) or (sig in existing_sigs)
            if is_dup:
                duplicados += 1
            preview_items.append({**item, "duplicado": is_dup})

        return jsonify(
            {
                "arquivo": filename,
                "formato": formato,
                "conta_id": conta_id,
                "conta_nome": conta_row["nome"],
                "total": len(preview_items),
                "novos": len(preview_items) - duplicados,
                "duplicados": duplicados,
                "itens": preview_items,
            }
        )

    @app.post("/api/importar/confirmar")
    def api_import_confirm():
        data = _json_payload()
        conta_id = _parse_int_id(data.get("conta_id"), "conta")
        raw_itens = data.get("itens")
        if not isinstance(raw_itens, list) or not raw_itens:
            raise ApiValidationError("Nenhum lançamento selecionado para importação.")

        with get_connection(cfg["db_path"]) as conn:
            conta_row = conn.execute("SELECT id FROM contas WHERE id = ?", (conta_id,)).fetchone()
            if conta_row is None:
                return jsonify({"erro": "Conta bancária não encontrada."}), 404

            existing_hashes = {
                r["import_hash"]
                for r in conn.execute(
                    "SELECT import_hash FROM lancamentos WHERE import_hash <> ''"
                ).fetchall()
            }

            prepared: list[tuple[dict[str, Any], str]] = []
            ignorados_duplicados = 0
            meses_afetados: set[str] = set()

            for raw_item in raw_itens:
                if not isinstance(raw_item, dict):
                    raise ApiValidationError("Item de importação inválido.")
                item_payload = dict(raw_item)
                direcao = str(raw_item.get("direcao") or "").strip().lower()
                if item_payload.get("tipo") == "transferencia" and direcao == "entrada":
                    if raw_item.get("conta_id") in (None, ""):
                        raise ApiValidationError("Selecione a conta de origem da transferência recebida.")
                    item_payload["conta_id"] = raw_item.get("conta_id")
                    item_payload["conta_destino_id"] = conta_id
                else:
                    item_payload["conta_id"] = conta_id
                item_payload.setdefault("status", "confirmado")
                clean = _validate_lancamento_payload(conn, item_payload)
                imp_hash = str(raw_item.get("import_hash") or "").strip()[:128]
                if imp_hash and imp_hash in existing_hashes:
                    ignorados_duplicados += 1
                    continue
                if imp_hash:
                    existing_hashes.add(imp_hash)
                prepared.append((clean, imp_hash))
                meses_afetados.add(clean["data"][:7])

            ts = now_iso()
            created_ids: list[int] = []
            for clean, imp_hash in prepared:
                cur = conn.execute(
                    """
                    INSERT INTO lancamentos
                        (data, tipo, descricao, valor, conta_id, conta_destino_id, categoria_id, status, esfera, recorrente, observacao, import_hash, criado_em)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        clean["data"],
                        clean["tipo"],
                        clean["descricao"],
                        clean["valor"],
                        clean["conta_id"],
                        clean["conta_destino_id"],
                        clean["categoria_id"],
                        clean["status"],
                        clean["esfera"],
                        clean["recorrente"],
                        clean["observacao"],
                        imp_hash,
                        ts,
                    ),
                )
                created_ids.append(int(cur.lastrowid))
            conn.commit()

        mes_ref = sorted(meses_afetados)[-1] if meses_afetados else None
        export_info = refresh_exports(mes_ref)
        return jsonify(
            {
                "importados": len(prepared),
                "ignorados_duplicados": ignorados_duplicados,
                "ids": created_ids,
                "meses": sorted(meses_afetados),
                "last_export_at": export_info["gerado_em"],
            }
        ), 201

    return app


def main() -> None:
    cfg = load_config()
    app = create_app(cfg)
    print("=" * 64)
    print(f"  {cfg['app_title']} — 100% Offline (Rede Local / VPN Privada)")
    print(f"  URL exclusiva : http://{cfg['host']}:{cfg['port']}")
    print(f"  SQLite local  : {cfg['db_path']}")
    print(f"  Exports JSON/CSV: {cfg['exports_dir']}")
    print(f"  Proteção PIN  : {'ATIVA' if cfg.get('pin_hash') else 'DESATIVADA (use python app\\set_pin.py)'}")
    print("=" * 64)
    try:
        from waitress import serve
    except ImportError:
        app.run(
            host=cfg["host"],
            port=cfg["port"],
            debug=cfg["debug"],
            threaded=True,
            use_reloader=False,
        )
        return
    serve(app, host=cfg["host"], port=cfg["port"], threads=6)


if __name__ == "__main__":
    main()
