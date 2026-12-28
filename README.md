# Gerenciador Financeiro PF — Template Offline-First

Aplicação web **100% offline** em **Python (Flask + Waitress WSGI) + SQLite**, projetada para controle financeiro pessoal com foco em **privacidade, isolamento de dados e segurança por padrão** — sem CDNs externas, sem telemetria e com trava explícita contra exposição em todas as interfaces de rede (`0.0.0.0` / `::`).

> **Nota:** Este repositório é um **template genérico e sanitizado** (sem dados reais, credenciais, caminhos internos ou IPs privados).

---

## Principais Recursos

- **Offline-first & Zero CDNs:** HTML/CSS/JS puros com tema claro/escuro e Content Security Policy restritiva.
- **Trava de Host Seguro (`app/config.py`):** impede o servidor de subir em `0.0.0.0`, `::`, `[*]` ou host vazio. Aceita apenas `127.0.0.1` ou o IP privado da sua rede local / VPN privada.
- **Autenticação Local Robusta (`app/set_pin.py`):**
  - Hash **PBKDF2-HMAC-SHA256 (600.000 iterações)** gravado apenas no `.env` local.
  - Sessão com cookie `HttpOnly` e `SameSite=Lax`.
  - Proteção **CSRF** por verificação de `Origin`.
  - **Rate limit** de login (5 falhas em 5 minutos → HTTP `429`).
- **Cofre SQLite Isolado:** banco principal e extratos ficam em `PF_DATA_DIR`, separados da pasta do código.
- **Resumo Filtrado para IA (`GET /api/ia/resumo` e `resumo_pf.json`):** expõe apenas KPIs consolidados, ocultando contas individuais, lançamentos, categorias e metas, e registra cada consulta na tabela `auditoria_ia`.
- **Exports Sob Demanda em Memória:** relatórios detalhados CSV/JSON são gerados sob demanda apenas após autenticação (sem gravar planilhas abertas em disco).
- **Importador OFX (SGML/XML) & CSV:** pré-visualização, deduplicação determinística por `import_hash` (SHA-256) e separação entre lançamentos pessoais (`pf`), aporte inicial (`pj_aporte_inicial`), trânsito temporário (`pj_operacional`) e transferências internas.
- **Backup Consistente (`backup_pf.ps1`):** utiliza a API **SQLite Online Backup**, mantendo os 14 snapshots mais recentes por banco.

---

## Estrutura

```text
gerenciador-pf-template/
├── app/
│   ├── config.py          # Leitura de .env e trava de host seguro
│   ├── db.py              # Schema SQLite, migrações, agregações e seeds genéricos
│   ├── importer.py        # Parser OFX/CSV com deduplicação SHA-256
│   ├── server.py          # Servidor Flask + Waitress + auth/CSRF/CSP
│   ├── set_pin.py         # Configuração interativa de usuário, senha/PIN e secret key
│   ├── test_pf_app.py     # Suíte de testes automatizados (unittest)
│   ├── static/            # CSS/JS locais (zero dependências externas)
│   └── templates/         # Interfaces index.html e login.html
├── .env.example           # Modelo de configuração sem segredos
├── .gitignore             # Exclui .env, bancos SQLite, extratos e backups
├── backup_pf.ps1          # Snapshot consistente SQLite (retém 14 últimos)
├── iniciar_gerenciador_pf.ps1
├── requirements.txt
└── LICENSE                # MIT
```

---

## Instalação e Execução

1. **Clonar e instalar dependências:**

```powershell
git clone https://github.com/viniciusfmariano/gerenciador-pf-template.git
cd gerenciador-pf-template
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

2. **Criar arquivo `.env` local a partir do modelo:**

```powershell
Copy-Item .env.example .env
```

3. **Configurar usuário, senha/PIN e chave de sessão (opcional, recomendado):**

```powershell
python app\set_pin.py
```

4. **Iniciar o servidor local:**

```powershell
.\iniciar_gerenciador_pf.ps1
# ou diretamente:
python app\server.py
```

Por padrão o app escuta em `http://127.0.0.1:8150`. Para usar via VPN privada, defina `PF_HOST` no `.env` com o IP privado da sua interface de VPN (nunca `0.0.0.0`).

---

## Backup Consistente & Testes

- **Backup SQLite consistente (Windows PowerShell):**

```powershell
.\backup_pf.ps1
```

- **Executar testes automatizados:**

```powershell
python app\test_pf_app.py
```

---

## Boas Práticas de Segurança

- Nunca versione `.env`, bancos `*.sqlite3`, extratos `.ofx/.csv` ou backups locais.
- Para uso diário com dados reais, armazene `PF_DATA_DIR` em um volume criptografado (ex.: BitLocker / VeraCrypt) e mantenha cópias frias offline criptografadas (`7z -mhe=on`).
- Mantenha este repositório separado de quaisquer arquivos pessoais, finanças reais ou documentos civis.

## Licença

Distribuído sob a licença **MIT** — consulte [LICENSE](LICENSE).
