"""Parser 100% offline para extratos bancários OFX e CSV."""

from __future__ import annotations

import csv
import hashlib
import io
import re
import unicodedata
from collections import defaultdict
from datetime import date, datetime
from pathlib import Path
from typing import Any

SUPPORTED_EXTENSIONS = {".ofx", ".qfx", ".csv", ".txt"}

_TRANSFER_HINTS = (
    "mesma titularidade",
    "entre contas",
    "transferencia propria",
    "transf entre contas",
    "ted mesma",
    "doc mesma",
    "resgate rdb",
    "aplicacao rdb",
    "caixinha",
    "guardar dinheiro",
    "resgatar dinheiro",
)

_BALANCE_ONLY_DESCRIPTIONS = {
    "saldo anterior",
    "saldo do dia",
    "saldo atual",
    "saldo final",
    "saldo bloqueado",
    "saldo disponivel",
    "s a l d o",
}


class StatementParseError(ValueError):
    """Erro ao interpretar um arquivo de extrato bancário."""


def _decode_bytes(raw_bytes: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw_bytes.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("latin-1", errors="replace")


def _norm_text(text: str) -> str:
    nfd = unicodedata.normalize("NFD", str(text or "").strip().lower())
    without_accents = "".join(ch for ch in nfd if unicodedata.category(ch) != "Mn")
    return re.sub(r"\s+", " ", without_accents).strip()


def _clean_description(raw: str) -> str:
    cleaned = re.sub(r"\s+", " ", str(raw or "")).strip()
    return cleaned[:160]


def _make_import_hash(base_key: str, occ: int) -> str:
    payload = f"{base_key}|{occ}".encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _looks_like_transfer(desc: str) -> bool:
    norm = _norm_text(desc)
    return any(hint in norm for hint in _TRANSFER_HINTS)


def _parse_flexible_date(raw: str) -> str | None:
    text = str(raw or "").strip()
    if not text:
        return None
    # Remove parte de horario se existir (ex: "2026-12-10 14:30:00" ou "10/12/2026 14:30")
    token = re.split(r"[T\s]+", text)[0].strip()

    for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%d/%m/%y", "%d-%m-%y"):
        try:
            return datetime.strptime(token, fmt).date().isoformat()
        except ValueError:
            continue

    m_digits = re.match(r"^(\d{8})", text)
    if m_digits:
        ymd = m_digits.group(1)
        try:
            return date(int(ymd[0:4]), int(ymd[4:6]), int(ymd[6:8])).isoformat()
        except ValueError:
            return None
    return None


def _parse_money(raw: Any) -> float | None:
    if raw is None:
        return None
    text = str(raw).strip()
    if not text or text in {"-", "--", "N/A", "nan"}:
        return None

    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()

    upper = text.upper()
    if upper.endswith("D") or upper.endswith("DB"):
        negative = True
        text = re.sub(r"(DB|D)$", "", text, flags=re.IGNORECASE).strip()
    elif upper.endswith("C") or upper.endswith("CR"):
        text = re.sub(r"(CR|C)$", "", text, flags=re.IGNORECASE).strip()

    text = text.replace("R$", "").replace("BRL", "").replace("\u00a0", "").replace(" ", "")
    if text.startswith("-"):
        negative = True
        text = text[1:]
    elif text.startswith("+"):
        text = text[1:]

    if not text:
        return None

    # Mantem apenas digitos, ponto e virgula
    text = re.sub(r"[^0-9.,]", "", text)
    if not text:
        return None

    if "," in text and "." in text:
        # Decide separador decimal pelo ultimo que aparece
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        parts = text.split(",")
        if len(parts[-1]) == 3 and len(parts[0]) >= 1 and len(parts) > 1:
            # Ex: 1,234 (milhar US sem decimais) vs 10,50 (decimal BR)
            if len(parts[-1]) == 3 and len(parts) == 2 and parts[0] != "0":
                text = text.replace(",", "")
            else:
                text = text.replace(",", ".")
        else:
            text = text.replace(",", ".")
    elif text.count(".") > 1:
        # Ex: 1.234.567 -> separador de milhar
        text = text.replace(".", "")

    try:
        val = float(text)
    except ValueError:
        return None
    if negative:
        val = -val
    return round(val, 2)


def _extract_ofx_tag(block: str, tag: str) -> str:
    # XML completo: <TAG>valor</TAG>
    xml_match = re.search(
        rf"<{tag}>(.*?)</{tag}>",
        block,
        flags=re.IGNORECASE | re.DOTALL,
    )
    if xml_match:
        return re.sub(r"\s+", " ", xml_match.group(1)).strip()

    # SGML v1: <TAG>valor ate quebra de linha ou proxima tag
    sgml_match = re.search(
        rf"<{tag}>([^\r\n<]+)",
        block,
        flags=re.IGNORECASE,
    )
    if sgml_match:
        return re.sub(r"\s+", " ", sgml_match.group(1)).strip()
    return ""


def parse_ofx(raw_bytes: bytes, conta_id: int) -> list[dict[str, Any]]:
    """Extrai lançamentos de um extrato OFX (SGML v1 ou XML v2)."""
    text = _decode_bytes(raw_bytes)
    if "<OFX" not in text.upper() and "<STMTTRN" not in text.upper():
        raise StatementParseError("Arquivo não contém estrutura OFX válida (<OFX>/<STMTTRN>).")

    chunks = re.split(r"<STMTTRN>", text, flags=re.IGNORECASE)[1:]
    if not chunks:
        return []

    seen_occ: dict[str, int] = defaultdict(int)
    items: list[dict[str, Any]] = []

    for raw_chunk in chunks:
        end_idx = re.search(r"</STMTTRN>|</BANKTRANLIST>", raw_chunk, flags=re.IGNORECASE)
        block = raw_chunk[: end_idx.start()] if end_idx else raw_chunk

        dt_raw = _extract_ofx_tag(block, "DTPOSTED") or _extract_ofx_tag(block, "DTUSER")
        data_iso = _parse_flexible_date(dt_raw)
        if not data_iso:
            continue

        amt_raw = _extract_ofx_tag(block, "TRNAMT")
        amount = _parse_money(amt_raw)
        if amount is None or amount == 0.0:
            continue

        trntype = _extract_ofx_tag(block, "TRNTYPE").upper()
        if amount < 0 or trntype in {"DEBIT", "PAYMENT", "FEE", "SRVCHG", "ATM", "POS", "CHECK"} and amount < 0:
            tipo = "saida"
        elif amount < 0:
            tipo = "saida"
        else:
            tipo = "entrada"
        valor = round(abs(amount), 2)

        name = _extract_ofx_tag(block, "NAME")
        memo = _extract_ofx_tag(block, "MEMO")
        if name and memo:
            if _norm_text(name) in _norm_text(memo):
                raw_desc = memo
            elif _norm_text(memo) in _norm_text(name):
                raw_desc = name
            else:
                raw_desc = f"{name} — {memo}"
        else:
            raw_desc = memo or name or trntype or "Lançamento OFX"

        descricao = _clean_description(raw_desc)
        fitid = _extract_ofx_tag(block, "FITID").strip()
        ident = fitid if fitid else _norm_text(descricao)
        base_key = f"ofx|{conta_id}|{data_iso}|{tipo}|{valor:.2f}|{ident}"
        seen_occ[base_key] += 1
        import_hash = _make_import_hash(base_key, seen_occ[base_key])

        items.append(
            {
                "data": data_iso,
                "tipo": tipo,
                "descricao": descricao,
                "valor": valor,
                "esfera": "pf",
                "sugerir_transferencia": _looks_like_transfer(descricao),
                "identificador": fitid,
                "import_hash": import_hash,
            }
        )

    return items


_DATE_HEADERS = {
    "data",
    "date",
    "dt",
    "data lancamento",
    "data movimentacao",
    "data da operacao",
    "data operacao",
    "data transacao",
    "data da transacao",
    "release_date",
    "data_movimento",
}
_DESC_HEADERS = {
    "descricao",
    "historico",
    "lancamento",
    "titulo",
    "title",
    "description",
    "estabelecimento",
    "detalhes",
    "transaction_type",
    "memorando",
    "memo",
    "nome",
}
_AMOUNT_HEADERS = {
    "valor",
    "amount",
    "valor (r$)",
    "valor r$",
    "transaction_net_amount",
    "quantia",
    "montante",
    "total",
}
_CREDIT_HEADERS = {"credito", "entrada", "entradas", "valor credito"}
_DEBIT_HEADERS = {"debito", "saida", "saidas", "valor debito"}
_TYPE_HEADERS = {"tipo", "natureza", "d/c", "dc", "operacao"}
_ID_HEADERS = {"identificador", "id", "fitid", "reference_id", "codigo", "documento", "nsu"}


def _detect_csv_layout(lines: list[str]) -> tuple[str, int | None]:
    best_delim = ";"
    best_header_idx: int | None = None
    best_score = -1

    scan_limit = min(len(lines), 35)
    for idx in range(scan_limit):
        line = lines[idx].strip()
        if not line:
            continue
        for delim in (";", ",", "\t"):
            try:
                cols = next(csv.reader([line], delimiter=delim))
            except Exception:
                continue
            if len(cols) < 2:
                continue
            norms = {_norm_text(c) for c in cols}
            has_date = bool(norms & _DATE_HEADERS) or any("data" in n for n in norms)
            has_val = bool(norms & (_AMOUNT_HEADERS | _CREDIT_HEADERS | _DEBIT_HEADERS)) or any(
                "valor" in n or "amount" in n for n in norms
            )
            has_desc = bool(norms & _DESC_HEADERS) or any(
                k in n for n in norms for k in ("descri", "histor", "titulo", "detail", "lancamento")
            )
            score = (3 if has_date else 0) + (3 if has_val else 0) + (2 if has_desc else 0) + min(len(cols), 5)
            if has_date and has_val and score > best_score:
                best_score = score
                best_delim = delim
                best_header_idx = idx

    if best_header_idx is not None:
        return best_delim, best_header_idx

    # Fallback para CSV sem linha de cabecalho
    for delim in (";", ",", "\t"):
        for line in lines[:10]:
            if not line.strip():
                continue
            cols = next(csv.reader([line], delimiter=delim))
            if len(cols) >= 3 and _parse_flexible_date(cols[0]):
                return delim, None
    return ";", None


def _find_col(headers: list[str], candidates: set[str], substrings: tuple[str, ...] = ()) -> int | None:
    for idx, h in enumerate(headers):
        if h in candidates:
            return idx
    if substrings:
        for idx, h in enumerate(headers):
            if any(sub in h for sub in substrings):
                return idx
    return None


def parse_csv(raw_bytes: bytes, conta_id: int) -> list[dict[str, Any]]:
    """Extrai lançamentos de um extrato CSV bancário com detecção automática de colunas."""
    text = _decode_bytes(raw_bytes)
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if not lines:
        return []

    delim, header_idx = _detect_csv_layout(lines)
    reader = csv.reader(io.StringIO("\n".join(lines)), delimiter=delim)
    rows = list(reader)
    if not rows:
        return []

    if header_idx is not None:
        raw_headers = rows[header_idx]
        headers = [_norm_text(h) for h in raw_headers]
        data_rows = rows[header_idx + 1 :]
        date_col = _find_col(headers, _DATE_HEADERS, ("data", "date"))
        desc_col = _find_col(headers, _DESC_HEADERS, ("descri", "histor", "titulo", "detail", "memo"))
        amt_col = _find_col(headers, _AMOUNT_HEADERS, ("valor", "amount"))
        cred_col = _find_col(headers, _CREDIT_HEADERS)
        deb_col = _find_col(headers, _DEBIT_HEADERS)
        type_col = _find_col(headers, _TYPE_HEADERS)
        id_col = _find_col(headers, _ID_HEADERS, ("fitid", "reference_id"))
        if date_col is None or (amt_col is None and cred_col is None and deb_col is None):
            raise StatementParseError(
                "Não foi possível identificar as colunas de Data e Valor no CSV."
            )
    else:
        data_rows = rows
        date_col = 0
        desc_col = 1
        amt_col = 2
        cred_col = None
        deb_col = None
        type_col = None
        id_col = 3 if len(rows[0]) > 3 else None

    seen_occ: dict[str, int] = defaultdict(int)
    items: list[dict[str, Any]] = []

    for row in data_rows:
        if not row or len(row) <= date_col:
            continue
        data_iso = _parse_flexible_date(row[date_col])
        if not data_iso:
            continue

        raw_desc = row[desc_col] if (desc_col is not None and desc_col < len(row)) else ""
        if not raw_desc and desc_col is None:
            # Tenta compor a partir de colunas textuais
            raw_desc = " ".join(c.strip() for i, c in enumerate(row) if i != date_col and not _parse_money(c))
        descricao = _clean_description(raw_desc) or "Lançamento CSV"

        if _norm_text(descricao) in _BALANCE_ONLY_DESCRIPTIONS:
            continue

        tipo: str | None = None
        valor: float | None = None

        if amt_col is not None and amt_col < len(row):
            parsed = _parse_money(row[amt_col])
            if parsed is not None and parsed != 0.0:
                if type_col is not None and type_col < len(row):
                    t_norm = _norm_text(row[type_col])
                    if t_norm in {"d", "debito", "saida", "deb"}:
                        tipo = "saida"
                    elif t_norm in {"c", "credito", "entrada", "cred"}:
                        tipo = "entrada"
                if tipo is None:
                    tipo = "saida" if parsed < 0 else "entrada"
                valor = round(abs(parsed), 2)
        else:
            cred_val = _parse_money(row[cred_col]) if (cred_col is not None and cred_col < len(row)) else None
            deb_val = _parse_money(row[deb_col]) if (deb_col is not None and deb_col < len(row)) else None
            if cred_val and cred_val != 0.0:
                tipo = "entrada"
                valor = round(abs(cred_val), 2)
            elif deb_val and deb_val != 0.0:
                tipo = "saida"
                valor = round(abs(deb_val), 2)

        if tipo is None or valor is None or valor <= 0.0:
            continue

        ident = row[id_col].strip() if (id_col is not None and id_col < len(row)) else ""
        ident_key = ident if ident else _norm_text(descricao)
        base_key = f"csv|{conta_id}|{data_iso}|{tipo}|{valor:.2f}|{ident_key}"
        seen_occ[base_key] += 1
        import_hash = _make_import_hash(base_key, seen_occ[base_key])

        items.append(
            {
                "data": data_iso,
                "tipo": tipo,
                "descricao": descricao,
                "valor": valor,
                "esfera": "pf",
                "sugerir_transferencia": _looks_like_transfer(descricao),
                "identificador": ident,
                "import_hash": import_hash,
            }
        )

    return items


def parse_statement(filename: str, raw_bytes: bytes, conta_id: int) -> tuple[str, list[dict[str, Any]]]:
    """Identifica OFX ou CSV automaticamente e devolve (formato, itens)."""
    ext = Path(filename or "").suffix.lower()
    head_upper = _decode_bytes(raw_bytes[:2048]).upper()

    if ext in {".ofx", ".qfx"} or "<OFX" in head_upper or "<STMTTRN>" in head_upper:
        return "ofx", parse_ofx(raw_bytes, conta_id)
    if ext in {".csv", ".txt", ""}:
        return "csv", parse_csv(raw_bytes, conta_id)
    raise StatementParseError(f"Formato não suportado ({ext}). Envie arquivo .OFX ou .CSV.")


def list_statement_files(extratos_dir: Path) -> list[dict[str, Any]]:
    """Lista extratos OFX/CSV disponíveis na pasta local segura."""
    if not extratos_dir.is_dir():
        return []
    files: list[dict[str, Any]] = []
    for path in sorted(extratos_dir.iterdir(), key=lambda p: p.stat().st_mtime, reverse=True):
        if not path.is_file():
            continue
        if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
            continue
        stat = path.stat()
        files.append(
            {
                "nome": path.name,
                "extensao": path.suffix.lower(),
                "tamanho_bytes": int(stat.st_size),
                "modificado_em": datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds"),
            }
        )
    return files
