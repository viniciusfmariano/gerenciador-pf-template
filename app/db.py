"""Camada SQLite offline e exportação automática de resumo consolidado em PF_DATA_DIR / PF_AI_EXPORT_DIR."""

from __future__ import annotations

import csv
import io
import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path
from typing import Any

EXPORT_FILENAMES = (
    "resumo_pf.json",
    "lancamentos.json",
    "lancamentos.csv",
    "contas.json",
    "contas.csv",
    "categorias.json",
    "categorias.csv",
    "metas.json",
    "metas.csv",
)

AI_PUBLIC_EXPORT_FILENAME = "resumo_pf.json"
DETAILED_EXPORT_FILENAMES = tuple(
    name for name in EXPORT_FILENAMES if name != AI_PUBLIC_EXPORT_FILENAME
)
AI_EXPOSED_FIELDS = (
    "saldo_total_pf",
    "kpis_mes",
    "aporte_inicial_pj (totais)",
    "pj_operacional_mes",
    "total_lancamentos",
    "qtd_contas_ativas",
)
AI_BLOCKED_FIELDS = (
    "contas (saldos e instituições individuais)",
    "lancamentos (descrições, datas e valores individuais)",
    "categorias_gastos_mes",
    "metas",
    "checklist",
    "aporte_inicial_pj.ultimos_gastos",
)

SEED_CONTAS = (
    (
        "Conta Principal",
        "Banco Digital Exemplo",
        "corrente",
        0.0,
        "ativa",
        "Movimentação diária PF · Acesso web via navegador dedicado",
    ),
    (
        "Carteira Digital",
        "Carteira Exemplo",
        "carteira",
        0.0,
        "ativa",
        "Movimentação e integrações · 2FA ativo",
    ),
    (
        "Reserva Patrimonial",
        "Banco Exemplo",
        "reserva",
        0.0,
        "planejada",
        "Conta reserva para proteção patrimonial",
    ),
    (
        "Corretora (Investimentos)",
        "Corretora Exemplo",
        "investimento",
        0.0,
        "planejada",
        "Diversificação futura com 2FA e lista branca",
    ),
)

SEED_CATEGORIAS = (
    ("Pró-labore / Retirada", "entrada", "#10b981", 0.0),
    ("Serviços / Extras PF", "entrada", "#06b6d4", 0.0),
    ("Venda de Bens", "entrada", "#8b5cf6", 0.0),
    ("Rendimentos / Outros", "entrada", "#3b82f6", 0.0),
    ("Moradia & Contas Fixas", "saida", "#ef4444", 0.0),
    ("Alimentação Pessoal", "saida", "#f97316", 0.0),
    ("Transporte & Mobilidade", "saida", "#f59e0b", 0.0),
    ("Saúde & Bem-estar", "saida", "#ec4899", 0.0),
    ("Obrigações Fiscais / DAS", "saida", "#dc2626", 0.0),
    ("Empréstimos & Renegociações", "saida", "#b91c1c", 0.0),
    ("Educação & Estudos", "saida", "#6366f1", 0.0),
    ("Assinaturas & Serviços", "saida", "#a855f7", 0.0),
    ("Lazer & Pessoal", "saida", "#14b8a6", 0.0),
    ("Reserva & Metas", "saida", "#22c55e", 0.0),
)

PJ_TRACKING_CATEGORIAS = (
    ("Aporte Inicial PJ (R$ 4k)", "saida", "#f59e0b", 0.0),
    ("Despesa Operacional PJ (Temporária)", "saida", "#38bdf8", 0.0),
)

DEFAULT_ORCAMENTO_INICIAL_PJ = 4000.0

SEED_METAS = (
    (
        "Reserva de Emergência (6 meses)",
        "Fase A - Liquidez",
        10000.0,
        0.0,
        "",
        "alta",
        "em_andamento",
        "Construir liquidez pessoal separada de qualquer capital empresarial.",
    ),
    (
        "Regularização Fiscal & Obrigações",
        "Fase B - Regularização",
        1000.0,
        0.0,
        "",
        "alta",
        "em_andamento",
        "Manter impostos e obrigações pessoais rigorosamente em dia.",
    ),
    (
        "Fundo de Estudos & Capacitação",
        "Fase C - Longo Prazo",
        0.0,
        0.0,
        "",
        "media",
        "pausada",
        "Assumir somente após consolidar caixa e equilíbrio pessoal.",
    ),
)

SEED_CHECKLIST = (
    ("Importar extratos OFX/CSV dos bancos na aba Importar Extrato", "Conciliação Bancária", 0, 1),
    ("Revisar lançamentos classificados como Aporte Inicial PJ", "Separação PF × PJ", 0, 2),
    ("Conferir faturas, vencimentos e obrigações fiscais da semana", "Fiscal & Faturas", 0, 3),
    ("Conferir se os saldos no painel batem no centavo com os extratos reais", "Conciliação Bancária", 0, 4),
)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def current_month_str() -> str:
    return date.today().strftime("%Y-%m")


@contextmanager
def get_connection(db_path: Path) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(db_path, timeout=10.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(config: dict[str, Any]) -> None:
    """Cria as tabelas SQLite e insere dados iniciais padrão sem valores fictícios."""
    db_path: Path = config["db_path"]
    with get_connection(db_path) as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS contas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL UNIQUE,
                instituicao TEXT NOT NULL,
                tipo TEXT NOT NULL CHECK(tipo IN ('corrente','carteira','reserva','investimento','dinheiro')),
                saldo_inicial REAL NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'ativa' CHECK(status IN ('ativa','planejada','arquivada')),
                observacao TEXT DEFAULT '',
                criado_em TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS categorias (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                nome TEXT NOT NULL,
                tipo TEXT NOT NULL CHECK(tipo IN ('entrada','saida')),
                cor TEXT NOT NULL DEFAULT '#10b981',
                orcamento_mensal REAL NOT NULL DEFAULT 0,
                ativa INTEGER NOT NULL DEFAULT 1,
                UNIQUE(nome, tipo)
            );

            CREATE TABLE IF NOT EXISTS lancamentos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                data TEXT NOT NULL,
                tipo TEXT NOT NULL CHECK(tipo IN ('entrada','saida','transferencia')),
                descricao TEXT NOT NULL,
                valor REAL NOT NULL CHECK(valor > 0),
                conta_id INTEGER NOT NULL REFERENCES contas(id),
                conta_destino_id INTEGER REFERENCES contas(id),
                categoria_id INTEGER REFERENCES categorias(id),
                status TEXT NOT NULL DEFAULT 'confirmado' CHECK(status IN ('confirmado','pendente')),
                recorrente INTEGER NOT NULL DEFAULT 0,
                observacao TEXT DEFAULT '',
                esfera TEXT NOT NULL DEFAULT 'pf' CHECK(esfera IN ('pf','pj_aporte_inicial','pj_operacional')),
                import_hash TEXT NOT NULL DEFAULT '',
                criado_em TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS configuracoes (
                chave TEXT PRIMARY KEY,
                valor TEXT NOT NULL,
                atualizado_em TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS metas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                titulo TEXT NOT NULL,
                fase TEXT NOT NULL DEFAULT 'Fase A - Liquidez',
                valor_alvo REAL NOT NULL DEFAULT 0,
                valor_atual REAL NOT NULL DEFAULT 0,
                prazo TEXT DEFAULT '',
                prioridade TEXT NOT NULL DEFAULT 'alta' CHECK(prioridade IN ('alta','media','baixa')),
                status TEXT NOT NULL DEFAULT 'em_andamento' CHECK(status IN ('em_andamento','concluida','pausada')),
                observacao TEXT DEFAULT '',
                atualizado_em TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS checklist_rotina (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                titulo TEXT NOT NULL,
                grupo TEXT NOT NULL,
                concluido INTEGER NOT NULL DEFAULT 0,
                ordem INTEGER NOT NULL DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS auditoria_ia (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                consultado_em TEXT NOT NULL,
                origem_ip TEXT NOT NULL DEFAULT '',
                mes_referencia TEXT NOT NULL DEFAULT '',
                campos_retornados TEXT NOT NULL DEFAULT '',
                user_agent TEXT NOT NULL DEFAULT ''
            );

            CREATE INDEX IF NOT EXISTS idx_lancamentos_data ON lancamentos(data);
            CREATE INDEX IF NOT EXISTS idx_lancamentos_conta ON lancamentos(conta_id);
            CREATE INDEX IF NOT EXISTS idx_lancamentos_destino ON lancamentos(conta_destino_id);
            CREATE INDEX IF NOT EXISTS idx_lancamentos_categoria ON lancamentos(categoria_id);
            CREATE INDEX IF NOT EXISTS idx_auditoria_ia_data ON auditoria_ia(consultado_em);
            """
        )
        _migrate_schema(conn)
        _seed_defaults(conn)
        conn.commit()


def _migrate_schema(conn: sqlite3.Connection) -> None:
    """Garante colunas e indices novos em bancos SQLite ja existentes."""
    cols = {row["name"] for row in conn.execute("PRAGMA table_info(lancamentos)").fetchall()}
    if "esfera" not in cols:
        conn.execute("ALTER TABLE lancamentos ADD COLUMN esfera TEXT NOT NULL DEFAULT 'pf'")
    if "import_hash" not in cols:
        conn.execute("ALTER TABLE lancamentos ADD COLUMN import_hash TEXT NOT NULL DEFAULT ''")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_lancamentos_esfera ON lancamentos(esfera)")
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS idx_lancamentos_import_hash ON lancamentos(import_hash) WHERE import_hash <> ''"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS auditoria_ia (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            consultado_em TEXT NOT NULL,
            origem_ip TEXT NOT NULL DEFAULT '',
            mes_referencia TEXT NOT NULL DEFAULT '',
            campos_retornados TEXT NOT NULL DEFAULT '',
            user_agent TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_auditoria_ia_data ON auditoria_ia(consultado_em)")


def _table_is_empty(conn: sqlite3.Connection, table_name: str) -> bool:
    row = conn.execute(f"SELECT COUNT(*) AS total FROM {table_name}").fetchone()
    return int(row["total"]) == 0


def _seed_defaults(conn: sqlite3.Connection) -> None:
    timestamp = now_iso()

    if _table_is_empty(conn, "contas"):
        conn.executemany(
            """
            INSERT INTO contas (nome, instituicao, tipo, saldo_inicial, status, observacao, criado_em)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [(*item, timestamp) for item in SEED_CONTAS],
        )

    if _table_is_empty(conn, "categorias"):
        conn.executemany(
            """
            INSERT INTO categorias (nome, tipo, cor, orcamento_mensal, ativa)
            VALUES (?, ?, ?, ?, 1)
            """,
            SEED_CATEGORIAS,
        )

    conn.executemany(
        """
        INSERT OR IGNORE INTO categorias (nome, tipo, cor, orcamento_mensal, ativa)
        VALUES (?, ?, ?, ?, 1)
        """,
        PJ_TRACKING_CATEGORIAS,
    )

    conn.execute(
        """
        INSERT OR IGNORE INTO configuracoes (chave, valor, atualizado_em)
        VALUES ('orcamento_inicial_pj', ?, ?)
        """,
        (f"{DEFAULT_ORCAMENTO_INICIAL_PJ:.2f}", timestamp),
    )

    if _table_is_empty(conn, "metas"):
        conn.executemany(
            """
            INSERT INTO metas (titulo, fase, valor_alvo, valor_atual, prazo, prioridade, status, observacao, atualizado_em)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [(*item, timestamp) for item in SEED_METAS],
        )

    if _table_is_empty(conn, "checklist_rotina"):
        conn.executemany(
            """
            INSERT INTO checklist_rotina (titulo, grupo, concluido, ordem)
            VALUES (?, ?, ?, ?)
            """,
            SEED_CHECKLIST,
        )


def get_config_float(conn: sqlite3.Connection, chave: str, default: float = 0.0) -> float:
    row = conn.execute("SELECT valor FROM configuracoes WHERE chave = ?", (chave,)).fetchone()
    if row is None:
        return default
    try:
        return round(float(row["valor"]), 2)
    except (TypeError, ValueError):
        return default


def set_config_value(conn: sqlite3.Connection, chave: str, valor: str) -> None:
    conn.execute(
        """
        INSERT INTO configuracoes (chave, valor, atualizado_em)
        VALUES (?, ?, ?)
        ON CONFLICT(chave) DO UPDATE SET
            valor = excluded.valor,
            atualizado_em = excluded.atualizado_em
        """,
        (chave, valor, now_iso()),
    )


def get_contas_com_saldo(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT
            c.id,
            c.nome,
            c.instituicao,
            c.tipo,
            c.saldo_inicial,
            c.status,
            c.observacao,
            c.criado_em,
            COALESCE(orig.entradas, 0) AS entradas_confirmadas,
            COALESCE(orig.saidas, 0) AS saidas_confirmadas,
            COALESCE(orig.transf_saida, 0) AS transf_saida_confirmadas,
            COALESCE(dest.transf_entrada, 0) AS transf_entrada_confirmadas,
            COALESCE(orig.qtd_orig, 0) + COALESCE(dest.qtd_dest, 0) AS total_lancamentos
        FROM contas c
        LEFT JOIN (
            SELECT
                conta_id,
                SUM(CASE WHEN tipo = 'entrada' AND status = 'confirmado' THEN valor ELSE 0 END) AS entradas,
                SUM(CASE WHEN tipo = 'saida' AND status = 'confirmado' THEN valor ELSE 0 END) AS saidas,
                SUM(CASE WHEN tipo = 'transferencia' AND status = 'confirmado' THEN valor ELSE 0 END) AS transf_saida,
                COUNT(*) AS qtd_orig
            FROM lancamentos
            GROUP BY conta_id
        ) orig ON orig.conta_id = c.id
        LEFT JOIN (
            SELECT
                conta_destino_id,
                SUM(CASE WHEN tipo = 'transferencia' AND status = 'confirmado' THEN valor ELSE 0 END) AS transf_entrada,
                COUNT(*) AS qtd_dest
            FROM lancamentos
            WHERE conta_destino_id IS NOT NULL
            GROUP BY conta_destino_id
        ) dest ON dest.conta_destino_id = c.id
        ORDER BY
            CASE c.status WHEN 'ativa' THEN 0 WHEN 'planejada' THEN 1 ELSE 2 END,
            c.id ASC
        """
    ).fetchall()

    result: list[dict[str, Any]] = []
    for r in rows:
        saldo_atual = (
            float(r["saldo_inicial"])
            + float(r["entradas_confirmadas"])
            - float(r["saidas_confirmadas"])
            - float(r["transf_saida_confirmadas"])
            + float(r["transf_entrada_confirmadas"])
        )
        result.append(
            {
                "id": int(r["id"]),
                "nome": r["nome"],
                "instituicao": r["instituicao"],
                "tipo": r["tipo"],
                "saldo_inicial": round(float(r["saldo_inicial"]), 2),
                "saldo_atual": round(saldo_atual, 2),
                "status": r["status"],
                "observacao": r["observacao"] or "",
                "criado_em": r["criado_em"],
                "total_lancamentos": int(r["total_lancamentos"]),
            }
        )
    return result


def list_categorias_com_uso(
    conn: sqlite3.Connection,
    mes: str | None = None,
    *,
    incluir_inativas: bool = True,
    esfera: str | None = None,
) -> list[dict[str, Any]]:
    target_mes = mes or current_month_str()
    where_clause = "" if incluir_inativas else "WHERE cat.ativa = 1"
    esfera_filter = " AND esfera = ?" if esfera else ""
    params: list[Any] = [target_mes]
    if esfera:
        params.append(esfera)
    rows = conn.execute(
        f"""
        SELECT
            cat.id,
            cat.nome,
            cat.tipo,
            cat.cor,
            cat.orcamento_mensal,
            cat.ativa,
            COALESCE(uso.realizado_mes, 0) AS realizado_mes,
            COALESCE(uso_total.total_lancamentos, 0) AS total_lancamentos
        FROM categorias cat
        LEFT JOIN (
            SELECT
                categoria_id,
                SUM(CASE WHEN status = 'confirmado' AND substr(data, 1, 7) = ?{esfera_filter} THEN valor ELSE 0 END) AS realizado_mes
            FROM lancamentos
            WHERE categoria_id IS NOT NULL
            GROUP BY categoria_id
        ) uso ON uso.categoria_id = cat.id
        LEFT JOIN (
            SELECT categoria_id, COUNT(*) AS total_lancamentos
            FROM lancamentos
            WHERE categoria_id IS NOT NULL
            GROUP BY categoria_id
        ) uso_total ON uso_total.categoria_id = cat.id
        {where_clause}
        ORDER BY cat.tipo ASC, cat.nome ASC
        """,
        params,
    ).fetchall()

    items: list[dict[str, Any]] = []
    for r in rows:
        orc = round(float(r["orcamento_mensal"]), 2)
        realizado = round(float(r["realizado_mes"]), 2)
        pct = round((realizado / orc) * 100.0, 1) if orc > 0 else 0.0
        items.append(
            {
                "id": int(r["id"]),
                "nome": r["nome"],
                "tipo": r["tipo"],
                "cor": r["cor"],
                "orcamento_mensal": orc,
                "ativa": bool(r["ativa"]),
                "realizado_mes": realizado,
                "percentual_orcamento": pct,
                "total_lancamentos": int(r["total_lancamentos"]),
            }
        )
    return items


def list_lancamentos(
    conn: sqlite3.Connection,
    *,
    mes: str | None = None,
    tipo: str | None = None,
    conta_id: int | None = None,
    categoria_id: int | None = None,
    status: str | None = None,
    esfera: str | None = None,
    busca: str | None = None,
) -> list[dict[str, Any]]:
    conditions: list[str] = []
    params: list[Any] = []

    if mes:
        conditions.append("substr(l.data, 1, 7) = ?")
        params.append(mes)
    if tipo:
        conditions.append("l.tipo = ?")
        params.append(tipo)
    if conta_id is not None:
        conditions.append("(l.conta_id = ? OR l.conta_destino_id = ?)")
        params.extend([conta_id, conta_id])
    if categoria_id is not None:
        conditions.append("l.categoria_id = ?")
        params.append(categoria_id)
    if status:
        conditions.append("l.status = ?")
        params.append(status)
    if esfera:
        conditions.append("l.esfera = ?")
        params.append(esfera)
    if busca:
        like_term = f"%{busca.strip()}%"
        conditions.append("(l.descricao LIKE ? OR l.observacao LIKE ?)")
        params.extend([like_term, like_term])

    where_sql = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = conn.execute(
        f"""
        SELECT
            l.id,
            l.data,
            l.tipo,
            l.descricao,
            l.valor,
            l.conta_id,
            c_orig.nome AS conta_nome,
            l.conta_destino_id,
            c_dest.nome AS conta_destino_nome,
            l.categoria_id,
            cat.nome AS categoria_nome,
            cat.cor AS categoria_cor,
            l.status,
            l.recorrente,
            l.observacao,
            l.esfera,
            l.import_hash,
            l.criado_em
        FROM lancamentos l
        JOIN contas c_orig ON c_orig.id = l.conta_id
        LEFT JOIN contas c_dest ON c_dest.id = l.conta_destino_id
        LEFT JOIN categorias cat ON cat.id = l.categoria_id
        {where_sql}
        ORDER BY l.data DESC, l.id DESC
        """,
        params,
    ).fetchall()

    return [
        {
            "id": int(r["id"]),
            "data": r["data"],
            "tipo": r["tipo"],
            "descricao": r["descricao"],
            "valor": round(float(r["valor"]), 2),
            "conta_id": int(r["conta_id"]),
            "conta_nome": r["conta_nome"],
            "conta_destino_id": int(r["conta_destino_id"]) if r["conta_destino_id"] is not None else None,
            "conta_destino_nome": r["conta_destino_nome"],
            "categoria_id": int(r["categoria_id"]) if r["categoria_id"] is not None else None,
            "categoria_nome": r["categoria_nome"],
            "categoria_cor": r["categoria_cor"],
            "status": r["status"],
            "recorrente": bool(r["recorrente"]),
            "observacao": r["observacao"] or "",
            "esfera": r["esfera"] or "pf",
            "import_hash": r["import_hash"] or "",
            "criado_em": r["criado_em"],
        }
        for r in rows
    ]


def list_metas(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, titulo, fase, valor_alvo, valor_atual, prazo, prioridade, status, observacao, atualizado_em
        FROM metas
        ORDER BY
            CASE status WHEN 'em_andamento' THEN 0 WHEN 'pausada' THEN 1 ELSE 2 END,
            CASE prioridade WHEN 'alta' THEN 0 WHEN 'media' THEN 1 ELSE 2 END,
            id ASC
        """
    ).fetchall()

    metas: list[dict[str, Any]] = []
    for r in rows:
        alvo = round(float(r["valor_alvo"]), 2)
        atual = round(float(r["valor_atual"]), 2)
        if alvo > 0:
            pct = round(min(100.0, (atual / alvo) * 100.0), 1)
        elif r["status"] == "concluida":
            pct = 100.0
        else:
            pct = 0.0
        metas.append(
            {
                "id": int(r["id"]),
                "titulo": r["titulo"],
                "fase": r["fase"],
                "valor_alvo": alvo,
                "valor_atual": atual,
                "progresso_pct": pct,
                "prazo": r["prazo"] or "",
                "prioridade": r["prioridade"],
                "status": r["status"],
                "observacao": r["observacao"] or "",
                "atualizado_em": r["atualizado_em"],
            }
        )
    return metas


def list_checklist(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, titulo, grupo, concluido, ordem
        FROM checklist_rotina
        ORDER BY concluido ASC, ordem ASC, id ASC
        """
    ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "titulo": r["titulo"],
            "grupo": r["grupo"],
            "concluido": bool(r["concluido"]),
            "ordem": int(r["ordem"]),
        }
        for r in rows
    ]


def _last_n_months(mes_ref: str, count: int = 6) -> list[str]:
    year_str, month_str = mes_ref.split("-", 1)
    year = int(year_str)
    month = int(month_str)
    months: list[str] = []
    for _ in range(count):
        months.append(f"{year:04d}-{month:02d}")
        month -= 1
        if month == 0:
            month = 12
            year -= 1
    months.reverse()
    return months


def get_dashboard_summary(conn: sqlite3.Connection, mes: str | None = None) -> dict[str, Any]:
    target_mes = mes or current_month_str()
    contas = get_contas_com_saldo(conn)
    saldo_total_pf = round(
        sum(c["saldo_atual"] for c in contas if c["status"] != "arquivada"),
        2,
    )

    kpi_row = conn.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN esfera = 'pf' AND tipo = 'entrada' AND status = 'confirmado' THEN valor ELSE 0 END), 0) AS entradas,
            COALESCE(SUM(CASE WHEN esfera = 'pf' AND tipo = 'saida' AND status = 'confirmado' THEN valor ELSE 0 END), 0) AS saidas,
            COALESCE(SUM(CASE WHEN esfera = 'pf' AND tipo = 'entrada' AND status = 'pendente' THEN valor ELSE 0 END), 0) AS entradas_pendentes,
            COALESCE(SUM(CASE WHEN esfera = 'pf' AND tipo = 'saida' AND status = 'pendente' THEN valor ELSE 0 END), 0) AS saidas_pendentes,
            COALESCE(SUM(CASE WHEN esfera = 'pf' AND status = 'pendente' THEN 1 ELSE 0 END), 0) AS qtd_pendentes,
            COALESCE(SUM(CASE WHEN esfera IN ('pj_aporte_inicial', 'pj_operacional') AND tipo = 'saida' AND status = 'confirmado' THEN valor ELSE 0 END), 0) AS saidas_pj_mes,
            COALESCE(SUM(CASE WHEN esfera = 'pj_operacional' AND tipo = 'saida' AND status = 'confirmado' THEN valor ELSE 0 END), 0) AS pj_operacional_mes
        FROM lancamentos
        WHERE substr(data, 1, 7) = ?
        """,
        (target_mes,),
    ).fetchone()

    entradas = round(float(kpi_row["entradas"]), 2)
    saidas = round(float(kpi_row["saidas"]), 2)
    saidas_pj_mes = round(float(kpi_row["saidas_pj_mes"]), 2)
    pj_operacional_mes = round(float(kpi_row["pj_operacional_mes"]), 2)
    kpis_mes = {
        "entradas": entradas,
        "saidas": saidas,
        "balanco": round(entradas - saidas, 2),
        "entradas_pendentes": round(float(kpi_row["entradas_pendentes"]), 2),
        "saidas_pendentes": round(float(kpi_row["saidas_pendentes"]), 2),
        "qtd_pendentes": int(kpi_row["qtd_pendentes"]),
        "saidas_pj_mes": saidas_pj_mes,
    }

    months = _last_n_months(target_mes, 6)
    placeholders = ",".join("?" for _ in months)
    fluxo_rows = conn.execute(
        f"""
        SELECT
            substr(data, 1, 7) AS mes,
            COALESCE(SUM(CASE WHEN tipo = 'entrada' AND status = 'confirmado' THEN valor ELSE 0 END), 0) AS entradas,
            COALESCE(SUM(CASE WHEN tipo = 'saida' AND status = 'confirmado' THEN valor ELSE 0 END), 0) AS saidas
        FROM lancamentos
        WHERE substr(data, 1, 7) IN ({placeholders})
          AND esfera = 'pf'
        GROUP BY substr(data, 1, 7)
        """,
        months,
    ).fetchall()
    fluxo_map = {
        r["mes"]: {
            "entradas": round(float(r["entradas"]), 2),
            "saidas": round(float(r["saidas"]), 2),
        }
        for r in fluxo_rows
    }
    fluxo_6_meses = []
    for m in months:
        vals = fluxo_map.get(m, {"entradas": 0.0, "saidas": 0.0})
        fluxo_6_meses.append(
            {
                "mes": m,
                "entradas": vals["entradas"],
                "saidas": vals["saidas"],
                "balanco": round(vals["entradas"] - vals["saidas"], 2),
            }
        )

    categorias = list_categorias_com_uso(conn, target_mes, esfera="pf")
    categorias_gastos_mes = sorted(
        [
            {
                "id": c["id"],
                "nome": c["nome"],
                "cor": c["cor"],
                "valor_gasto": c["realizado_mes"],
                "orcamento_mensal": c["orcamento_mensal"],
                "percentual_orcamento": c["percentual_orcamento"],
            }
            for c in categorias
            if c["tipo"] == "saida" and (c["realizado_mes"] > 0 or c["orcamento_mensal"] > 0)
        ],
        key=lambda item: (-item["valor_gasto"], item["nome"]),
    )

    orcamento_aprovado = get_config_float(conn, "orcamento_inicial_pj", DEFAULT_ORCAMENTO_INICIAL_PJ)
    aporte_row = conn.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN tipo = 'saida' AND status = 'confirmado' THEN valor WHEN tipo = 'entrada' AND status = 'confirmado' THEN -valor ELSE 0 END), 0) AS gasto_confirmado,
            COALESCE(SUM(CASE WHEN tipo = 'saida' AND status = 'pendente' THEN valor ELSE 0 END), 0) AS gasto_pendente,
            COUNT(*) AS qtd_itens
        FROM lancamentos
        WHERE esfera = 'pj_aporte_inicial'
        """
    ).fetchone()
    gasto_confirmado = round(float(aporte_row["gasto_confirmado"]), 2)
    gasto_pendente = round(float(aporte_row["gasto_pendente"]), 2)
    restante_pj = round(orcamento_aprovado - gasto_confirmado, 2)
    pct_pj = (
        round(min(100.0, max(0.0, (gasto_confirmado / orcamento_aprovado) * 100.0)), 1)
        if orcamento_aprovado > 0
        else 0.0
    )
    aporte_inicial_pj = {
        "orcamento_aprovado": orcamento_aprovado,
        "gasto_confirmado": gasto_confirmado,
        "gasto_pendente": gasto_pendente,
        "restante": restante_pj,
        "percentual_usado": pct_pj,
        "qtd_itens": int(aporte_row["qtd_itens"]),
        "ultimos_gastos": list_lancamentos(conn, esfera="pj_aporte_inicial")[:10],
    }

    total_lanc_row = conn.execute("SELECT COUNT(*) AS total FROM lancamentos").fetchone()
    metas = list_metas(conn)
    checklist = list_checklist(conn)
    ultimos_lancamentos = list_lancamentos(conn, mes=target_mes)[:8]

    return {
        "mes_referencia": target_mes,
        "saldo_total_pf": saldo_total_pf,
        "kpis_mes": kpis_mes,
        "aporte_inicial_pj": aporte_inicial_pj,
        "pj_operacional_mes": pj_operacional_mes,
        "contas": contas,
        "categorias_gastos_mes": categorias_gastos_mes,
        "fluxo_6_meses": fluxo_6_meses,
        "metas": metas,
        "checklist": checklist,
        "ultimos_lancamentos": ultimos_lancamentos,
        "total_lancamentos": int(total_lanc_row["total"]),
    }


def _write_atomic_text(target: Path, content: str, *, encoding: str = "utf-8") -> None:
    tmp_path = target.with_name(f"{target.name}.tmp")
    tmp_path.write_text(content, encoding=encoding, newline="")
    os.replace(tmp_path, target)


def _write_json_atomic(target: Path, payload: Any) -> None:
    rendered = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    _write_atomic_text(target, rendered, encoding="utf-8")


def _write_csv_atomic(target: Path, fieldnames: list[str], rows: list[dict[str, Any]]) -> None:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    _write_atomic_text(target, buf.getvalue(), encoding="utf-8-sig")


def list_export_files(exports_dir: Path) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = []
    for name in EXPORT_FILENAMES:
        if name == AI_PUBLIC_EXPORT_FILENAME:
            path = exports_dir / name
            if path.is_file():
                stat = path.stat()
                mod_dt = datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds")
                files.append(
                    {
                        "nome": name,
                        "tamanho_bytes": int(stat.st_size),
                        "modificado_em": mod_dt,
                        "modo": "disco_ia",
                    }
                )
        else:
            files.append(
                {
                    "nome": name,
                    "tamanho_bytes": 0,
                    "modificado_em": "",
                    "modo": "sob_demanda_autenticado",
                }
            )
    return files


def log_ia_access(
    conn: sqlite3.Connection,
    *,
    origem_ip: str,
    mes_referencia: str,
    campos_retornados: list[str],
    user_agent: str = "",
) -> None:
    """Registra consulta da IA ao resumo agregado e mantém histórico recente."""
    conn.execute(
        """
        INSERT INTO auditoria_ia (consultado_em, origem_ip, mes_referencia, campos_retornados, user_agent)
        VALUES (?, ?, ?, ?, ?)
        """,
        (
            now_iso(),
            (origem_ip or "local")[:64],
            (mes_referencia or "")[:16],
            ", ".join(campos_retornados)[:400],
            (user_agent or "")[:160],
        ),
    )
    conn.execute(
        """
        DELETE FROM auditoria_ia
        WHERE id NOT IN (
            SELECT id FROM auditoria_ia ORDER BY id DESC LIMIT 200
        )
        """
    )


def list_ia_audit(conn: sqlite3.Connection, limit: int = 30) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, consultado_em, origem_ip, mes_referencia, campos_retornados, user_agent
        FROM auditoria_ia
        ORDER BY id DESC
        LIMIT ?
        """,
        (max(1, min(int(limit), 200)),),
    ).fetchall()
    return [
        {
            "id": int(r["id"]),
            "consultado_em": r["consultado_em"],
            "origem_ip": r["origem_ip"],
            "mes_referencia": r["mes_referencia"],
            "campos_retornados": r["campos_retornados"],
            "user_agent": r["user_agent"],
        }
        for r in rows
    ]


def build_ai_summary(conn: sqlite3.Connection, mes: str | None = None) -> dict[str, Any]:
    """Gera resumo estritamente agregado para IA, ocultando todos os detalhes."""
    target_mes = mes or current_month_str()
    summary = get_dashboard_summary(conn, target_mes)
    aporte = summary["aporte_inicial_pj"]
    return {
        "gerado_em": now_iso(),
        "mes_referencia": target_mes,
        "saldo_total_pf": summary["saldo_total_pf"],
        "kpis_mes": summary["kpis_mes"],
        "aporte_inicial_pj": {
            "orcamento_aprovado": aporte["orcamento_aprovado"],
            "gasto_confirmado": aporte["gasto_confirmado"],
            "gasto_pendente": aporte["gasto_pendente"],
            "restante": aporte["restante"],
            "percentual_usado": aporte["percentual_usado"],
            "qtd_itens": aporte["qtd_itens"],
        },
        "pj_operacional_mes": summary["pj_operacional_mes"],
        "total_lancamentos": summary["total_lancamentos"],
        "qtd_contas_ativas": sum(1 for c in summary["contas"] if c["status"] == "ativa"),
        "privacidade_ia": {
            "detalhes_ocultos": True,
            "campos_expostos": list(AI_EXPOSED_FIELDS),
            "campos_bloqueados": list(AI_BLOCKED_FIELDS),
        },
    }


def _csv_bytes(fieldnames: list[str], rows: list[dict[str, Any]]) -> bytes:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=fieldnames, extrasaction="ignore")
    writer.writeheader()
    for row in rows:
        writer.writerow(row)
    return buf.getvalue().encode("utf-8-sig")


def render_export_on_demand(
    conn: sqlite3.Connection,
    filename: str,
    mes_referencia: str | None = None,
) -> tuple[bytes, str]:
    """Gera qualquer export JSON/CSV em memória sob demanda (sem gravar detalhes em disco)."""
    target_mes = mes_referencia or current_month_str()
    if filename == "resumo_pf.json":
        payload = build_ai_summary(conn, target_mes)
        return (json.dumps(payload, ensure_ascii=False, indent=2) + "\n").encode("utf-8"), "application/json; charset=utf-8"

    if filename == "lancamentos.json":
        return (json.dumps(list_lancamentos(conn), ensure_ascii=False, indent=2) + "\n").encode("utf-8"), "application/json; charset=utf-8"
    if filename == "lancamentos.csv":
        return _csv_bytes(
            [
                "id", "data", "tipo", "esfera", "descricao", "valor",
                "conta_id", "conta_nome", "conta_destino_id", "conta_destino_nome",
                "categoria_id", "categoria_nome", "status", "recorrente", "observacao", "criado_em",
            ],
            list_lancamentos(conn),
        ), "text/csv; charset=utf-8"

    if filename == "contas.json":
        return (json.dumps(get_contas_com_saldo(conn), ensure_ascii=False, indent=2) + "\n").encode("utf-8"), "application/json; charset=utf-8"
    if filename == "contas.csv":
        return _csv_bytes(
            ["id", "nome", "instituicao", "tipo", "saldo_inicial", "saldo_atual", "status", "observacao", "criado_em"],
            get_contas_com_saldo(conn),
        ), "text/csv; charset=utf-8"

    if filename == "categorias.json":
        return (json.dumps(list_categorias_com_uso(conn, target_mes), ensure_ascii=False, indent=2) + "\n").encode("utf-8"), "application/json; charset=utf-8"
    if filename == "categorias.csv":
        return _csv_bytes(
            ["id", "nome", "tipo", "cor", "orcamento_mensal", "realizado_mes", "percentual_orcamento", "ativa"],
            list_categorias_com_uso(conn, target_mes),
        ), "text/csv; charset=utf-8"

    if filename == "metas.json":
        return (json.dumps(list_metas(conn), ensure_ascii=False, indent=2) + "\n").encode("utf-8"), "application/json; charset=utf-8"
    if filename == "metas.csv":
        return _csv_bytes(
            ["id", "titulo", "fase", "valor_alvo", "valor_atual", "progresso_pct", "prazo", "prioridade", "status", "observacao", "atualizado_em"],
            list_metas(conn),
        ), "text/csv; charset=utf-8"

    raise ValueError(f"Arquivo de exportação desconhecido: {filename}")


def sync_exports(config: dict[str, Any], mes_referencia: str | None = None) -> dict[str, Any]:
    """Exporta atomicamente apenas o resumo filtrado para IA e remove arquivos detalhados em disco."""
    exports_dir: Path = config["exports_dir"]
    exports_dir.mkdir(parents=True, exist_ok=True)
    target_mes = mes_referencia or current_month_str()

    with get_connection(config["db_path"]) as conn:
        resumo_payload = build_ai_summary(conn, target_mes)

    _write_json_atomic(exports_dir / AI_PUBLIC_EXPORT_FILENAME, resumo_payload)
    for detailed_name in DETAILED_EXPORT_FILENAMES:
        (exports_dir / detailed_name).unlink(missing_ok=True)

    return {
        "gerado_em": resumo_payload["gerado_em"],
        "exports_dir": str(exports_dir),
        "arquivos": list_export_files(exports_dir),
    }
