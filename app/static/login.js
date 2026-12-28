(() => {
  "use strict";

  const form = document.getElementById("pfLoginForm");
  const errEl = document.getElementById("pfLoginError");
  const btn = document.getElementById("pfLoginBtn");

  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    errEl.textContent = "";
    btn.disabled = true;
    const userEl = document.getElementById("pfUserInput");
    const pin = document.getElementById("pfPinInput").value;
    const payload = userEl
      ? { usuario: userEl.value.trim(), senha: pin }
      : { pin };
    try {
      const resp = await fetch("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(payload),
      });
      const data = await resp.json().catch(() => ({}));
      if (!resp.ok) {
        errEl.textContent = data.erro || "PIN/senha inválido.";
        btn.disabled = false;
        return;
      }
      window.location.href = "/";
    } catch {
      errEl.textContent = "Falha de conexão com o servidor local.";
      btn.disabled = false;
    }
  });
})();
