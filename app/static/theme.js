(() => {
  "use strict";

  const STORAGE_KEY = "pf_theme";
  const VALID_THEMES = new Set(["dark", "light"]);

  function normalizeTheme(raw) {
    return VALID_THEMES.has(raw) ? raw : "dark";
  }

  function readSavedTheme() {
    try {
      return normalizeTheme(window.localStorage.getItem(STORAGE_KEY));
    } catch {
      return "dark";
    }
  }

  function saveTheme(theme) {
    try {
      window.localStorage.setItem(STORAGE_KEY, normalizeTheme(theme));
    } catch {
      /* Ignora indisponibilidade de localStorage em modos restritos. */
    }
  }

  function syncButtons(theme) {
    const isLight = theme === "light";
    const nextAction = isLight ? "Ativar tema escuro" : "Ativar tema claro";
    const iconText = isLight ? "🌙" : "☀️";
    const labelText = isLight ? "Tema Escuro" : "Tema Claro";

    document.querySelectorAll("[data-theme-toggle]").forEach((btn) => {
      btn.setAttribute("aria-pressed", String(isLight));
      btn.setAttribute("aria-label", nextAction);
      btn.title = nextAction;

      const iconEl = btn.querySelector(".theme-icon");
      const labelEl = btn.querySelector(".theme-label");
      if (iconEl) iconEl.textContent = iconText;
      if (labelEl) labelEl.textContent = labelText;
    });
  }

  function applyTheme(theme) {
    const normalized = normalizeTheme(theme);
    document.documentElement.dataset.theme = normalized;
    if (document.readyState !== "loading") {
      syncButtons(normalized);
    }
    return normalized;
  }

  function toggleTheme() {
    const current = normalizeTheme(document.documentElement.dataset.theme);
    const next = current === "light" ? "dark" : "light";
    saveTheme(next);
    applyTheme(next);
  }

  function initToggleControls() {
    const current = normalizeTheme(document.documentElement.dataset.theme);
    syncButtons(current);
    document.querySelectorAll("[data-theme-toggle]").forEach((btn) => {
      if (btn.dataset.themeBound === "1") return;
      btn.dataset.themeBound = "1";
      btn.addEventListener("click", toggleTheme);
    });
  }

  // Aplicado antes da renderização do body para evitar flash (FOUC).
  applyTheme(readSavedTheme());

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initToggleControls);
  } else {
    initToggleControls();
  }

  window.addEventListener("storage", (ev) => {
    if (ev.key === STORAGE_KEY) {
      applyTheme(ev.newValue);
    }
  });
})();
