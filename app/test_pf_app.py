"""Testes automatizados do Gerenciador Financeiro PF Offline (importador OFX/CSV + bloco R$ 4k)."""

from __future__ import annotations

import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

PF_ROOT = Path(__file__).resolve().parent.parent
if str(PF_ROOT) not in sys.path:
    sys.path.insert(0, str(PF_ROOT))

from app.db import init_db  # noqa: E402
from app.importer import parse_csv, parse_ofx  # noqa: E402
from app.server import create_app  # noqa: E402
from app.set_pin import hash_pin, update_env_keys, verify_pin  # noqa: E402


SAMPLE_OFX_SGML = """OFXHEADER:100
DATA:OFXSGML
VERSION:102
<OFX>
<BANKMSGSRSV1>
<STMTTRNRS>
<STMTRS>
<BANKTRANLIST>
<STMTTRN>
<TRNTYPE>CREDIT
<DTPOSTED>20261205120000[-3:BRT]
<TRNAMT>2500.00
<FITID>FIT-001
<MEMO>Recebimento Freela PF
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20261210150000[-3:BRT]
<TRNAMT>-450.50
<FITID>FIT-002
<MEMO>Compra Insumos Operacionais
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20261212100000[-3:BRT]
<TRNAMT>-120.00
<FITID>FIT-003
<MEMO>Supermercado Pessoal
<STMTTRN>
<TRNTYPE>DEBIT
<DTPOSTED>20261213090000[-3:BRT]
<TRNAMT>-300.00
<FITID>FIT-004
<MEMO>Transferencia mesma titularidade Carteira Exemplo
</BANKTRANLIST>
</STMTRS>
</STMTTRNRS>
</BANKMSGSRSV1>
</OFX>
"""

SAMPLE_OFX_XML = """<?xml version="1.0" encoding="UTF-8"?>
<OFX>
  <BANKTRANLIST>
    <STMTTRN>
      <TRNTYPE>DEBIT</TRNTYPE>
      <DTPOSTED>20261214</DTPOSTED>
      <TRNAMT>-89.90</TRNAMT>
      <FITID>XML-10</FITID>
      <NAME>Dominio e Servidor</NAME>
      <MEMO>Registro dominio PJ</MEMO>
    </STMTTRN>
  </BANKTRANLIST>
</OFX>
"""

SAMPLE_CSV_BR = """Extrato Bancario - Conta Corrente
Agencia;0001;Saldo anterior;1000,00
Data;Historico;Valor (R$);Identificador
08/12/2026;Padaria do Bairro;-24,50;CSV-1
09/12/2026;Anuncio Evento PJ;-150,00;CSV-2
10/12/2026;Saldo do dia;0,00;IGN-0
11/12/2026;Reembolso Amigo;1.200,00;CSV-3
"""

SAMPLE_CSV_US = """date,title,amount
2026-12-01,Internet Fibra,-99.90
2026-12-02,Venda Item Usado,350.00
"""


class TestGerenciadorPF(unittest.TestCase):
    """Valida parse OFX/CSV, deduplicacao, separacao PF x PJ e card Aporte Inicial 4k."""

    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        base = Path(self.temp_dir.name)
        self.data_dir = base / "_temp-dados"
        self.exports_dir = self.data_dir / "exports"
        self.extratos_dir = self.data_dir / "extratos"
        self.exports_dir.mkdir(parents=True, exist_ok=True)
        self.extratos_dir.mkdir(parents=True, exist_ok=True)

        self.cfg = {
            "base_dir": base,
            "env_path": base / ".env",
            "host": "127.0.0.1",
            "port": 8150,
            "debug": False,
            "data_dir": self.data_dir,
            "exports_dir": self.exports_dir,
            "extratos_dir": self.extratos_dir,
            "db_file": "test_pf.sqlite3",
            "db_path": self.data_dir / "test_pf.sqlite3",
            "app_title": "Central PF Teste",
            "notion_home_url": "",
        }
        self.app = create_app(self.cfg)
        self.app.testing = True
        self.client = self.app.test_client()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def test_parsers_ofx_sgml_xml_and_csv_br_us(self) -> None:
        sgml_items = parse_ofx(SAMPLE_OFX_SGML.encode("utf-8"), conta_id=1)
        self.assertEqual(len(sgml_items), 4)
        self.assertEqual(sgml_items[0]["data"], "2026-12-05")
        self.assertEqual(sgml_items[0]["tipo"], "entrada")
        self.assertEqual(sgml_items[0]["valor"], 2500.0)
        self.assertTrue(sgml_items[3]["sugerir_transferencia"])

        xml_items = parse_ofx(SAMPLE_OFX_XML.encode("utf-8"), conta_id=1)
        self.assertEqual(len(xml_items), 1)
        self.assertEqual(xml_items[0]["valor"], 89.9)
        self.assertIn("Dominio e Servidor", xml_items[0]["descricao"])

        csv_br_items = parse_csv(SAMPLE_CSV_BR.encode("cp1252"), conta_id=1)
        self.assertEqual(len(csv_br_items), 3)  # ignora Saldo do dia
        self.assertEqual(csv_br_items[0]["valor"], 24.5)
        self.assertEqual(csv_br_items[0]["tipo"], "saida")
        self.assertEqual(csv_br_items[2]["valor"], 1200.0)
        self.assertEqual(csv_br_items[2]["tipo"], "entrada")

        csv_us_items = parse_csv(SAMPLE_CSV_US.encode("utf-8"), conta_id=2)
        self.assertEqual(len(csv_us_items), 2)
        self.assertEqual(csv_us_items[0]["valor"], 99.9)
        self.assertEqual(csv_us_items[1]["tipo"], "entrada")

    def test_legacy_db_migration_preserves_existing_records_as_pf(self) -> None:
        legacy_db = self.data_dir / "legacy_pf.sqlite3"
        with closing(sqlite3.connect(legacy_db)) as conn:
            conn.executescript(
                """
                CREATE TABLE contas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nome TEXT NOT NULL UNIQUE,
                    instituicao TEXT NOT NULL,
                    tipo TEXT NOT NULL,
                    saldo_inicial REAL NOT NULL DEFAULT 0,
                    status TEXT NOT NULL DEFAULT 'ativa',
                    observacao TEXT DEFAULT '',
                    criado_em TEXT NOT NULL
                );
                CREATE TABLE categorias (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    nome TEXT NOT NULL,
                    tipo TEXT NOT NULL,
                    cor TEXT NOT NULL DEFAULT '#10b981',
                    orcamento_mensal REAL NOT NULL DEFAULT 0,
                    ativa INTEGER NOT NULL DEFAULT 1,
                    UNIQUE(nome, tipo)
                );
                CREATE TABLE lancamentos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    data TEXT NOT NULL,
                    tipo TEXT NOT NULL,
                    descricao TEXT NOT NULL,
                    valor REAL NOT NULL,
                    conta_id INTEGER NOT NULL REFERENCES contas(id),
                    conta_destino_id INTEGER REFERENCES contas(id),
                    categoria_id INTEGER REFERENCES categorias(id),
                    status TEXT NOT NULL DEFAULT 'confirmado',
                    recorrente INTEGER NOT NULL DEFAULT 0,
                    observacao TEXT DEFAULT '',
                    criado_em TEXT NOT NULL
                );
                INSERT INTO contas VALUES (1, 'Banco Exemplo', 'Banco Exemplo', 'corrente', 100.0, 'ativa', '', '2026-12-01T10:00:00-03:00');
                INSERT INTO categorias VALUES (1, 'Alimentacao', 'saida', '#f97316', 0, 1);
                INSERT INTO lancamentos VALUES (1, '2026-12-01', 'saida', 'Almoco legado', 35.0, 1, NULL, 1, 'confirmado', 0, '', '2026-12-01T12:00:00-03:00');
                """
            )
            conn.commit()

        legacy_cfg = {**self.cfg, "db_path": legacy_db}
        init_db(legacy_cfg)

        with closing(sqlite3.connect(legacy_db)) as conn:
            conn.row_factory = sqlite3.Row
            row = conn.execute("SELECT esfera, import_hash FROM lancamentos WHERE id = 1").fetchone()
            self.assertEqual(row["esfera"], "pf")
            self.assertEqual(row["import_hash"], "")
            cfg_row = conn.execute(
                "SELECT valor FROM configuracoes WHERE chave = 'orcamento_inicial_pj'"
            ).fetchone()
            self.assertEqual(cfg_row["valor"], "4000.00")

    def test_import_preview_dedup_pf_pj_separation_and_4k_block(self) -> None:
        # Grava extrato na pasta local para testar leitura pela pasta e path traversal
        ofx_file = self.extratos_dir / "extrato_dez.ofx"
        ofx_file.write_text(SAMPLE_OFX_SGML, encoding="utf-8")

        bad_path = self.client.post(
            "/api/importar/preview",
            json={"conta_id": 1, "filename": "../financas_pf.sqlite3"},
        )
        self.assertEqual(bad_path.status_code, 400)

        files_resp = self.client.get("/api/importar/arquivos")
        self.assertEqual(files_resp.status_code, 200)
        self.assertEqual(files_resp.get_json()["arquivos"][0]["nome"], "extrato_dez.ofx")

        prev_resp = self.client.post(
            "/api/importar/preview",
            json={"conta_id": 1, "filename": "extrato_dez.ofx"},
        )
        self.assertEqual(prev_resp.status_code, 200)
        prev = prev_resp.get_json()
        self.assertEqual(prev["formato"], "ofx")
        self.assertEqual(prev["total"], 4)
        self.assertEqual(prev["novos"], 4)
        self.assertEqual(prev["duplicados"], 0)

        # Classifica 1 entrada PF, 1 gasto inicial PJ (450.50), 1 saida PF (120.00), 1 transferencia (300.00)
        itens = prev["itens"]
        confirm_payload = {
            "conta_id": 1,
            "itens": [
                {
                    "data": itens[0]["data"],
                    "tipo": "entrada",
                    "descricao": itens[0]["descricao"],
                    "valor": itens[0]["valor"],
                    "esfera": "pf",
                    "import_hash": itens[0]["import_hash"],
                },
                {
                    "data": itens[1]["data"],
                    "tipo": "saida",
                    "descricao": itens[1]["descricao"],
                    "valor": itens[1]["valor"],
                    "esfera": "pj_aporte_inicial",
                    "import_hash": itens[1]["import_hash"],
                },
                {
                    "data": itens[2]["data"],
                    "tipo": "saida",
                    "descricao": itens[2]["descricao"],
                    "valor": itens[2]["valor"],
                    "esfera": "pf",
                    "import_hash": itens[2]["import_hash"],
                },
                {
                    "data": itens[3]["data"],
                    "tipo": "transferencia",
                    "descricao": itens[3]["descricao"],
                    "valor": itens[3]["valor"],
                    "conta_destino_id": 2,
                    "esfera": "pf",
                    "import_hash": itens[3]["import_hash"],
                },
            ],
        }
        conf_resp = self.client.post("/api/importar/confirmar", json=confirm_payload)
        self.assertEqual(conf_resp.status_code, 201)
        self.assertEqual(conf_resp.get_json()["importados"], 4)

        # Reimportar o mesmo OFX via upload multipart deve marcar todos como duplicados
        reprev = self.client.post(
            "/api/importar/preview",
            data={
                "conta_id": "1",
                "file": (io.BytesIO(SAMPLE_OFX_SGML.encode("utf-8")), "extrato_dez.ofx"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(reprev.status_code, 200)
        reprev_data = reprev.get_json()
        self.assertEqual(reprev_data["novos"], 0)
        self.assertEqual(reprev_data["duplicados"], 4)

        # Tambem lanca 1 despesa operacional PJ via API normal
        op_resp = self.client.post(
            "/api/lancamentos",
            json={
                "tipo": "saida",
                "data": "2026-12-14",
                "descricao": "Compra insumos lote temp",
                "valor": 100.0,
                "conta_id": 2,
                "esfera": "pj_operacional",
            },
        )
        self.assertEqual(op_resp.status_code, 201)

        # Valida dashboard 2026-12:
        # Conta 1 (Banco Exemplo): +2500 -450.50 -120 -300 = 1629.50
        # Conta 2 (Carteira Exemplo): +300 -100 = 200.00
        # Saldo Total (bancos no centavo): 1829.50
        # KPIs PF (somente esfera='pf'): entradas=2500.00, saidas=120.00, balanco=2380.00, saidas_pj_mes=550.50
        # Bloco Aporte Inicial PJ (4k - X): orcamento=4000, gasto=450.50, restante=3549.50
        dash = self.client.get("/api/dashboard?mes=2026-12").get_json()
        self.assertEqual(dash["saldo_total_pf"], 1829.5)
        contas_map = {c["id"]: c["saldo_atual"] for c in dash["contas"]}
        self.assertEqual(contas_map[1], 1629.5)
        self.assertEqual(contas_map[2], 200.0)

        self.assertEqual(dash["kpis_mes"]["entradas"], 2500.0)
        self.assertEqual(dash["kpis_mes"]["saidas"], 120.0)
        self.assertEqual(dash["kpis_mes"]["balanco"], 2380.0)
        self.assertEqual(dash["kpis_mes"]["saidas_pj_mes"], 550.5)
        self.assertEqual(dash["pj_operacional_mes"], 100.0)

        aporte = dash["aporte_inicial_pj"]
        self.assertEqual(aporte["orcamento_aprovado"], 4000.0)
        self.assertEqual(aporte["gasto_confirmado"], 450.5)
        self.assertEqual(aporte["restante"], 3549.5)
        self.assertEqual(aporte["qtd_itens"], 1)

        # Atualiza teto do aporte inicial para 4500 e confere restante
        upd_teto = self.client.put("/api/config/aporte-pj", json={"orcamento_aprovado": 4500})
        self.assertEqual(upd_teto.status_code, 200)
        self.assertEqual(upd_teto.get_json()["aporte_inicial_pj"]["restante"], 4049.5)

        # Confere export automatico resumo_pf.json
        resumo_export = json.loads((self.exports_dir / "resumo_pf.json").read_text(encoding="utf-8"))
        self.assertEqual(resumo_export["aporte_inicial_pj"]["orcamento_aprovado"], 4500.0)
        self.assertEqual(resumo_export["aporte_inicial_pj"]["gasto_confirmado"], 450.5)

    def test_pin_auth_rate_limit_and_csrf_protection(self) -> None:
        pin_secret = "9482"
        pin_hash = hash_pin(pin_secret)
        self.assertTrue(verify_pin(pin_secret, pin_hash))
        self.assertFalse(verify_pin("0000", pin_hash))

        # Testa persistencia segura no .env sem salvar texto puro
        env_tmp = Path(self.temp_dir.name) / ".env.test"
        update_env_keys(env_tmp, {"PF_APP_PIN_HASH": pin_hash, "PF_HOST": "127.0.0.1"})
        env_text = env_tmp.read_text(encoding="utf-8")
        self.assertIn("PF_APP_PIN_HASH=pbkdf2_sha256$", env_text)
        self.assertNotIn(pin_secret, env_text)

        protected_cfg = {
            **self.cfg,
            "db_path": self.data_dir / "pin_pf.sqlite3",
            "pin_hash": pin_hash,
            "secret_key": "a" * 64,
        }
        protected_app = create_app(protected_cfg)
        protected_app.testing = True
        c = protected_app.test_client()

        # Sem login: HTML redireciona para /login e API retorna 401
        r_home = c.get("/")
        self.assertEqual(r_home.status_code, 302)
        self.assertTrue(r_home.headers.get("Location", "").endswith("/login"))
        r_home.close()

        self.assertEqual(c.get("/api/dashboard").status_code, 401)
        self.assertEqual(c.get("/api/health").status_code, 200)
        self.assertEqual(c.get("/login").status_code, 200)

        # Protecao CSRF Origin
        csrf_resp = c.post(
            "/api/auth/login",
            json={"pin": pin_secret},
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(csrf_resp.status_code, 403)

        # Rate-limit: 5 falhas -> 6a bloqueada com 429
        for _ in range(5):
            bad = c.post(
                "/api/auth/login",
                json={"pin": "0000"},
                environ_base={"REMOTE_ADDR": "198.51.100.50"},
            )
            self.assertEqual(bad.status_code, 401)
        locked = c.post(
            "/api/auth/login",
            json={"pin": pin_secret},
            environ_base={"REMOTE_ADDR": "198.51.100.50"},
        )
        self.assertEqual(locked.status_code, 429)

        # Login valido em outro IP libera sessao com flags seguras e logout volta a bloquear
        ok = c.post(
            "/api/auth/login",
            json={"pin": pin_secret},
            environ_base={"REMOTE_ADDR": "198.51.100.99"},
        )
        self.assertEqual(ok.status_code, 200)
        cookies = " ; ".join(ok.headers.getlist("Set-Cookie"))
        self.assertIn("HttpOnly", cookies)
        self.assertIn("SameSite=Lax", cookies)

        self.assertEqual(c.get("/").status_code, 200)
        self.assertEqual(c.get("/api/dashboard").status_code, 200)

        c.post("/api/auth/logout")
        self.assertEqual(c.get("/api/dashboard").status_code, 401)

    def test_edit_conta_with_linked_lancamentos_recalculates_saldo(self) -> None:
        r1 = self.client.post(
            "/api/lancamentos",
            json={
                "tipo": "entrada",
                "data": "2026-12-10",
                "descricao": "Entrada vinculada",
                "valor": 500.0,
                "conta_id": 1,
                "esfera": "pf",
            },
        )
        self.assertEqual(r1.status_code, 201)
        r2 = self.client.post(
            "/api/lancamentos",
            json={
                "tipo": "saida",
                "data": "2026-12-11",
                "descricao": "Saida vinculada",
                "valor": 120.0,
                "conta_id": 1,
                "esfera": "pf",
            },
        )
        self.assertEqual(r2.status_code, 201)

        upd = self.client.put(
            "/api/contas/1",
            json={
                "nome": "Conta Exemplo Principal",
                "instituicao": "Banco Exemplo S.A.",
                "tipo": "carteira",
                "saldo_inicial": 1000.0,
                "status": "ativa",
                "observacao": "Ajustado apos vinculo",
            },
        )
        self.assertEqual(upd.status_code, 200)
        item = upd.get_json()["item"]
        self.assertEqual(item["nome"], "Conta Exemplo Principal")
        self.assertEqual(item["instituicao"], "Banco Exemplo S.A.")
        self.assertEqual(item["tipo"], "carteira")
        self.assertEqual(item["saldo_inicial"], 1000.0)
        self.assertEqual(item["saldo_atual"], 1380.0)
        self.assertEqual(item["observacao"], "Ajustado apos vinculo")
        self.assertEqual(item["total_lancamentos"], 2)

    def test_import_incoming_transfer_direction_and_dedup(self) -> None:
        csv_in = (
            "Data;Historico;Valor (R$);Identificador\n"
            "24/11/2026;Transferencia Recebida Banco Exemplo;768,44;TRF-IN-768\n"
        ).encode("utf-8")

        prev_resp = self.client.post(
            "/api/importar/preview",
            data={
                "conta_id": "2",
                "file": (io.BytesIO(csv_in), "entrada_mp.csv"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(prev_resp.status_code, 200)
        prev = prev_resp.get_json()
        self.assertEqual(prev["total"], 1)
        item = prev["itens"][0]
        self.assertEqual(item["tipo"], "entrada")
        self.assertEqual(item["valor"], 768.44)

        conf = self.client.post(
            "/api/importar/confirmar",
            json={
                "conta_id": 2,
                "itens": [
                    {
                        "data": item["data"],
                        "tipo": "transferencia",
                        "direcao": "entrada",
                        "descricao": item["descricao"],
                        "valor": item["valor"],
                        "esfera": "pf",
                        "conta_id": 1,
                        "conta_destino_id": 2,
                        "import_hash": item["import_hash"],
                    }
                ],
            },
        )
        self.assertEqual(conf.status_code, 201)
        conf_data = conf.get_json()
        self.assertEqual(conf_data["importados"], 1)
        self.assertEqual(len(conf_data["ids"]), 1)
        self.assertEqual(conf_data["meses"], ["2026-11"])

        contas_map = {c["id"]: c["saldo_atual"] for c in self.client.get("/api/contas").get_json()["items"]}
        self.assertEqual(contas_map[1], -768.44)
        self.assertEqual(contas_map[2], 768.44)

        reprev = self.client.post(
            "/api/importar/preview",
            data={
                "conta_id": "2",
                "file": (io.BytesIO(csv_in), "entrada_mp.csv"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(reprev.status_code, 200)
        reprev_data = reprev.get_json()
        self.assertEqual(reprev_data["duplicados"], 1)
        self.assertTrue(reprev_data["itens"][0]["duplicado"])

    def test_lancamentos_edit_move_account_and_bulk_operations(self) -> None:
        csv_data = (
            "Data;Historico;Valor (R$);Identificador\n"
            "05/12/2026;Deposito Teste;1000,00;LOTE-1\n"
            "06/12/2026;Mercado Teste;-200,00;LOTE-2\n"
        ).encode("utf-8")

        prev = self.client.post(
            "/api/importar/preview",
            data={"conta_id": "1", "file": (io.BytesIO(csv_data), "lote.csv")},
            content_type="multipart/form-data",
        ).get_json()

        conf = self.client.post(
            "/api/importar/confirmar",
            json={
                "conta_id": 1,
                "itens": [
                    {
                        "data": it["data"],
                        "tipo": it["tipo"],
                        "descricao": it["descricao"],
                        "valor": it["valor"],
                        "esfera": "pf",
                        "import_hash": it["import_hash"],
                    }
                    for it in prev["itens"]
                ],
            },
        )
        self.assertEqual(conf.status_code, 201)
        id1, id2 = conf.get_json()["ids"]

        # Move o primeiro lancamento da Conta 1 para Conta 2
        move_resp = self.client.put(
            f"/api/lancamentos/{id1}",
            json={
                "data": "2026-12-05",
                "tipo": "entrada",
                "descricao": "Deposito Teste",
                "valor": 1000.0,
                "conta_id": 2,
                "esfera": "pf",
                "status": "confirmado",
            },
        )
        self.assertEqual(move_resp.status_code, 200)
        self.assertEqual(move_resp.get_json()["item"]["import_hash"], "")

        contas_map = {c["id"]: c["saldo_atual"] for c in self.client.get("/api/contas").get_json()["items"]}
        self.assertEqual(contas_map[1], -200.0)
        self.assertEqual(contas_map[2], 1000.0)

        # LOTE-1 saiu da Conta 1 e teve import_hash limpo; LOTE-2 continua bloqueado na Conta 1
        reprev = self.client.post(
            "/api/importar/preview",
            data={"conta_id": "1", "file": (io.BytesIO(csv_data), "lote.csv")},
            content_type="multipart/form-data",
        ).get_json()
        self.assertFalse(reprev["itens"][0]["duplicado"])
        self.assertTrue(reprev["itens"][1]["duplicado"])

        # Cria transferencia Conta 1 -> Conta 2
        trf_resp = self.client.post(
            "/api/lancamentos",
            json={
                "tipo": "transferencia",
                "data": "2026-12-07",
                "descricao": "Transf 1->2",
                "valor": 50.0,
                "conta_id": 1,
                "conta_destino_id": 2,
            },
        )
        self.assertEqual(trf_resp.status_code, 201)
        trf_id = trf_resp.get_json()["item"]["id"]

        # Atualizacao em lote nos dois itens
        lote_upd = self.client.patch(
            "/api/lancamentos/lote",
            json={
                "ids": [id1, id2],
                "conta_id": 2,
                "esfera": "pj_operacional",
                "status": "pendente",
            },
        )
        self.assertEqual(lote_upd.status_code, 200)
        self.assertEqual(lote_upd.get_json()["atualizados"], 2)

        items_map = {it["id"]: it for it in self.client.get("/api/lancamentos").get_json()["items"]}
        for lid in (id1, id2):
            self.assertEqual(items_map[lid]["conta_id"], 2)
            self.assertEqual(items_map[lid]["esfera"], "pj_operacional")
            self.assertEqual(items_map[lid]["status"], "pendente")

        # Tentar mover transferencia para a propria conta destino em lote deve retornar 400
        bad_lote = self.client.patch(
            "/api/lancamentos/lote",
            json={"ids": [trf_id], "conta_id": 2},
        )
        self.assertEqual(bad_lote.status_code, 400)

        # Exclusao em lote restaura os saldos zerados
        lote_del = self.client.post(
            "/api/lancamentos/lote-excluir",
            json={"ids": [id1, id2, trf_id]},
        )
        self.assertEqual(lote_del.status_code, 200)
        self.assertEqual(lote_del.get_json()["removidos"], 3)

        contas_map = {c["id"]: c["saldo_atual"] for c in self.client.get("/api/contas").get_json()["items"]}
        self.assertEqual(contas_map[1], 0.0)
        self.assertEqual(contas_map[2], 0.0)

    def test_import_long_filename_and_rendered_ui_elements(self) -> None:
        long_name = "extrato_" + ("a" * 138) + ".csv"
        self.assertEqual(len(long_name), 150)
        (self.extratos_dir / long_name).write_text(SAMPLE_CSV_US, encoding="utf-8")

        folder_prev = self.client.post(
            "/api/importar/preview",
            json={"conta_id": 1, "filename": long_name},
        )
        self.assertEqual(folder_prev.status_code, 200)
        self.assertEqual(folder_prev.get_json()["arquivo"], long_name)
        self.assertEqual(folder_prev.get_json()["total"], 2)

        upload_prev = self.client.post(
            "/api/importar/preview",
            data={
                "conta_id": "1",
                "file": (io.BytesIO(SAMPLE_CSV_US.encode("utf-8")), long_name),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(upload_prev.status_code, 200)
        self.assertEqual(upload_prev.get_json()["arquivo"], long_name)
        self.assertEqual(upload_prev.get_json()["total"], 2)

        home_resp = self.client.get("/")
        self.assertEqual(home_resp.status_code, 200)
        html = home_resp.get_data(as_text=True)
        for token in (
            "impStepper",
            "impSelectedFileName",
            "impDoneCard",
            "lancBulkBar",
            "contaSaldoReconcileBox",
            "homeStepsBar",
            "themeToggleBtn",
            "data-theme-toggle",
            "theme.js",
            "?v=",
        ):
            self.assertIn(token, html)

        theme_js_resp = self.client.get("/static/theme.js")
        self.assertEqual(theme_js_resp.status_code, 200)
        self.assertIn("pf_theme", theme_js_resp.get_data(as_text=True))

        style_css_resp = self.client.get("/static/style.css")
        self.assertEqual(style_css_resp.status_code, 200)
        self.assertIn('[data-theme="light"]', style_css_resp.get_data(as_text=True))

    def test_ai_privacy_filter_audit_login_password_and_on_demand_exports(self) -> None:
        # 1. sync_exports deve manter SOMENTE resumo_pf.json sem detalhes
        export_files = sorted(p.name for p in self.exports_dir.iterdir() if p.is_file())
        self.assertEqual(export_files, ["resumo_pf.json"])
        resumo = json.loads((self.exports_dir / "resumo_pf.json").read_text(encoding="utf-8"))
        for forbidden_key in ("contas", "metas", "categorias_gastos_mes", "ultimos_lancamentos", "checklist"):
            self.assertNotIn(forbidden_key, resumo)
        self.assertNotIn("ultimos_gastos", resumo["aporte_inicial_pj"])
        self.assertTrue(resumo["privacidade_ia"]["detalhes_ocultos"])

        # 2. Autenticacao com usuario + senha (login + senha)
        pw_secret = "SenhaForte#2026"
        pw_hash = hash_pin(pw_secret)
        protected_cfg = {
            **self.cfg,
            "db_path": self.data_dir / "ai_privacy_pf.sqlite3",
            "app_user": "admin_demo",
            "pin_hash": pw_hash,
            "secret_key": "b" * 64,
        }
        protected_app = create_app(protected_cfg)
        protected_app.testing = True
        c = protected_app.test_client()

        # Sem sessao: detalhes bloqueados, /api/ia/resumo liberado apenas com totais + auditoria
        self.assertEqual(c.get("/api/dashboard").status_code, 401)
        self.assertEqual(c.get("/api/ia/auditoria").status_code, 401)
        self.assertEqual(c.get("/api/exports/download/lancamentos.csv").status_code, 401)

        ia_resp = c.get("/api/ia/resumo")
        self.assertEqual(ia_resp.status_code, 200)
        ia_data = ia_resp.get_json()
        self.assertIn("saldo_total_pf", ia_data)
        self.assertIn("kpis_mes", ia_data)
        self.assertNotIn("contas", ia_data)
        self.assertNotIn("ultimos_lancamentos", ia_data)

        # Login com usuario errado -> 401
        bad_user = c.post("/api/auth/login", json={"usuario": "outro", "senha": pw_secret})
        self.assertEqual(bad_user.status_code, 401)

        # Login com senha errada -> 401
        bad_pw = c.post("/api/auth/login", json={"usuario": "admin_demo", "senha": "errada"})
        self.assertEqual(bad_pw.status_code, 401)

        # Login valido -> 200
        ok = c.post("/api/auth/login", json={"usuario": "admin_demo", "senha": pw_secret})
        self.assertEqual(ok.status_code, 200)
        self.assertEqual(ok.get_json()["auth_mode"], "login_senha")

        # Auditoria deve conter a consulta feita em /api/ia/resumo
        audit_resp = c.get("/api/ia/auditoria")
        self.assertEqual(audit_resp.status_code, 200)
        audit_items = audit_resp.get_json()["items"]
        self.assertGreaterEqual(len(audit_items), 1)

        # Download sob demanda em memoria sem gravar arquivo detalhado em disco
        dl_csv = c.get("/api/exports/download/lancamentos.csv")
        self.assertEqual(dl_csv.status_code, 200)
        self.assertIn("text/csv", dl_csv.content_type)
        dl_json = c.get("/api/exports/download/lancamentos.json")
        self.assertEqual(dl_json.status_code, 200)
        self.assertFalse((self.exports_dir / "lancamentos.csv").exists())
        self.assertFalse((self.exports_dir / "lancamentos.json").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
