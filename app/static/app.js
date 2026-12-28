(() => {
  "use strict";

  const state = {
    currentTab: "home",
    selectedMonth: document.body.dataset.currentMonth || new Date().toISOString().slice(0, 7),
    todayIso: document.body.dataset.today || new Date().toISOString().slice(0, 10),
    dashboard: null,
    lancamentos: [],
    contas: [],
    categorias: [],
    metas: [],
    extratosArquivos: [],
    importPreview: null,
    selectedLancIds: new Set(),
    importSource: null,
    lastImportResult: null,
    editingContaMovNet: 0,
    editingContaId: null,
  };

  function esferaPill(esfera) {
    if (esfera === "pj_aporte_inicial") {
      return `<span class="pill pill-amber">PJ · Aporte 4k</span>`;
    }
    if (esfera === "pj_operacional") {
      return `<span class="pill pill-cyan">PJ · Operacional</span>`;
    }
    return `<span class="pill pill-emerald">PF</span>`;
  }

  const brl = new Intl.NumberFormat("pt-BR", {
    style: "currency",
    currency: "BRL",
  });

  function formatMoney(value) {
    return brl.format(Number(value || 0));
  }

  function formatDateBR(isoDate) {
    if (!isoDate) return "--";
    const parts = String(isoDate).split("-");
    if (parts.length !== 3) return isoDate;
    return `${parts[2]}/${parts[1]}/${parts[0]}`;
  }

  function formatTimeBR(isoTimestamp) {
    if (!isoTimestamp) return "--";
    const dt = new Date(isoTimestamp);
    if (Number.isNaN(dt.getTime())) return isoTimestamp;
    return dt.toLocaleString("pt-BR");
  }

  function formatBytes(bytes) {
    const n = Number(bytes || 0);
    if (n < 1024) return `${n} B`;
    if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`;
    return `${(n / (1024 * 1024)).toFixed(2)} MB`;
  }

  function escapeHtml(value) {
    return String(value ?? "")
      .replaceAll("&", "&amp;")
      .replaceAll("<", "&lt;")
      .replaceAll(">", "&gt;")
      .replaceAll('"', "&quot;")
      .replaceAll("'", "&#39;");
  }

  function showToast(message, isError = false) {
    const area = document.getElementById("toastArea");
    const el = document.createElement("div");
    el.className = `toast${isError ? " is-error" : ""}`;
    el.textContent = message;
    area.appendChild(el);
    setTimeout(() => {
      el.remove();
    }, 4200);
  }

  async function api(path, options = {}) {
    const opts = {
      headers: { "Content-Type": "application/json" },
      ...options,
    };
    const res = await fetch(path, opts);
    if (res.status === 401) {
      window.location.href = "/login";
      throw new Error("Autenticação necessária.");
    }
    let payload = {};
    try {
      payload = await res.json();
    } catch {
      payload = {};
    }
    if (!res.ok) {
      throw new Error(payload.erro || `Erro HTTP ${res.status}`);
    }
    return payload;
  }

  function updateGreeting() {
    const hour = new Date().getHours();
    let saudacao = "Bom dia";
    if (hour >= 12 && hour < 18) saudacao = "Boa tarde";
    else if (hour >= 18) saudacao = "Boa noite";

    document.getElementById("greetingTitle").textContent = `${saudacao}! Central Pessoal PF`;
    const nowFormatted = new Date().toLocaleDateString("pt-BR", {
      weekday: "long",
      day: "2-digit",
      month: "long",
      year: "numeric",
    });
    document.getElementById("todaySubtitle").textContent =
      `${nowFormatted} · Finanças 100% offline via Rede Privada`;
  }

  function switchTab(tabName) {
    state.currentTab = tabName;
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((panel) => {
      panel.classList.toggle("active", panel.id === `tab-${tabName}`);
    });
  }

  function populateSelect(selectEl, items, { emptyLabel = null, valueKey = "id", labelFn = (x) => x.nome } = {}) {
    const previous = selectEl.value;
    selectEl.innerHTML = "";
    if (emptyLabel !== null) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = emptyLabel;
      selectEl.appendChild(opt);
    }
    items.forEach((item) => {
      const opt = document.createElement("option");
      opt.value = String(item[valueKey]);
      opt.textContent = labelFn(item);
      selectEl.appendChild(opt);
    });
    if (previous && Array.from(selectEl.options).some((o) => o.value === previous)) {
      selectEl.value = previous;
    }
  }

  function ensureOption(selectEl, value, label) {
    if (value === null || value === undefined || value === "") return;
    const strVal = String(value);
    if (!Array.from(selectEl.options).some((o) => o.value === strVal)) {
      const opt = document.createElement("option");
      opt.value = strVal;
      opt.textContent = label || `ID #${strVal}`;
      selectEl.appendChild(opt);
    }
  }

  function syncFormSelects() {
    const contasAtivasOuPlan = state.contas.filter((c) => c.status !== "arquivada");
    const contasParaSelect = contasAtivasOuPlan.length ? contasAtivasOuPlan : state.contas;

    populateSelect(document.getElementById("lancConta"), contasParaSelect);
    populateSelect(document.getElementById("lancContaDestino"), contasParaSelect);
    populateSelect(document.getElementById("qLancConta"), contasParaSelect);
    populateSelect(document.getElementById("qLancContaDestino"), contasParaSelect);
    populateSelect(document.getElementById("impConta"), contasParaSelect, {
      emptyLabel: "— Selecione a conta bancária —",
    });
    populateSelect(document.getElementById("bulkLancConta"), contasParaSelect, {
      emptyLabel: "Manter conta",
    });

    populateSelect(document.getElementById("filterConta"), state.contas, { emptyLabel: "Todas as contas" });
    populateSelect(document.getElementById("filterCategoria"), state.categorias, { emptyLabel: "Todas as categorias" });

    syncLancTypeUI("lanc");
    syncLancTypeUI("qLanc");
    if (state.importPreview) {
      renderImportPreview();
    }
    updateImportStepper();
  }

  function updateLancEsferaHint(prefix) {
    const tipo = document.getElementById(`${prefix}Tipo`).value;
    const esferaSelect = document.getElementById(`${prefix}Esfera`);
    const hintEl = document.getElementById(`${prefix}EsferaHint`);
    if (!esferaSelect) return;

    const aporteOpt = Array.from(esferaSelect.options).find((o) => o.value === "pj_aporte_inicial");
    if (aporteOpt) {
      aporteOpt.textContent = tipo === "entrada"
        ? "PJ — Estorno Aporte Inicial"
        : "PJ — Aporte Inicial (R$ 4k)";
    }

    if (!hintEl) return;
    if (tipo === "entrada" && esferaSelect.value === "pj_aporte_inicial") {
      hintEl.textContent =
        "Atenção: uma Entrada marcada como 'PJ — Estorno Aporte Inicial' abate o gasto do bloco Aporte Inicial PJ. Se for dinheiro pessoal ou transferência entre contas próprias, use 'PF — Pessoal' ou o tipo 'Transferência'.";
      hintEl.classList.remove("hidden");
    } else {
      hintEl.textContent = "";
      hintEl.classList.add("hidden");
    }
  }

  function syncLancDestinoDiferente(prefix) {
    const origSelect = document.getElementById(`${prefix}Conta`);
    const destSelect = document.getElementById(`${prefix}ContaDestino`);
    if (!origSelect || !destSelect) return;
    if (destSelect.value && destSelect.value !== origSelect.value) return;
    const alt = Array.from(destSelect.options).find((o) => o.value && o.value !== origSelect.value);
    if (alt) {
      destSelect.value = alt.value;
    }
  }

  function syncLancTypeUI(prefix) {
    const tipo = document.getElementById(`${prefix}Tipo`).value;
    const destGroup = document.getElementById(`${prefix}ContaDestinoGroup`);
    const catGroup = document.getElementById(`${prefix}CategoriaGroup`);
    const esferaGroup = document.getElementById(`${prefix}EsferaGroup`);
    const esferaSelect = document.getElementById(`${prefix}Esfera`);
    const origLabel = document.getElementById(`${prefix}ContaOrigemLabel`);
    const catSelect = document.getElementById(`${prefix}Categoria`);

    if (tipo === "transferencia") {
      destGroup.classList.remove("hidden");
      catGroup.classList.add("hidden");
      if (esferaGroup) esferaGroup.classList.add("hidden");
      if (esferaSelect) esferaSelect.value = "pf";
      origLabel.textContent = "Conta Origem";
      syncLancDestinoDiferente(prefix);
    } else {
      destGroup.classList.add("hidden");
      catGroup.classList.remove("hidden");
      if (esferaGroup) esferaGroup.classList.remove("hidden");
      origLabel.textContent = "Conta";
      const filtradas = state.categorias.filter((c) => c.ativa && c.tipo === tipo);
      populateSelect(catSelect, filtradas, { emptyLabel: "Sem categoria" });
    }
    updateLancEsferaHint(prefix);
  }

  function renderFluxoChart(fluxo) {
    const container = document.getElementById("fluxoChartContainer");
    if (!fluxo || !fluxo.length) {
      container.innerHTML = `<div class="empty-state">Sem dados para exibir.</div>`;
      return;
    }

    const maxVal = Math.max(
      100,
      ...fluxo.map((item) => Math.max(item.entradas || 0, item.saidas || 0))
    );

    const width = 520;
    const height = 210;
    const padLeft = 18;
    const padRight = 12;
    const padTop = 16;
    const padBottom = 34;
    const plotW = width - padLeft - padRight;
    const plotH = height - padTop - padBottom;
    const slotW = plotW / fluxo.length;
    const barW = Math.min(22, slotW * 0.28);

    const gridLines = [0, 0.5, 1]
      .map((ratio) => {
        const y = padTop + plotH * (1 - ratio);
        return `<line x1="${padLeft}" y1="${y.toFixed(1)}" x2="${width - padRight}" y2="${y.toFixed(1)}" stroke="var(--border)" stroke-dasharray="3 3" />`;
      })
      .join("");

    const bars = fluxo
      .map((item, idx) => {
        const cx = padLeft + slotW * idx + slotW / 2;
        const hEnt = (item.entradas / maxVal) * plotH;
        const hSai = (item.saidas / maxVal) * plotH;
        const yEnt = padTop + plotH - hEnt;
        const ySai = padTop + plotH - hSai;
        const label = item.mes.slice(5) + "/" + item.mes.slice(2, 4);
        return `
          <g>
            <rect x="${(cx - barW - 2).toFixed(1)}" y="${yEnt.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(2, hEnt).toFixed(1)}" rx="4" fill="var(--emerald)">
              <title>Entradas ${escapeHtml(item.mes)}: ${escapeHtml(formatMoney(item.entradas))}</title>
            </rect>
            <rect x="${(cx + 2).toFixed(1)}" y="${ySai.toFixed(1)}" width="${barW.toFixed(1)}" height="${Math.max(2, hSai).toFixed(1)}" rx="4" fill="var(--rose)">
              <title>Saídas ${escapeHtml(item.mes)}: ${escapeHtml(formatMoney(item.saidas))}</title>
            </rect>
            <text x="${cx.toFixed(1)}" y="${height - 10}" text-anchor="middle" fill="var(--text-muted)" font-size="11">${escapeHtml(label)}</text>
          </g>
        `;
      })
      .join("");

    container.innerHTML = `
      <svg viewBox="0 0 ${width} ${height}" width="100%" height="210" role="img" aria-label="Fluxo mensal dos últimos 6 meses">
        ${gridLines}
        ${bars}
      </svg>
    `;
  }

  function renderCategoriasChart(items) {
    const container = document.getElementById("categoriasChartContainer");
    const total = (items || []).reduce((acc, item) => acc + Number(item.valor_gasto || 0), 0);
    document.getElementById("totalGastosCatBadge").textContent = formatMoney(total);

    if (!items || !items.length) {
      container.innerHTML = `<div class="empty-state">Nenhuma saída ou orçamento cadastrado neste mês.</div>`;
      return;
    }

    const topItems = items.slice(0, 6);
    const maxGasto = Math.max(1, ...topItems.map((i) => Math.max(i.valor_gasto, i.orcamento_mensal || 0)));

    const rowsHtml = topItems
      .map((item) => {
        const pctBase = Math.min(100, (item.valor_gasto / maxGasto) * 100);
        const orcText = item.orcamento_mensal > 0
          ? ` / meta ${formatMoney(item.orcamento_mensal)} (${item.percentual_orcamento}%)`
          : "";
        return `
          <div class="cat-bar-row">
            <div class="cat-bar-top">
              <span><span class="dot" style="background:${escapeHtml(item.cor)}"></span> ${escapeHtml(item.nome)}</span>
              <strong>${escapeHtml(formatMoney(item.valor_gasto))}<span class="muted">${escapeHtml(orcText)}</span></strong>
            </div>
            <div class="progress-track">
              <div class="progress-fill" style="width:${pctBase.toFixed(1)}%;background:${escapeHtml(item.cor)}"></div>
            </div>
          </div>
        `;
      })
      .join("");

    container.innerHTML = `<div class="cat-bars">${rowsHtml}</div>`;
  }

  function renderHome(summary) {
    const kpis = summary.kpis_mes;
    document.getElementById("kpiSaldoTotal").textContent = formatMoney(summary.saldo_total_pf);
    const ativasCount = summary.contas.filter((c) => c.status === "ativa").length;
    document.getElementById("kpiContasResumo").textContent = `${ativasCount} contas ativas · ${summary.contas.length} cadastradas`;

    document.getElementById("kpiEntradasMes").textContent = formatMoney(kpis.entradas);
    document.getElementById("kpiEntradasPend").textContent = kpis.entradas_pendentes > 0
      ? `+ ${formatMoney(kpis.entradas_pendentes)} pendentes`
      : "Confirmadas no período";

    document.getElementById("kpiSaidasMes").textContent = formatMoney(kpis.saidas);
    const saidasSub = [];
    if (kpis.saidas_pendentes > 0) saidasSub.push(`+ ${formatMoney(kpis.saidas_pendentes)} pendentes`);
    if (kpis.saidas_pj_mes > 0) saidasSub.push(`PJ fora do PF: ${formatMoney(kpis.saidas_pj_mes)}`);
    document.getElementById("kpiSaidasPend").textContent = saidasSub.length
      ? saidasSub.join(" · ")
      : "Confirmadas no período";

    const balEl = document.getElementById("kpiBalancoMes");
    balEl.textContent = formatMoney(kpis.balanco);
    balEl.style.color = kpis.balanco >= 0 ? "var(--emerald-text)" : "var(--rose-text)";
    document.getElementById("kpiPendentesResumo").textContent =
      `${kpis.qtd_pendentes} lançamento(s) PF pendente(s) no mês`;

    // Card Aporte Inicial PJ (R$ 4.000)
    const aporte = summary.aporte_inicial_pj || {
      orcamento_aprovado: 4000,
      gasto_confirmado: 0,
      gasto_pendente: 0,
      restante: 4000,
      percentual_usado: 0,
      qtd_itens: 0,
      ultimos_gastos: [],
    };
    document.getElementById("aportePjOrcamento").textContent = formatMoney(aporte.orcamento_aprovado);
    document.getElementById("aportePjGasto").textContent = formatMoney(aporte.gasto_confirmado);
    document.getElementById("aportePjPendNote").textContent = aporte.gasto_pendente > 0
      ? `+ ${formatMoney(aporte.gasto_pendente)} pendente`
      : "";
    const restEl = document.getElementById("aportePjRestante");
    restEl.textContent = formatMoney(aporte.restante);
    restEl.className = aporte.restante >= 0 ? "val-entrada" : "val-saida";

    const barEl = document.getElementById("aportePjBar");
    barEl.style.width = `${aporte.percentual_usado}%`;
    barEl.style.background = aporte.restante < 0 ? "var(--rose)" : "var(--amber)";
    document.getElementById("aportePjPctLabel").textContent = `${aporte.percentual_usado}% utilizado`;
    document.getElementById("aportePjCountLabel").textContent = `${aporte.qtd_itens} lançamento(s)`;

    const aporteLista = document.getElementById("aportePjLista");
    const aporteHint = document.getElementById("aportePjHint");
    if (aporteHint) {
      if (aporte.gasto_confirmado < 0) {
        aporteHint.textContent =
          "Aviso: existem entradas classificadas como 'PJ — Aporte Inicial', o que reduz ou negativa o gasto líquido. Se foi transferência ou dinheiro pessoal, clique em Editar no lançamento abaixo.";
        aporteHint.classList.remove("hidden");
      } else {
        aporteHint.textContent = "";
        aporteHint.classList.add("hidden");
      }
    }

    const gastosPj = aporte.ultimos_gastos || [];
    aporteLista.innerHTML = gastosPj.length
      ? gastosPj
          .slice(0, 5)
          .map((g) => `
            <div class="mini-row">
              <div>
                <strong>${escapeHtml(g.descricao)}</strong>
                <div class="muted">${escapeHtml(formatDateBR(g.data))} · ${escapeHtml(g.conta_nome)}${g.status === "pendente" ? " · Pendente" : ""}</div>
              </div>
              <div class="mini-row-actions">
                <span class="${g.tipo === "entrada" ? "val-entrada" : "val-saida"}">${g.tipo === "entrada" ? "+" : "-"} ${escapeHtml(formatMoney(g.valor))}</span>
                <button type="button" class="btn btn-ghost btn-sm" data-home-lanc-edit="${g.id}">Editar</button>
              </div>
            </div>
          `)
          .join("")
      : `<div class="empty-state">Nenhum gasto inicial PJ lançado ainda. Use "+ Lançar Gasto Inicial PJ" ou importe seu extrato.</div>`;

    // Foco hoje
    const rot = summary.rotina_hoje;
    document.getElementById("hojeDiaBadge").textContent = rot.dia_semana;
    document.getElementById("hojeFocoTexto").textContent = rot.foco_hoje;
    const semanaUl = document.getElementById("semanaLista");
    semanaUl.innerHTML = rot.semana
      .map((item) => {
        const isToday = item.dia === rot.dia_semana;
        return `
          <li class="${isToday ? "is-today" : ""}">
            <span class="week-day-tag">${escapeHtml(item.curto)}</span>
            <span>${escapeHtml(item.foco)}</span>
          </li>
        `;
      })
      .join("");

    // Checklist
    const checks = summary.checklist || [];
    const doneCount = checks.filter((c) => c.concluido).length;
    document.getElementById("checklistCounter").textContent = `${doneCount}/${checks.length} concluídas`;
    const checkUl = document.getElementById("checklistHomeList");
    if (!checks.length) {
      checkUl.innerHTML = `<li class="empty-state">Nenhuma tarefa rápida cadastrada.</li>`;
    } else {
      checkUl.innerHTML = checks
        .map((item) => `
          <li class="checklist-item${item.concluido ? " is-done" : ""}">
            <label>
              <input type="checkbox" data-check-toggle="${item.id}" ${item.concluido ? "checked" : ""}>
              <span class="check-title">${escapeHtml(item.titulo)}</span>
            </label>
            <span class="pill pill-slate">${escapeHtml(item.grupo)}</span>
            <button type="button" class="btn btn-ghost btn-sm" data-check-del="${item.id}" title="Remover">✕</button>
          </li>
        `)
        .join("");
    }

    renderFluxoChart(summary.fluxo_6_meses);
    renderCategoriasChart(summary.categorias_gastos_mes);

    // Home contas
    const contasDiv = document.getElementById("homeContasLista");
    contasDiv.innerHTML = summary.contas
      .slice(0, 5)
      .map((c) => `
        <div class="mini-row">
          <div>
            <strong>${escapeHtml(c.nome)}</strong>
            <div class="muted">${escapeHtml(c.instituicao)} · ${escapeHtml(c.status)} · ${c.total_lancamentos} mov.</div>
          </div>
          <div class="mini-row-actions">
            <strong>${escapeHtml(formatMoney(c.saldo_atual))}</strong>
            <button type="button" class="btn btn-ghost btn-sm" data-home-conta-lancs="${c.id}" title="Ver movimentações">Mov.</button>
            <button type="button" class="btn btn-ghost btn-sm" data-home-conta-edit="${c.id}">Editar</button>
          </div>
        </div>
      `)
      .join("") || `<div class="empty-state">Nenhuma conta cadastrada.</div>`;

    // Home metas
    const metasDiv = document.getElementById("homeMetasLista");
    const metasAtivas = summary.metas.filter((m) => m.status !== "concluida").slice(0, 4);
    metasDiv.innerHTML = metasAtivas
      .map((m) => `
        <div class="mini-row">
          <div style="flex:1;min-width:0;">
            <strong>${escapeHtml(m.titulo)}</strong>
            <div class="muted">${escapeHtml(m.fase)} · ${escapeHtml(formatMoney(m.valor_atual))} / ${escapeHtml(formatMoney(m.valor_alvo))}</div>
            <div class="progress-track" style="margin-top:6px;">
              <div class="progress-fill" style="width:${m.progresso_pct}%"></div>
            </div>
          </div>
          <span class="pill pill-emerald">${m.progresso_pct}%</span>
        </div>
      `)
      .join("") || `<div class="empty-state">Sem metas pendentes.</div>`;

    const stepContasMeta = document.getElementById("stepContasMeta");
    const stepLancMeta = document.getElementById("stepLancMeta");
    const stepMetasMeta = document.getElementById("stepMetasMeta");
    if (stepContasMeta) {
      stepContasMeta.textContent = `${ativasCount} ativa(s) · ${formatMoney(summary.saldo_total_pf)}`;
    }
    if (stepLancMeta) {
      stepLancMeta.textContent = `${summary.total_lancamentos || 0} registro(s) · ${kpis.qtd_pendentes} pend.`;
    }
    if (stepMetasMeta) {
      const metasEmAndamento = summary.metas.filter((m) => m.status === "em_andamento").length;
      stepMetasMeta.textContent = `${metasEmAndamento} em andamento`;
    }

    // Últimos lançamentos
    const ultDiv = document.getElementById("homeUltimosLancamentos");
    const recents = summary.ultimos_lancamentos || [];
    if (!recents.length) {
      ultDiv.innerHTML = `<div class="empty-state">Nenhum lançamento registrado em ${escapeHtml(summary.mes_referencia)}. Use "+ Novo Lançamento" para começar.</div>`;
    } else {
      ultDiv.innerHTML = recents
        .map((l) => {
          const valClass = l.tipo === "entrada" ? "val-entrada" : l.tipo === "saida" ? "val-saida" : "val-transf";
          const sinal = l.tipo === "entrada" ? "+" : l.tipo === "saida" ? "-" : "⇄";
          return `
            <div class="mini-row" style="margin-bottom:8px;">
              <div>
                <strong>${escapeHtml(l.descricao)}</strong> ${l.esfera && l.esfera !== "pf" ? esferaPill(l.esfera) : ""}
                <div class="muted">${escapeHtml(formatDateBR(l.data))} · ${escapeHtml(l.conta_nome)}${l.categoria_nome ? ` · ${escapeHtml(l.categoria_nome)}` : ""}</div>
              </div>
              <div class="mini-row-actions">
                <span class="${valClass}">${sinal} ${escapeHtml(formatMoney(l.valor))}</span>
                <button type="button" class="btn btn-ghost btn-sm" data-home-lanc-edit="${l.id}">Editar</button>
              </div>
            </div>
          `;
        })
        .join("");
    }
  }

  function updateLancBulkUI() {
    const validIds = new Set(state.lancamentos.map((l) => String(l.id)));
    Array.from(state.selectedLancIds).forEach((id) => {
      if (!validIds.has(id)) state.selectedLancIds.delete(id);
    });
    const selectedCount = state.selectedLancIds.size;
    const totalCount = state.lancamentos.length;
    const bulkBar = document.getElementById("lancBulkBar");
    const countLabel = document.getElementById("lancBulkCount");
    const toggleAll = document.getElementById("lancToggleAll");

    if (countLabel) {
      countLabel.textContent = `${selectedCount} selecionado(s)`;
    }
    if (bulkBar) {
      bulkBar.classList.toggle("hidden", selectedCount === 0);
    }
    if (toggleAll) {
      toggleAll.checked = totalCount > 0 && selectedCount === totalCount;
      toggleAll.indeterminate = selectedCount > 0 && selectedCount < totalCount;
    }
  }

  function renderLancamentosTable() {
    const tbody = document.getElementById("lancTableBody");
    document.getElementById("lancCountLabel").textContent = `${state.lancamentos.length} registro(s)`;
    if (!state.lancamentos.length) {
      const mesMode = document.getElementById("filterMesMode").value;
      const totalGeral = state.dashboard?.total_lancamentos || 0;
      const hintBtn = mesMode === "selected" && totalGeral > 0
        ? `<div style="margin-top:8px;"><button type="button" class="btn btn-secondary btn-sm" id="lancShowAllMonthsBtn">Mostrar todos os meses (${totalGeral})</button></div>`
        : "";
      tbody.innerHTML = `<tr><td colspan="10"><div class="empty-state">Nenhum lançamento encontrado para os filtros aplicados.${hintBtn}</div></td></tr>`;
      updateLancBulkUI();
      return;
    }

    tbody.innerHTML = state.lancamentos
      .map((l) => {
        const isChecked = state.selectedLancIds.has(String(l.id));
        const tipoPill = l.tipo === "entrada"
          ? `<span class="pill pill-emerald">Entrada</span>`
          : l.tipo === "saida"
          ? `<span class="pill pill-rose">Saída</span>`
          : `<span class="pill pill-blue">Transferência</span>`;

        const contaTexto = l.tipo === "transferencia"
          ? `${escapeHtml(l.conta_nome)} → ${escapeHtml(l.conta_destino_nome || "--")}`
          : escapeHtml(l.conta_nome);

        const catTexto = l.categoria_nome
          ? `<span class="pill pill-slate"><span class="dot" style="background:${escapeHtml(l.categoria_cor || "#94a3b8")}"></span>${escapeHtml(l.categoria_nome)}</span>`
          : `<span class="muted">--</span>`;

        const statusBtn = l.status === "confirmado"
          ? `<button type="button" class="pill pill-emerald" data-lanc-toggle="${l.id}" data-next-status="pendente" title="Clique para marcar pendente">Confirmado</button>`
          : `<button type="button" class="pill pill-amber" data-lanc-toggle="${l.id}" data-next-status="confirmado" title="Clique para confirmar">Pendente</button>`;

        const valClass = l.tipo === "entrada" ? "val-entrada" : l.tipo === "saida" ? "val-saida" : "val-transf";

        return `
          <tr>
            <td><input type="checkbox" data-lanc-select="${l.id}" ${isChecked ? "checked" : ""}></td>
            <td>${escapeHtml(formatDateBR(l.data))}</td>
            <td>${tipoPill}</td>
            <td>
              <strong>${escapeHtml(l.descricao)}</strong>
              ${l.recorrente ? `<span class="pill pill-slate">Recorrente</span>` : ""}
              ${l.observacao ? `<div class="muted">${escapeHtml(l.observacao)}</div>` : ""}
            </td>
            <td>${contaTexto}</td>
            <td>${esferaPill(l.esfera)}</td>
            <td>${catTexto}</td>
            <td>${statusBtn}</td>
            <td class="text-right ${valClass}">${escapeHtml(formatMoney(l.valor))}</td>
            <td class="text-right">
              <button type="button" class="btn btn-ghost btn-sm" data-lanc-edit="${l.id}">Editar</button>
              <button type="button" class="btn btn-danger btn-sm" data-lanc-del="${l.id}">Excluir</button>
            </td>
          </tr>
        `;
      })
      .join("");
    updateLancBulkUI();
  }

  function renderContas() {
    const grid = document.getElementById("contasCardsGrid");
    if (!state.contas.length) {
      grid.innerHTML = `<div class="empty-state">Nenhuma conta cadastrada.</div>`;
      return;
    }

    grid.innerHTML = state.contas
      .map((c) => {
        const statusPill = c.status === "ativa"
          ? `<span class="pill pill-emerald">Ativa</span>`
          : c.status === "planejada"
          ? `<span class="pill pill-blue">Planejada</span>`
          : `<span class="pill pill-slate">Arquivada</span>`;
        return `
          <article class="card">
            <div class="card-header">
              <div>
                <strong>${escapeHtml(c.nome)}</strong>
                <div class="muted">${escapeHtml(c.instituicao)} · ${escapeHtml(c.tipo)}</div>
              </div>
              ${statusPill}
            </div>
            <div class="kpi-value" style="font-size:22px;">${escapeHtml(formatMoney(c.saldo_atual))}</div>
            <div class="muted">Saldo inicial: ${escapeHtml(formatMoney(c.saldo_inicial))} · ${c.total_lancamentos} mov.</div>
            ${c.observacao ? `<p class="muted" style="margin-top:8px;">${escapeHtml(c.observacao)}</p>` : ""}
            <div class="form-actions-end" style="margin-top:12px;">
              <button type="button" class="btn btn-secondary btn-sm" data-conta-lancs="${c.id}">Movimentações (${c.total_lancamentos})</button>
              <button type="button" class="btn btn-ghost btn-sm" data-conta-edit="${c.id}">Editar</button>
              <button type="button" class="btn btn-danger btn-sm" data-conta-del="${c.id}">Excluir</button>
            </div>
          </article>
        `;
      })
      .join("");
  }

  function renderCategorias() {
    const saidas = state.categorias.filter((c) => c.tipo === "saida");
    const entradas = state.categorias.filter((c) => c.tipo === "entrada");

    const buildList = (list) => {
      if (!list.length) return `<div class="empty-state">Nenhuma categoria.</div>`;
      return list
        .map((c) => {
          const pct = Math.min(100, c.percentual_orcamento || 0);
          let fillColor = c.cor;
          if (c.orcamento_mensal > 0 && c.percentual_orcamento >= 100) fillColor = "var(--rose)";
          else if (c.orcamento_mensal > 0 && c.percentual_orcamento >= 80) fillColor = "var(--amber)";

          return `
            <div class="cat-row">
              <div class="cat-row-top">
                <div class="cat-name-wrap">
                  <span class="dot" style="background:${escapeHtml(c.cor)}"></span>
                  <span>${escapeHtml(c.nome)}</span>
                  ${c.ativa ? "" : `<span class="pill pill-slate">Inativa</span>`}
                </div>
                <div>
                  <button type="button" class="btn btn-ghost btn-sm" data-cat-edit="${c.id}">Editar</button>
                  <button type="button" class="btn btn-danger btn-sm" data-cat-del="${c.id}">Excluir</button>
                </div>
              </div>
              <div class="muted">
                Realizado no mês: <strong>${escapeHtml(formatMoney(c.realizado_mes))}</strong>
                ${c.orcamento_mensal > 0 ? ` · Orçamento: ${escapeHtml(formatMoney(c.orcamento_mensal))} (${c.percentual_orcamento}%)` : " · Sem orçamento definido"}
              </div>
              ${c.orcamento_mensal > 0 ? `
                <div class="progress-track">
                  <div class="progress-fill" style="width:${pct}%;background:${escapeHtml(fillColor)}"></div>
                </div>
              ` : ""}
            </div>
          `;
        })
        .join("");
    };

    document.getElementById("catSaidasList").innerHTML = buildList(saidas);
    document.getElementById("catEntradasList").innerHTML = buildList(entradas);
  }

  function renderMetas() {
    const container = document.getElementById("metasGroupedContainer");
    if (!state.metas.length) {
      container.innerHTML = `<div class="empty-state">Nenhuma meta cadastrada.</div>`;
      return;
    }

    const groups = new Map();
    state.metas.forEach((m) => {
      const key = m.fase || "Outras";
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(m);
    });

    let html = "";
    groups.forEach((items, fase) => {
      const cardsHtml = items
        .map((m) => {
          const prioPill = m.prioridade === "alta"
            ? `<span class="pill pill-rose">Alta</span>`
            : m.prioridade === "media"
            ? `<span class="pill pill-amber">Média</span>`
            : `<span class="pill pill-slate">Baixa</span>`;
          const statusPill = m.status === "concluida"
            ? `<span class="pill pill-emerald">Concluída</span>`
            : m.status === "pausada"
            ? `<span class="pill pill-slate">Pausada</span>`
            : `<span class="pill pill-blue">Em andamento</span>`;

          return `
            <article class="card meta-card">
              <div class="card-header" style="margin-bottom:4px;">
                <strong>${escapeHtml(m.titulo)}</strong>
                <div style="display:flex;gap:6px;">${prioPill}${statusPill}</div>
              </div>
              <div class="muted">
                ${escapeHtml(formatMoney(m.valor_atual))} / ${escapeHtml(formatMoney(m.valor_alvo))} (${m.progresso_pct}%)
                ${m.prazo ? ` · Prazo: ${escapeHtml(formatDateBR(m.prazo))}` : ""}
              </div>
              <div class="progress-track">
                <div class="progress-fill" style="width:${m.progresso_pct}%"></div>
              </div>
              ${m.observacao ? `<div class="muted">${escapeHtml(m.observacao)}</div>` : ""}
              <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;flex-wrap:wrap;margin-top:4px;">
                <div class="aporte-box">
                  <input type="number" step="0.01" placeholder="Aporte R$" data-aporte-input="${m.id}">
                  <button type="button" class="btn btn-secondary btn-sm" data-meta-aporte="${m.id}">+ Aportar</button>
                </div>
                <div>
                  <button type="button" class="btn btn-ghost btn-sm" data-meta-edit="${m.id}">Editar</button>
                  <button type="button" class="btn btn-danger btn-sm" data-meta-del="${m.id}">Excluir</button>
                </div>
              </div>
            </article>
          `;
        })
        .join("");

      html += `
        <section>
          <h3 class="meta-phase-title">${escapeHtml(fase)}</h3>
          <div class="cards-grid">${cardsHtml}</div>
        </section>
      `;
    });

    container.innerHTML = html;
  }

  function renderExports(exportsInfo, iaAuditoria = []) {
    if (!exportsInfo) return;
    const formattedTime = formatTimeBR(exportsInfo.last_export_at);
    document.getElementById("sidebarExportTime").textContent = formattedTime;
    document.getElementById("expLastSync").textContent = formattedTime;
    document.getElementById("expDataDir").textContent = exportsInfo.data_dir;
    document.getElementById("expDbPath").textContent = exportsInfo.db_path;
    document.getElementById("expDir").textContent = exportsInfo.exports_dir;
    if (exportsInfo.extratos_dir) {
      document.getElementById("expExtratosDir").textContent = exportsInfo.extratos_dir;
    }

    const tbody = document.getElementById("exportsTableBody");
    const files = exportsInfo.arquivos || [];
    if (!files.length) {
      tbody.innerHTML = `<tr><td colspan="4"><div class="empty-state">Nenhum export encontrado ainda.</div></td></tr>`;
    } else {
      tbody.innerHTML = files
        .map((f) => {
          const isDiskAi = f.modo === "disco_ia";
          const sizeCell = isDiskAi
            ? `${escapeHtml(formatBytes(f.tamanho_bytes))} · <span class="pill pill-emerald">Resumo IA</span>`
            : `<span class="pill pill-amber">Sob demanda (login)</span>`;
          const dateCell = isDiskAi ? escapeHtml(formatTimeBR(f.modificado_em)) : "Gerado em memória";
          return `
            <tr>
              <td><code>${escapeHtml(f.nome)}</code></td>
              <td>${sizeCell}</td>
              <td>${dateCell}</td>
              <td class="text-right">
                <a class="btn btn-secondary btn-sm" href="/api/exports/download/${encodeURIComponent(f.nome)}">Baixar</a>
              </td>
            </tr>
          `;
        })
        .join("");
    }

    const auditBody = document.getElementById("iaAuditTableBody");
    if (auditBody) {
      if (!iaAuditoria.length) {
        auditBody.innerHTML = `<tr><td colspan="4"><div class="empty-state">Nenhuma consulta da IA registrada ainda.</div></td></tr>`;
      } else {
        auditBody.innerHTML = iaAuditoria
          .map((a) => `
            <tr>
              <td>${escapeHtml(formatTimeBR(a.consultado_em))}</td>
              <td><code>${escapeHtml(a.origem_ip)}</code></td>
              <td>${escapeHtml(a.mes_referencia || "--")}</td>
              <td class="muted">${escapeHtml(a.campos_retornados || "")}</td>
            </tr>
          `)
          .join("");
      }
    }
  }

  async function loadLancamentos() {
    const params = new URLSearchParams();
    const mesMode = document.getElementById("filterMesMode").value;
    if (mesMode === "selected" && state.selectedMonth) {
      params.set("mes", state.selectedMonth);
    }
    const tipo = document.getElementById("filterTipo").value;
    const contaId = document.getElementById("filterConta").value;
    const catId = document.getElementById("filterCategoria").value;
    const esfera = document.getElementById("filterEsfera").value;
    const status = document.getElementById("filterStatus").value;
    const busca = document.getElementById("filterBusca").value.trim();

    if (tipo) params.set("tipo", tipo);
    if (contaId) params.set("conta_id", contaId);
    if (catId) params.set("categoria_id", catId);
    if (esfera) params.set("esfera", esfera);
    if (status) params.set("status", status);
    if (busca) params.set("busca", busca);

    const qs = params.toString();
    const data = await api(`/api/lancamentos${qs ? `?${qs}` : ""}`);
    state.lancamentos = data.items || [];
    renderLancamentosTable();
  }

  async function loadExtratosPasta() {
    const data = await api("/api/importar/arquivos");
    state.extratosArquivos = data.arquivos || [];
    const select = document.getElementById("impPastaSelect");
    select.innerHTML = "";
    const stepImportarMeta = document.getElementById("stepImportarMeta");
    if (!state.extratosArquivos.length) {
      const opt = document.createElement("option");
      opt.value = "";
      opt.textContent = "Nenhum .OFX/.CSV na pasta ainda";
      select.appendChild(opt);
      select.title = "";
      if (stepImportarMeta) stepImportarMeta.textContent = "OFX / CSV offline";
      updateImportStepper();
      return;
    }
    state.extratosArquivos.forEach((f) => {
      const opt = document.createElement("option");
      opt.value = f.nome;
      opt.textContent = `${f.nome} (${formatBytes(f.tamanho_bytes)})`;
      select.appendChild(opt);
    });
    select.title = select.options[select.selectedIndex]?.textContent || "";
    if (stepImportarMeta) {
      stepImportarMeta.textContent = `${state.extratosArquivos.length} arquivo(s) na pasta`;
    }
    updateImportStepper();
  }

  function updateImportStepper() {
    const stepper = document.getElementById("impStepper");
    if (!stepper) return;
    const hasConta = Boolean(document.getElementById("impConta")?.value);
    const hasPreview = Boolean(state.importPreview);
    const hasDone = Boolean(state.lastImportResult);

    let activeStep = 1;
    if (hasDone) activeStep = 4;
    else if (hasPreview) activeStep = 3;
    else if (hasConta) activeStep = 2;

    stepper.querySelectorAll("[data-imp-step]").forEach((el) => {
      const stepNum = Number(el.dataset.impStep);
      el.classList.toggle("is-active", stepNum === activeStep);
      el.classList.toggle("is-done", stepNum < activeStep);
    });
  }

  function updateSelectedFileCaption() {
    const fileInput = document.getElementById("impFileInput");
    const caption = document.getElementById("impSelectedFileName");
    const file = fileInput?.files?.[0];
    if (file && caption) {
      fileInput.title = file.name;
      caption.textContent = `Arquivo selecionado: ${file.name} (${formatBytes(file.size)})`;
      caption.classList.remove("hidden");
    } else if (caption) {
      if (fileInput) fileInput.title = "";
      caption.textContent = "";
      caption.classList.add("hidden");
    }
    updateImportStepper();
  }

  function renderImportDone() {
    const card = document.getElementById("impDoneCard");
    if (!card) return;
    const res = state.lastImportResult;
    if (!res) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");
    document.getElementById("impDoneTitle").textContent =
      `4. ${res.importados} lançamento(s) importado(s) em ${res.conta_nome}`;
    const mesesText = res.meses && res.meses.length ? ` · Meses: ${res.meses.join(", ")}` : "";
    const dupText = res.ignorados_duplicados
      ? ` · ${res.ignorados_duplicados} duplicado(s) ignorado(s)`
      : "";
    document.getElementById("impDoneSummary").textContent =
      `Saldos e exports JSON/CSV atualizados${mesesText}${dupText}.`;
    const undoBtn = document.getElementById("impDoneUndoBtn");
    if (undoBtn) {
      undoBtn.disabled = !res.ids || !res.ids.length;
    }
  }

  function updateImportSelectionHeader() {
    if (!state.importPreview) return;
    const itens = state.importPreview.itens || [];
    const selectedCount = itens.filter((it) => it.selecionado).length;
    const toggleAll = document.getElementById("impToggleAll");
    const confirmBtn = document.getElementById("impConfirmBtn");
    if (toggleAll) {
      toggleAll.checked = itens.length > 0 && selectedCount === itens.length;
      toggleAll.indeterminate = selectedCount > 0 && selectedCount < itens.length;
    }
    if (confirmBtn) {
      confirmBtn.textContent = `Confirmar Importação (${selectedCount})`;
      confirmBtn.disabled = selectedCount === 0;
    }
  }

  function renderImportPreview() {
    const card = document.getElementById("impPreviewCard");
    const preview = state.importPreview;
    if (!preview) {
      card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");
    document.getElementById("impPreviewTitle").textContent =
      `3. Revisar ${preview.arquivo} (${String(preview.formato || "").toUpperCase()} · ${preview.conta_nome})`;
    document.getElementById("impPreviewSummary").textContent =
      `${preview.total} linha(s) lida(s) · ${preview.novos} nova(s) · ${preview.duplicados} duplicada(s) já bloqueada(s)`;

    const tbody = document.getElementById("impPreviewBody");
    if (!preview.itens.length) {
      tbody.innerHTML = `<tr><td colspan="7"><div class="empty-state">Nenhuma movimentação encontrada neste arquivo.</div></td></tr>`;
      updateImportSelectionHeader();
      return;
    }

    const contasDestino = state.contas.filter(
      (c) => c.status !== "arquivada" && String(c.id) !== String(preview.conta_id)
    );

    tbody.innerHTML = preview.itens
      .map((item, idx) => {
        const isTransf = item.classificacao === "transferencia";
        const isIncoming = item.original_tipo === "entrada";
        const valClass = isTransf ? "val-transf" : isIncoming ? "val-entrada" : "val-saida";
        const sinal = isTransf ? "⇄" : isIncoming ? "+" : "-";
        const statusBadge = item.duplicado
          ? `<span class="pill pill-slate">Duplicado</span>`
          : `<span class="pill pill-emerald">Novo</span>`;

        const aporteLabel = isIncoming
          ? "PJ — Estorno Aporte Inicial"
          : "PJ — Aporte Inicial (Gasto)";
        const transfLabel = isIncoming
          ? "Transferência (de outra conta)"
          : "Transferência (para outra conta)";

        let targetHtml = "";
        if (isTransf) {
          const dirPrefix = isIncoming ? "← De:" : "→ Para:";
          const opts = contasDestino.length
            ? contasDestino
                .map(
                  (c) => `<option value="${c.id}"${String(item.conta_destino_id || "") === String(c.id) ? " selected" : ""}>${dirPrefix} ${escapeHtml(c.nome)}</option>`
                )
                .join("")
            : `<option value="">Cadastre outra conta</option>`;
          targetHtml = `<select class="imp-target-select" data-imp-dest="${idx}">${opts}</select>`;
        } else {
          const cats = state.categorias.filter((c) => c.ativa && c.tipo === item.original_tipo);
          const opts = [
            `<option value="">Sem categoria</option>`,
            ...cats.map(
              (c) => `<option value="${c.id}"${String(item.categoria_id || "") === String(c.id) ? " selected" : ""}>${escapeHtml(c.nome)}</option>`
            ),
          ].join("");
          targetHtml = `<select class="imp-target-select" data-imp-cat="${idx}">${opts}</select>`;
        }

        return `
          <tr class="${item.duplicado ? "imp-row-dup" : ""}">
            <td><input type="checkbox" data-imp-check="${idx}" ${item.selecionado ? "checked" : ""}></td>
            <td><input type="date" class="imp-date-input" data-imp-date="${idx}" value="${escapeHtml(item.data)}"></td>
            <td>
              <input type="text" class="imp-desc-input" data-imp-desc="${idx}" value="${escapeHtml(item.descricao)}" maxlength="160">
              ${item.sugerir_transferencia ? `<div class="muted">Sugestão: possível transferência entre contas</div>` : ""}
            </td>
            <td class="text-right ${valClass}">${sinal} ${escapeHtml(formatMoney(item.valor))}</td>
            <td>${statusBadge}</td>
            <td>
              <select class="imp-class-select" data-imp-class="${idx}">
                <option value="pf"${item.classificacao === "pf" ? " selected" : ""}>PF — Pessoal</option>
                <option value="pj_aporte_inicial"${item.classificacao === "pj_aporte_inicial" ? " selected" : ""}>${aporteLabel}</option>
                <option value="pj_operacional"${item.classificacao === "pj_operacional" ? " selected" : ""}>PJ — Operacional</option>
                <option value="transferencia"${item.classificacao === "transferencia" ? " selected" : ""}>${transfLabel}</option>
              </select>
            </td>
            <td>${targetHtml}</td>
          </tr>
        `;
      })
      .join("");
    updateImportSelectionHeader();
  }

  function applyPreviewResponse(res) {
    const contasDestino = state.contas.filter(
      (c) => c.status !== "arquivada" && String(c.id) !== String(res.conta_id)
    );
    const defaultDestId = contasDestino.length ? String(contasDestino[0].id) : "";
    const catAportePj = state.categorias.find(
      (c) => c.tipo === "saida" && c.nome.includes("Aporte Inicial PJ")
    );
    const catOpPj = state.categorias.find(
      (c) => c.tipo === "saida" && c.nome.includes("Despesa Operacional PJ")
    );

    state.importPreview = {
      ...res,
      defaultDestId,
      catAportePjId: catAportePj ? String(catAportePj.id) : "",
      catOpPjId: catOpPj ? String(catOpPj.id) : "",
      itens: (res.itens || []).map((item) => ({
        ...item,
        original_tipo: item.tipo,
        selecionado: !item.duplicado,
        classificacao: "pf",
        categoria_id: "",
        conta_destino_id: defaultDestId,
      })),
    };
    renderImportPreview();
  }

  async function refreshAll() {
    try {
      const summary = await api(`/api/dashboard?mes=${encodeURIComponent(state.selectedMonth)}`);
      state.dashboard = summary;
      state.contas = summary.contas || [];
      state.categorias = summary.categorias || [];
      state.metas = summary.metas || [];

      syncFormSelects();
      renderHome(summary);
      renderContas();
      renderCategorias();
      renderMetas();
      renderExports(summary.exports, summary.ia_auditoria || []);
      await Promise.all([loadLancamentos(), loadExtratosPasta()]);
    } catch (err) {
      showToast(err.message, true);
    }
  }

  function resetLancForm() {
    document.getElementById("lancId").value = "";
    document.getElementById("lancFormTitle").textContent = "➕ Novo Lançamento PF";
    document.getElementById("lancSubmitBtn").textContent = "Salvar Lançamento";
    document.getElementById("lancCancelEditBtn").classList.add("hidden");
    document.getElementById("lancForm").closest(".card")?.classList.remove("is-editing");
    document.getElementById("lancForm").reset();
    document.getElementById("lancData").value = state.todayIso;
    document.getElementById("lancEsfera").value = "pf";
    syncLancTypeUI("lanc");
  }

  function updateContaSaldoPreview() {
    const rawInicial = document.getElementById("contaSaldoInicial").value;
    const inicial = Number(String(rawInicial || "0").replace(",", "."));
    const previewEl = document.getElementById("contaSaldoAtualPreview");
    if (!previewEl) return;
    const total = Number.isNaN(inicial) ? state.editingContaMovNet : inicial + state.editingContaMovNet;
    previewEl.textContent = formatMoney(total);
  }

  function resetContaForm() {
    document.getElementById("contaId").value = "";
    document.getElementById("contaFormTitle").textContent = "➕ Cadastrar / Editar Conta PF";
    document.getElementById("contaSubmitBtn").textContent = "Salvar Conta";
    document.getElementById("contaCancelEditBtn").classList.add("hidden");
    document.getElementById("contaForm").closest(".card")?.classList.remove("is-editing");
    document.getElementById("contaSaldoReconcileBox")?.classList.add("hidden");
    document.getElementById("contaEditarVerMovsBtn")?.classList.add("hidden");
    state.editingContaMovNet = 0;
    state.editingContaId = null;
    document.getElementById("contaForm").reset();
    document.getElementById("contaSaldoInicial").value = "0.00";
    const desejadoEl = document.getElementById("contaSaldoDesejado");
    if (desejadoEl) desejadoEl.value = "";
  }

  function openEditLancamento(item) {
    if (!item) return;
    switchTab("lancamentos");
    document.getElementById("lancId").value = item.id;
    document.getElementById("lancTipo").value = item.tipo;
    syncLancTypeUI("lanc");
    document.getElementById("lancData").value = item.data;
    document.getElementById("lancDescricao").value = item.descricao;
    document.getElementById("lancValor").value = item.valor;

    const contaSel = document.getElementById("lancConta");
    ensureOption(contaSel, item.conta_id, `${item.conta_nome || "Conta"} (Arquivada)`);
    contaSel.value = String(item.conta_id);

    if (item.conta_destino_id) {
      const destSel = document.getElementById("lancContaDestino");
      ensureOption(destSel, item.conta_destino_id, `${item.conta_destino_nome || "Conta"} (Arquivada)`);
      destSel.value = String(item.conta_destino_id);
    }

    const catSel = document.getElementById("lancCategoria");
    if (item.categoria_id) {
      ensureOption(catSel, item.categoria_id, `${item.categoria_nome || "Categoria"} (Inativa)`);
      catSel.value = String(item.categoria_id);
    } else {
      catSel.value = "";
    }

    document.getElementById("lancEsfera").value = item.esfera || "pf";
    document.getElementById("lancStatus").value = item.status;
    document.getElementById("lancRecorrente").checked = Boolean(item.recorrente);
    document.getElementById("lancObs").value = item.observacao || "";
    updateLancEsferaHint("lanc");

    document.getElementById("lancFormTitle").textContent = "✏️ Editando Lançamento";
    document.getElementById("lancSubmitBtn").textContent = "Atualizar Lançamento";
    document.getElementById("lancCancelEditBtn").classList.remove("hidden");
    document.getElementById("lancForm").closest(".card")?.classList.add("is-editing");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function openEditConta(c) {
    if (!c) return;
    switchTab("contas");
    document.getElementById("contaId").value = c.id;
    document.getElementById("contaNome").value = c.nome;
    document.getElementById("contaInstituicao").value = c.instituicao;
    document.getElementById("contaTipo").value = c.tipo;
    document.getElementById("contaSaldoInicial").value = c.saldo_inicial;
    document.getElementById("contaStatus").value = c.status;
    document.getElementById("contaObs").value = c.observacao || "";

    state.editingContaId = c.id;
    state.editingContaMovNet = Number((Number(c.saldo_atual) - Number(c.saldo_inicial)).toFixed(2));

    document.getElementById("contaMovNetLabel").textContent = formatMoney(state.editingContaMovNet);
    document.getElementById("contaMovCountLabel").textContent = `${c.total_lancamentos} mov.`;
    document.getElementById("contaSaldoDesejado").value = "";
    updateContaSaldoPreview();
    document.getElementById("contaSaldoReconcileBox").classList.remove("hidden");
    document.getElementById("contaEditarVerMovsBtn").classList.toggle("hidden", c.total_lancamentos <= 0);

    document.getElementById("contaFormTitle").textContent = "✏️ Editando Conta PF";
    document.getElementById("contaSubmitBtn").textContent = "Atualizar Conta";
    document.getElementById("contaCancelEditBtn").classList.remove("hidden");
    document.getElementById("contaForm").closest(".card")?.classList.add("is-editing");
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  async function openContaLancamentos(contaId) {
    switchTab("lancamentos");
    document.getElementById("filterMesMode").value = "all";
    document.getElementById("filterTipo").value = "";
    const filterConta = document.getElementById("filterConta");
    ensureOption(filterConta, contaId, "Conta selecionada");
    filterConta.value = String(contaId);
    document.getElementById("filterCategoria").value = "";
    document.getElementById("filterEsfera").value = "";
    document.getElementById("filterStatus").value = "";
    document.getElementById("filterBusca").value = "";
    await loadLancamentos();
    window.scrollTo({ top: 0, behavior: "smooth" });
  }

  function resetCatForm() {
    document.getElementById("catId").value = "";
    document.getElementById("catFormTitle").textContent = "➕ Nova Categoria PF";
    document.getElementById("catSubmitBtn").textContent = "Salvar Categoria";
    document.getElementById("catCancelEditBtn").classList.add("hidden");
    document.getElementById("catForm").reset();
    document.getElementById("catCor").value = "#10b981";
    document.getElementById("catOrcamento").value = "0.00";
    document.getElementById("catAtiva").checked = true;
  }

  function resetMetaForm() {
    document.getElementById("metaId").value = "";
    document.getElementById("metaFormTitle").textContent = "🎯 Nova Meta Pessoal (PF)";
    document.getElementById("metaSubmitBtn").textContent = "Salvar Meta";
    document.getElementById("metaCancelEditBtn").classList.add("hidden");
    document.getElementById("metaForm").reset();
    document.getElementById("metaAlvo").value = "0.00";
    document.getElementById("metaAtual").value = "0.00";
  }

  function openQuickModal(preset = {}) {
    document.getElementById("quickLancForm").reset();
    document.getElementById("qLancData").value = state.todayIso;
    if (preset.tipo) {
      document.getElementById("qLancTipo").value = preset.tipo;
    }
    syncLancTypeUI("qLanc");
    document.getElementById("qLancEsfera").value = preset.esfera || "pf";
    if (preset.categoriaNome) {
      const found = state.categorias.find(
        (c) => c.ativa && c.tipo === (preset.tipo || "saida") && c.nome === preset.categoriaNome
      );
      if (found) {
        document.getElementById("qLancCategoria").value = String(found.id);
      }
    }
    document.getElementById("quickModalTitle").textContent = preset.title || "➕ Lançamento Rápido PF";
    document.getElementById("quickModalBackdrop").classList.remove("hidden");
    document.getElementById("qLancDescricao").focus();
  }

  function closeQuickModal() {
    document.getElementById("quickModalBackdrop").classList.add("hidden");
  }

  function bindEvents() {
    document.querySelectorAll(".nav-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.tab));
    });

    document.querySelectorAll("[data-goto-tab]").forEach((btn) => {
      btn.addEventListener("click", () => switchTab(btn.dataset.gotoTab));
    });

    document.getElementById("monthPicker").addEventListener("change", (ev) => {
      if (ev.target.value) {
        state.selectedMonth = ev.target.value;
        refreshAll();
      }
    });

    document.getElementById("quickNewLancBtn").addEventListener("click", () => openQuickModal());
    document.getElementById("quickNewAportePjBtn").addEventListener("click", () =>
      openQuickModal({
        tipo: "saida",
        esfera: "pj_aporte_inicial",
        categoriaNome: "Aporte Inicial PJ (R$ 4k)",
        title: "🚀 Lançar Gasto Inicial PJ (Bloco R$ 4k)",
      })
    );
    document.getElementById("editAporteOrcBtn").addEventListener("click", async () => {
      const atual = state.dashboard?.aporte_inicial_pj?.orcamento_aprovado ?? 4000;
      const input = window.prompt("Informe o teto do Aporte Inicial PJ (R$):", String(atual));
      if (input === null) return;
      const parsed = Number(String(input).replace(",", ".").trim());
      if (Number.isNaN(parsed) || parsed < 0) {
        showToast("Valor inválido para orçamento PJ.", true);
        return;
      }
      try {
        await api("/api/config/aporte-pj", {
          method: "PUT",
          body: JSON.stringify({ orcamento_aprovado: parsed }),
        });
        showToast("Teto do Aporte Inicial PJ atualizado.");
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });
    document.getElementById("closeQuickModalBtn").addEventListener("click", closeQuickModal);
    document.getElementById("cancelQuickModalBtn").addEventListener("click", closeQuickModal);
    document.getElementById("quickModalBackdrop").addEventListener("click", (ev) => {
      if (ev.target.id === "quickModalBackdrop") closeQuickModal();
    });

    document.getElementById("lancTipo").addEventListener("change", () => syncLancTypeUI("lanc"));
    document.getElementById("qLancTipo").addEventListener("change", () => syncLancTypeUI("qLanc"));
    document.getElementById("lancConta").addEventListener("change", () => {
      if (document.getElementById("lancTipo").value === "transferencia") syncLancDestinoDiferente("lanc");
    });
    document.getElementById("qLancConta").addEventListener("change", () => {
      if (document.getElementById("qLancTipo").value === "transferencia") syncLancDestinoDiferente("qLanc");
    });
    document.getElementById("lancEsfera").addEventListener("change", () => updateLancEsferaHint("lanc"));
    document.getElementById("qLancEsfera").addEventListener("change", () => updateLancEsferaHint("qLanc"));

    // Home PF: barra passo a passo e edição rápida
    document.getElementById("tab-home").addEventListener("click", (ev) => {
      const stepBtn = ev.target.closest("[data-home-step]");
      if (stepBtn) {
        const targetTab = stepBtn.dataset.homeStep;
        switchTab(targetTab);
        if (
          targetTab === "lancamentos" &&
          state.lancamentos.length === 0 &&
          (state.dashboard?.total_lancamentos || 0) > 0
        ) {
          document.getElementById("filterMesMode").value = "all";
          loadLancamentos().catch((e) => showToast(e.message, true));
        }
        return;
      }

      const lancBtn = ev.target.closest("[data-home-lanc-edit]");
      if (lancBtn) {
        const editId = lancBtn.dataset.homeLancEdit;
        const item =
          (state.dashboard?.aporte_inicial_pj?.ultimos_gastos || []).find((x) => String(x.id) === editId) ||
          (state.dashboard?.ultimos_lancamentos || []).find((x) => String(x.id) === editId) ||
          state.lancamentos.find((x) => String(x.id) === editId);
        openEditLancamento(item);
        return;
      }

      const contaEditBtn = ev.target.closest("[data-home-conta-edit]");
      if (contaEditBtn) {
        const c = state.contas.find((x) => String(x.id) === contaEditBtn.dataset.homeContaEdit);
        openEditConta(c);
        return;
      }

      const contaLancBtn = ev.target.closest("[data-home-conta-lancs]");
      if (contaLancBtn) {
        openContaLancamentos(contaLancBtn.dataset.homeContaLancs).catch((e) => showToast(e.message, true));
      }
    });

    // Checklist add
    document.getElementById("checklistQuickForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const titulo = document.getElementById("checklistNovoTitulo").value.trim();
      const grupo = document.getElementById("checklistNovoGrupo").value.trim() || "Rotina PF";
      if (!titulo) return;
      try {
        await api("/api/checklist", {
          method: "POST",
          body: JSON.stringify({ titulo, grupo }),
        });
        document.getElementById("checklistNovoTitulo").value = "";
        showToast("Tarefa adicionada ao checklist PF.");
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    // Checklist toggle/delete
    document.getElementById("checklistHomeList").addEventListener("click", async (ev) => {
      const delId = ev.target.dataset.checkDel;
      if (delId) {
        try {
          await api(`/api/checklist/${delId}`, { method: "DELETE" });
          showToast("Item removido do checklist.");
          await refreshAll();
        } catch (err) {
          showToast(err.message, true);
        }
      }
    });
    document.getElementById("checklistHomeList").addEventListener("change", async (ev) => {
      const toggleId = ev.target.dataset.checkToggle;
      if (toggleId) {
        try {
          await api(`/api/checklist/${toggleId}`, {
            method: "PATCH",
            body: JSON.stringify({ concluido: ev.target.checked }),
          });
          await refreshAll();
        } catch (err) {
          showToast(err.message, true);
        }
      }
    });

    // Quick modal submit
    document.getElementById("quickLancForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const tipo = document.getElementById("qLancTipo").value;
      const payload = {
        tipo,
        data: document.getElementById("qLancData").value,
        descricao: document.getElementById("qLancDescricao").value.trim(),
        valor: document.getElementById("qLancValor").value,
        conta_id: document.getElementById("qLancConta").value,
        conta_destino_id: tipo === "transferencia" ? document.getElementById("qLancContaDestino").value : null,
        categoria_id: tipo !== "transferencia" ? (document.getElementById("qLancCategoria").value || null) : null,
        esfera: tipo === "transferencia" ? "pf" : document.getElementById("qLancEsfera").value,
        status: document.getElementById("qLancStatus").value,
        observacao: document.getElementById("qLancObs").value.trim(),
      };
      try {
        await api("/api/lancamentos", { method: "POST", body: JSON.stringify(payload) });
        closeQuickModal();
        showToast("Lançamento registrado e exports atualizados.");
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    // Lançamentos CRUD
    document.getElementById("lancCancelEditBtn").addEventListener("click", resetLancForm);
    document.getElementById("lancForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const id = document.getElementById("lancId").value;
      const tipo = document.getElementById("lancTipo").value;
      const payload = {
        tipo,
        data: document.getElementById("lancData").value,
        descricao: document.getElementById("lancDescricao").value.trim(),
        valor: document.getElementById("lancValor").value,
        conta_id: document.getElementById("lancConta").value,
        conta_destino_id: tipo === "transferencia" ? document.getElementById("lancContaDestino").value : null,
        categoria_id: tipo !== "transferencia" ? (document.getElementById("lancCategoria").value || null) : null,
        esfera: tipo === "transferencia" ? "pf" : document.getElementById("lancEsfera").value,
        status: document.getElementById("lancStatus").value,
        recorrente: document.getElementById("lancRecorrente").checked,
        observacao: document.getElementById("lancObs").value.trim(),
      };
      try {
        if (id) {
          await api(`/api/lancamentos/${id}`, { method: "PUT", body: JSON.stringify(payload) });
          showToast("Lançamento atualizado.");
        } else {
          await api("/api/lancamentos", { method: "POST", body: JSON.stringify(payload) });
          showToast("Lançamento criado e exportado.");
        }
        resetLancForm();
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    document.getElementById("lancTableBody").addEventListener("click", async (ev) => {
      if (ev.target.closest("#lancShowAllMonthsBtn")) {
        document.getElementById("filterMesMode").value = "all";
        loadLancamentos().catch((e) => showToast(e.message, true));
        return;
      }

      const toggleBtn = ev.target.closest("[data-lanc-toggle]");
      if (toggleBtn) {
        const toggleId = toggleBtn.dataset.lancToggle;
        const item = state.lancamentos.find((x) => String(x.id) === toggleId);
        if (!item) return;
        try {
          await api(`/api/lancamentos/${toggleId}`, {
            method: "PUT",
            body: JSON.stringify({
              ...item,
              status: toggleBtn.dataset.nextStatus,
            }),
          });
          showToast("Status do lançamento atualizado.");
          await refreshAll();
        } catch (err) {
          showToast(err.message, true);
        }
        return;
      }

      const editBtn = ev.target.closest("[data-lanc-edit]");
      if (editBtn) {
        const item = state.lancamentos.find((x) => String(x.id) === editBtn.dataset.lancEdit);
        openEditLancamento(item);
        return;
      }

      const delBtn = ev.target.closest("[data-lanc-del]");
      if (delBtn) {
        const delId = delBtn.dataset.lancDel;
        if (!window.confirm("Excluir este lançamento?")) return;
        try {
          await api(`/api/lancamentos/${delId}`, { method: "DELETE" });
          state.selectedLancIds.delete(String(delId));
          showToast("Lançamento removido.");
          await refreshAll();
        } catch (err) {
          showToast(err.message, true);
        }
      }
    });

    document.getElementById("lancTableBody").addEventListener("change", (ev) => {
      const selBox = ev.target.closest("[data-lanc-select]");
      if (!selBox) return;
      const id = String(selBox.dataset.lancSelect);
      if (selBox.checked) state.selectedLancIds.add(id);
      else state.selectedLancIds.delete(id);
      updateLancBulkUI();
    });

    document.getElementById("lancToggleAll").addEventListener("change", (ev) => {
      if (ev.target.checked) {
        state.lancamentos.forEach((l) => state.selectedLancIds.add(String(l.id)));
      } else {
        state.selectedLancIds.clear();
      }
      renderLancamentosTable();
    });

    document.getElementById("bulkLancClearBtn").addEventListener("click", () => {
      state.selectedLancIds.clear();
      document.getElementById("bulkLancConta").value = "";
      document.getElementById("bulkLancEsfera").value = "";
      document.getElementById("bulkLancStatus").value = "";
      renderLancamentosTable();
    });

    document.getElementById("bulkLancApplyBtn").addEventListener("click", async () => {
      const ids = Array.from(state.selectedLancIds).map(Number);
      if (!ids.length) return;
      const contaVal = document.getElementById("bulkLancConta").value;
      const esferaVal = document.getElementById("bulkLancEsfera").value;
      const statusVal = document.getElementById("bulkLancStatus").value;
      if (!contaVal && !esferaVal && !statusVal) {
        showToast("Escolha ao menos um campo (conta, esfera ou status) para aplicar em lote.", true);
        return;
      }
      const payload = { ids };
      if (contaVal) payload.conta_id = Number(contaVal);
      if (esferaVal) payload.esfera = esferaVal;
      if (statusVal) payload.status = statusVal;
      try {
        const res = await api("/api/lancamentos/lote", {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        state.selectedLancIds.clear();
        document.getElementById("bulkLancConta").value = "";
        document.getElementById("bulkLancEsfera").value = "";
        document.getElementById("bulkLancStatus").value = "";
        showToast(`${res.atualizados} lançamento(s) atualizado(s) em lote.`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    document.getElementById("bulkLancDeleteBtn").addEventListener("click", async () => {
      const ids = Array.from(state.selectedLancIds).map(Number);
      if (!ids.length) return;
      if (!window.confirm(`Excluir ${ids.length} lançamento(s) selecionado(s)? Esta ação não pode ser desfeita.`)) {
        return;
      }
      try {
        const res = await api("/api/lancamentos/lote-excluir", {
          method: "POST",
          body: JSON.stringify({ ids }),
        });
        state.selectedLancIds.clear();
        showToast(`${res.removidos} lançamento(s) excluído(s).`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    // Filtros
    ["filterMesMode", "filterTipo", "filterConta", "filterCategoria", "filterEsfera", "filterStatus"].forEach((id) => {
      document.getElementById(id).addEventListener("change", () => loadLancamentos().catch((e) => showToast(e.message, true)));
    });
    document.getElementById("filterBusca").addEventListener("input", () => {
      loadLancamentos().catch((e) => showToast(e.message, true));
    });
    document.getElementById("clearFiltersBtn").addEventListener("click", () => {
      document.getElementById("filterMesMode").value = "selected";
      document.getElementById("filterTipo").value = "";
      document.getElementById("filterConta").value = "";
      document.getElementById("filterCategoria").value = "";
      document.getElementById("filterEsfera").value = "";
      document.getElementById("filterStatus").value = "";
      document.getElementById("filterBusca").value = "";
      loadLancamentos().catch((e) => showToast(e.message, true));
    });

    // Importador OFX/CSV
    async function runImportPreview(source, contaId) {
      if (!contaId) {
        showToast("Passo 1: selecione primeiro a conta bancária correspondente.", true);
        document.getElementById("impConta").focus();
        return;
      }
      state.importSource = source;
      state.lastImportResult = null;
      renderImportDone();

      let payload;
      if (source.mode === "upload") {
        const fd = new FormData();
        fd.append("conta_id", contaId);
        fd.append("file", source.file);
        const res = await fetch("/api/importar/preview", { method: "POST", body: fd });
        if (res.status === 401) {
          window.location.href = "/login";
          throw new Error("Autenticação necessária.");
        }
        payload = await res.json().catch(() => ({}));
        if (!res.ok) throw new Error(payload.erro || `Erro HTTP ${res.status}`);
      } else {
        payload = await api("/api/importar/preview", {
          method: "POST",
          body: JSON.stringify({ conta_id: contaId, filename: source.filename }),
        });
      }

      applyPreviewResponse(payload);
      updateImportStepper();
      showToast(`${payload.total} lançamento(s) lido(s) de ${payload.arquivo} para ${payload.conta_nome}.`);
    }

    document.getElementById("impRefreshFilesBtn").addEventListener("click", async () => {
      try {
        await loadExtratosPasta();
        showToast("Lista da pasta de extratos atualizada.");
      } catch (err) {
        showToast(err.message, true);
      }
    });

    document.getElementById("impFileInput").addEventListener("change", () => {
      updateSelectedFileCaption();
    });

    document.getElementById("impPastaSelect").addEventListener("change", (ev) => {
      const sel = ev.target;
      sel.title = sel.options[sel.selectedIndex]?.textContent || "";
      updateImportStepper();
    });

    document.getElementById("impConta").addEventListener("change", async (ev) => {
      updateImportStepper();
      if (state.importPreview && state.importSource) {
        if (!ev.target.value) {
          state.importPreview = null;
          renderImportPreview();
          updateImportStepper();
          return;
        }
        try {
          await runImportPreview(state.importSource, ev.target.value);
        } catch (err) {
          showToast(err.message, true);
        }
      }
    });

    document.getElementById("impUploadPreviewBtn").addEventListener("click", async () => {
      const contaId = document.getElementById("impConta").value;
      const fileInput = document.getElementById("impFileInput");
      const file = fileInput.files && fileInput.files[0];
      if (!contaId) {
        showToast("Passo 1: selecione primeiro a conta bancária correspondente.", true);
        document.getElementById("impConta").focus();
        return;
      }
      if (!file) {
        showToast("Escolha um arquivo .OFX ou .CSV.", true);
        return;
      }
      try {
        await runImportPreview({ mode: "upload", file }, contaId);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    document.getElementById("impFolderPreviewBtn").addEventListener("click", async () => {
      const contaId = document.getElementById("impConta").value;
      const filename = document.getElementById("impPastaSelect").value;
      if (!contaId) {
        showToast("Passo 1: selecione primeiro a conta bancária correspondente.", true);
        document.getElementById("impConta").focus();
        return;
      }
      if (!filename) {
        showToast("Nenhum arquivo disponível na pasta _temp-dados\\extratos.", true);
        return;
      }
      try {
        await runImportPreview({ mode: "folder", filename }, contaId);
      } catch (err) {
        showToast(err.message, true);
      }
    });

    document.getElementById("impCancelPreviewBtn").addEventListener("click", () => {
      state.importPreview = null;
      state.importSource = null;
      renderImportPreview();
      updateImportStepper();
    });

    document.getElementById("impToggleAll").addEventListener("change", (ev) => {
      if (!state.importPreview) return;
      state.importPreview.itens.forEach((it) => {
        it.selecionado = ev.target.checked;
      });
      renderImportPreview();
    });

    document.getElementById("impSelectNovosBtn").addEventListener("click", () => {
      if (!state.importPreview) return;
      state.importPreview.itens.forEach((it) => {
        it.selecionado = !it.duplicado;
      });
      renderImportPreview();
    });

    document.getElementById("impAllPfBtn").addEventListener("click", () => {
      if (!state.importPreview) return;
      state.importPreview.itens.forEach((it) => {
        if (!it.duplicado) {
          it.selecionado = true;
          it.classificacao = "pf";
          if (
            it.categoria_id &&
            (it.categoria_id === state.importPreview.catAportePjId ||
              it.categoria_id === state.importPreview.catOpPjId)
          ) {
            it.categoria_id = "";
          }
        }
      });
      renderImportPreview();
    });

    const impBody = document.getElementById("impPreviewBody");
    impBody.addEventListener("change", (ev) => {
      if (!state.importPreview) return;
      const checkIdx = ev.target.dataset.impCheck;
      if (checkIdx !== undefined) {
        state.importPreview.itens[Number(checkIdx)].selecionado = ev.target.checked;
        updateImportSelectionHeader();
        return;
      }
      const dateIdx = ev.target.dataset.impDate;
      if (dateIdx !== undefined) {
        state.importPreview.itens[Number(dateIdx)].data = ev.target.value;
        return;
      }
      const classIdx = ev.target.dataset.impClass;
      if (classIdx !== undefined) {
        const item = state.importPreview.itens[Number(classIdx)];
        item.classificacao = ev.target.value;
        if (item.classificacao === "pj_aporte_inicial" && item.original_tipo === "saida") {
          if (!item.categoria_id || item.categoria_id === state.importPreview.catOpPjId) {
            item.categoria_id = state.importPreview.catAportePjId || "";
          }
        } else if (item.classificacao === "pj_operacional" && item.original_tipo === "saida") {
          if (!item.categoria_id || item.categoria_id === state.importPreview.catAportePjId) {
            item.categoria_id = state.importPreview.catOpPjId || "";
          }
        } else if (item.classificacao === "pf") {
          if (
            item.categoria_id &&
            (item.categoria_id === state.importPreview.catAportePjId ||
              item.categoria_id === state.importPreview.catOpPjId)
          ) {
            item.categoria_id = "";
          }
        } else if (item.classificacao === "transferencia" && !item.conta_destino_id) {
          item.conta_destino_id = state.importPreview.defaultDestId || "";
        }
        renderImportPreview();
        return;
      }
      const catIdx = ev.target.dataset.impCat;
      if (catIdx !== undefined) {
        state.importPreview.itens[Number(catIdx)].categoria_id = ev.target.value;
        return;
      }
      const destIdx = ev.target.dataset.impDest;
      if (destIdx !== undefined) {
        state.importPreview.itens[Number(destIdx)].conta_destino_id = ev.target.value;
      }
    });

    impBody.addEventListener("input", (ev) => {
      if (!state.importPreview) return;
      const descIdx = ev.target.dataset.impDesc;
      if (descIdx !== undefined) {
        state.importPreview.itens[Number(descIdx)].descricao = ev.target.value;
      }
    });

    document.getElementById("impConfirmBtn").addEventListener("click", async () => {
      if (!state.importPreview) return;
      const selected = state.importPreview.itens.filter((it) => it.selecionado);
      if (!selected.length) {
        showToast("Marque pelo menos um lançamento para importar.", true);
        return;
      }

      const itensPayload = [];
      for (const it of selected) {
        const isTransf = it.classificacao === "transferencia";
        if (isTransf && !it.conta_destino_id) {
          showToast(`Selecione a outra conta para a transferência '${it.descricao}'.`, true);
          return;
        }
        if (isTransf && it.original_tipo === "entrada") {
          itensPayload.push({
            data: it.data,
            tipo: "transferencia",
            direcao: "entrada",
            descricao: it.descricao.trim() || "Lançamento importado",
            valor: it.valor,
            esfera: "pf",
            categoria_id: null,
            conta_id: it.conta_destino_id,
            conta_destino_id: state.importPreview.conta_id,
            status: "confirmado",
            import_hash: it.import_hash,
          });
        } else {
          itensPayload.push({
            data: it.data,
            tipo: isTransf ? "transferencia" : it.original_tipo,
            direcao: isTransf ? "saida" : undefined,
            descricao: it.descricao.trim() || "Lançamento importado",
            valor: it.valor,
            esfera: isTransf ? "pf" : it.classificacao,
            categoria_id: isTransf ? null : (it.categoria_id || null),
            conta_destino_id: isTransf ? it.conta_destino_id : null,
            status: "confirmado",
            import_hash: it.import_hash,
          });
        }
      }

      const importedContaId = state.importPreview.conta_id;
      const importedContaNome = state.importPreview.conta_nome;
      try {
        const res = await api("/api/importar/confirmar", {
          method: "POST",
          body: JSON.stringify({
            conta_id: importedContaId,
            itens: itensPayload,
          }),
        });
        state.lastImportResult = {
          conta_id: importedContaId,
          conta_nome: importedContaNome,
          importados: res.importados,
          ignorados_duplicados: res.ignorados_duplicados,
          ids: res.ids || [],
          meses: res.meses || [],
        };
        state.importPreview = null;
        state.importSource = null;
        document.getElementById("impFileInput").value = "";
        updateSelectedFileCaption();
        renderImportPreview();
        renderImportDone();
        updateImportStepper();
        showToast(
          `Importação concluída: ${res.importados} salvo(s)` +
            (res.ignorados_duplicados ? `, ${res.ignorados_duplicados} duplicado(s) ignorado(s).` : ".")
        );
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    document.getElementById("impDoneGotoLancBtn").addEventListener("click", async () => {
      const r = state.lastImportResult;
      if (!r) return;
      switchTab("lancamentos");
      const sameMonthOnly =
        r.meses && r.meses.length === 1 && r.meses[0] === state.selectedMonth;
      document.getElementById("filterMesMode").value = sameMonthOnly ? "selected" : "all";
      const filterConta = document.getElementById("filterConta");
      ensureOption(filterConta, r.conta_id, r.conta_nome);
      filterConta.value = String(r.conta_id);
      document.getElementById("filterTipo").value = "";
      document.getElementById("filterCategoria").value = "";
      document.getElementById("filterEsfera").value = "";
      document.getElementById("filterStatus").value = "";
      document.getElementById("filterBusca").value = "";
      await loadLancamentos().catch((e) => showToast(e.message, true));
      window.scrollTo({ top: 0, behavior: "smooth" });
    });

    document.getElementById("impDoneUndoBtn").addEventListener("click", async () => {
      const r = state.lastImportResult;
      if (!r || !r.ids || !r.ids.length) return;
      if (!window.confirm(`Desfazer esta importação e remover ${r.ids.length} lançamento(s)?`)) {
        return;
      }
      try {
        const res = await api("/api/lancamentos/lote-excluir", {
          method: "POST",
          body: JSON.stringify({ ids: r.ids }),
        });
        state.lastImportResult = null;
        renderImportDone();
        updateImportStepper();
        showToast(`Importação desfeita (${res.removidos} lançamento(s) removido(s)).`);
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    document.getElementById("impDoneNewBtn").addEventListener("click", () => {
      state.lastImportResult = null;
      renderImportDone();
      updateImportStepper();
    });

    // Contas CRUD
    document.getElementById("contaCancelEditBtn").addEventListener("click", resetContaForm);
    document.getElementById("contaSaldoInicial").addEventListener("input", updateContaSaldoPreview);
    document.getElementById("contaAplicarSaldoDesejadoBtn").addEventListener("click", () => {
      const raw = document.getElementById("contaSaldoDesejado").value;
      const desejado = Number(String(raw || "").replace(",", ".").trim());
      if (raw === "" || Number.isNaN(desejado)) {
        showToast("Informe o saldo real atual do banco para calcular.", true);
        return;
      }
      const novoInicial = (desejado - state.editingContaMovNet).toFixed(2);
      document.getElementById("contaSaldoInicial").value = novoInicial;
      updateContaSaldoPreview();
      showToast("Saldo inicial ajustado para bater com o saldo real informado. Clique em Atualizar Conta para salvar.");
    });
    document.getElementById("contaEditarVerMovsBtn").addEventListener("click", () => {
      if (state.editingContaId) {
        openContaLancamentos(state.editingContaId).catch((e) => showToast(e.message, true));
      }
    });

    document.getElementById("contaForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const id = document.getElementById("contaId").value;
      const payload = {
        nome: document.getElementById("contaNome").value.trim(),
        instituicao: document.getElementById("contaInstituicao").value.trim(),
        tipo: document.getElementById("contaTipo").value,
        saldo_inicial: document.getElementById("contaSaldoInicial").value,
        status: document.getElementById("contaStatus").value,
        observacao: document.getElementById("contaObs").value.trim(),
      };
      try {
        if (id) {
          await api(`/api/contas/${id}`, { method: "PUT", body: JSON.stringify(payload) });
          showToast("Conta atualizada.");
        } else {
          await api("/api/contas", { method: "POST", body: JSON.stringify(payload) });
          showToast("Conta cadastrada.");
        }
        resetContaForm();
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    document.getElementById("contasCardsGrid").addEventListener("click", async (ev) => {
      const lancBtn = ev.target.closest("[data-conta-lancs]");
      if (lancBtn) {
        openContaLancamentos(lancBtn.dataset.contaLancs).catch((e) => showToast(e.message, true));
        return;
      }

      const editBtn = ev.target.closest("[data-conta-edit]");
      if (editBtn) {
        const c = state.contas.find((x) => String(x.id) === editBtn.dataset.contaEdit);
        openEditConta(c);
        return;
      }

      const delBtn = ev.target.closest("[data-conta-del]");
      if (delBtn) {
        const delId = delBtn.dataset.contaDel;
        const c = state.contas.find((x) => String(x.id) === delId);
        if (!window.confirm(`Excluir a conta "${c?.nome || delId}"?`)) return;
        try {
          await api(`/api/contas/${delId}`, { method: "DELETE" });
          showToast("Conta excluída.");
          await refreshAll();
        } catch (err) {
          showToast(err.message, true);
        }
      }
    });

    // Categorias CRUD
    document.getElementById("catCancelEditBtn").addEventListener("click", resetCatForm);
    document.getElementById("catForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const id = document.getElementById("catId").value;
      const payload = {
        nome: document.getElementById("catNome").value.trim(),
        tipo: document.getElementById("catTipo").value,
        cor: document.getElementById("catCor").value,
        orcamento_mensal: document.getElementById("catOrcamento").value,
        ativa: document.getElementById("catAtiva").checked,
      };
      try {
        if (id) {
          await api(`/api/categorias/${id}`, { method: "PUT", body: JSON.stringify(payload) });
          showToast("Categoria atualizada.");
        } else {
          await api("/api/categorias", { method: "POST", body: JSON.stringify(payload) });
          showToast("Categoria criada.");
        }
        resetCatForm();
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    document.getElementById("tab-categorias").addEventListener("click", async (ev) => {
      const editId = ev.target.dataset.catEdit;
      if (editId) {
        const c = state.categorias.find((x) => String(x.id) === editId);
        if (!c) return;
        document.getElementById("catId").value = c.id;
        document.getElementById("catNome").value = c.nome;
        document.getElementById("catTipo").value = c.tipo;
        document.getElementById("catCor").value = c.cor;
        document.getElementById("catOrcamento").value = c.orcamento_mensal;
        document.getElementById("catAtiva").checked = Boolean(c.ativa);
        document.getElementById("catFormTitle").textContent = "✏️ Editando Categoria PF";
        document.getElementById("catSubmitBtn").textContent = "Atualizar Categoria";
        document.getElementById("catCancelEditBtn").classList.remove("hidden");
        window.scrollTo({ top: 0, behavior: "smooth" });
        return;
      }

      const delId = ev.target.dataset.catDel;
      if (delId) {
        try {
          await api(`/api/categorias/${delId}`, { method: "DELETE" });
          showToast("Categoria excluída.");
          await refreshAll();
        } catch (err) {
          showToast(err.message, true);
        }
      }
    });

    // Metas CRUD + aporte
    document.getElementById("metaCancelEditBtn").addEventListener("click", resetMetaForm);
    document.getElementById("metaForm").addEventListener("submit", async (ev) => {
      ev.preventDefault();
      const id = document.getElementById("metaId").value;
      const payload = {
        titulo: document.getElementById("metaTitulo").value.trim(),
        fase: document.getElementById("metaFase").value,
        prioridade: document.getElementById("metaPrioridade").value,
        valor_alvo: document.getElementById("metaAlvo").value,
        valor_atual: document.getElementById("metaAtual").value,
        prazo: document.getElementById("metaPrazo").value,
        status: document.getElementById("metaStatus").value,
        observacao: document.getElementById("metaObs").value.trim(),
      };
      try {
        if (id) {
          await api(`/api/metas/${id}`, { method: "PUT", body: JSON.stringify(payload) });
          showToast("Meta atualizada.");
        } else {
          await api("/api/metas", { method: "POST", body: JSON.stringify(payload) });
          showToast("Meta criada.");
        }
        resetMetaForm();
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    document.getElementById("metasGroupedContainer").addEventListener("click", async (ev) => {
      const aporteId = ev.target.dataset.metaAporte;
      if (aporteId) {
        const input = document.querySelector(`[data-aporte-input="${aporteId}"]`);
        const valor = input ? input.value : "";
        if (!valor || Number(valor) === 0) {
          showToast("Informe um valor de aporte diferente de zero.", true);
          return;
        }
        try {
          await api(`/api/metas/${aporteId}`, {
            method: "PUT",
            body: JSON.stringify({ aporte: Number(valor) }),
          });
          showToast("Aporte registrado na meta.");
          await refreshAll();
        } catch (err) {
          showToast(err.message, true);
        }
        return;
      }

      const editId = ev.target.dataset.metaEdit;
      if (editId) {
        const m = state.metas.find((x) => String(x.id) === editId);
        if (!m) return;
        document.getElementById("metaId").value = m.id;
        document.getElementById("metaTitulo").value = m.titulo;
        document.getElementById("metaFase").value = m.fase;
        document.getElementById("metaPrioridade").value = m.prioridade;
        document.getElementById("metaAlvo").value = m.valor_alvo;
        document.getElementById("metaAtual").value = m.valor_atual;
        document.getElementById("metaPrazo").value = m.prazo || "";
        document.getElementById("metaStatus").value = m.status;
        document.getElementById("metaObs").value = m.observacao || "";
        document.getElementById("metaFormTitle").textContent = "✏️ Editando Meta PF";
        document.getElementById("metaSubmitBtn").textContent = "Atualizar Meta";
        document.getElementById("metaCancelEditBtn").classList.remove("hidden");
        window.scrollTo({ top: 0, behavior: "smooth" });
        return;
      }

      const delId = ev.target.dataset.metaDel;
      if (delId) {
        try {
          await api(`/api/metas/${delId}`, { method: "DELETE" });
          showToast("Meta excluída.");
          await refreshAll();
        } catch (err) {
          showToast(err.message, true);
        }
      }
    });

    // Manual sync
    document.getElementById("syncExportsBtn").addEventListener("click", async () => {
      try {
        await api(`/api/exports/sync?mes=${encodeURIComponent(state.selectedMonth)}`, {
          method: "POST",
          body: "{}",
        });
        showToast("Arquivos JSON e CSV sincronizados em _temp-dados.");
        await refreshAll();
      } catch (err) {
        showToast(err.message, true);
      }
    });

    const logoutBtn = document.getElementById("pfLogoutBtn");
    if (logoutBtn) {
      logoutBtn.addEventListener("click", async () => {
        await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
        window.location.href = "/login";
      });
    }
  }

  document.addEventListener("DOMContentLoaded", () => {
    updateGreeting();
    bindEvents();
    refreshAll();
  });
})();
