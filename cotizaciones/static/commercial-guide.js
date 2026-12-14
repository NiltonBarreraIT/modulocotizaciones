(() => {
  const form = document.querySelector("[data-commercial-form]");
  if (!form) return;
  const get = selector => form.querySelector(selector);
  const steps = get(".offer-steps");
  const items = get("[data-items]");
  const next = get("[data-next]");
  const prev = get("[data-prev]");
  const save = get("[data-save]");
  const error = get("[data-offer-error]");
  const review = get("[data-review-url]");
  const body = get("[data-review-body]");
  const preview = get("[name=preview]");
  const field = name => form.elements.namedItem(name);
  const seller = field("shared_user_id");
  const percent = field("shared_percent");
  function syncSharing() {
    percent.disabled = !seller.value;
    percent.required = !!seller.value;
    if (!seller.value) percent.value = "";
  }
  seller.addEventListener("change", syncSharing);
  syncSharing();
  const rows = () => [...items.querySelectorAll("[data-item]")];
  const labels = ["Tipo", "Descripción", "Detalle técnico", "Cantidad", "Precio unitario", "Descuento %", "Total", "Acciones"];
  const nextText = ["Agregar productos", "Definir precios", "Completar condiciones", "Revisar propuesta"];
  let step = 1;
  let changed = false;
  let reviewing = false;
  let revision = 0;

  function message(text = "") {
    error.hidden = !text;
    error.textContent = text;
  }
  function setupRows() {
    rows().forEach((row, index) => {
      [...row.cells].forEach((cell, col) => {
        cell.dataset.field = labels[col];
        const input = cell.querySelector("input,select,textarea");
        if (input) input.setAttribute("aria-label", labels[col] + ", línea " + (index + 1));
      });
      if (!row.querySelector("[data-copy]")) {
        const copy = document.createElement("button");
        copy.type = "button";
        copy.className = "secondary";
        copy.dataset.copy = "";
        copy.textContent = "Duplicar";
        row.lastElementChild.prepend(copy);
      }
      row.querySelector("[name=item_description]").readOnly = step === 3;
    });
  }
  function show(n, focus = true) {
    step = n;
    message();
    form.dataset.current = n;
    form.querySelectorAll("[data-step]").forEach(section => {
      section.hidden = !section.dataset.step.split(" ").includes(String(n));
    });
    [...steps.children].forEach((item, i) => {
      if (i + 1 === n) item.setAttribute("aria-current", "step");
      else item.removeAttribute("aria-current");
      item.firstElementChild.textContent = i + 1 < n ? "✓" : i + 1;
    });
    get("[data-line-help]").textContent = n === 3
      ? "Indica el precio de cada unidad. Si no hay descuento, deja el valor en cero."
      : "Escribe una descripción y la cantidad por cada producto o servicio.";
    prev.hidden = n === 1;
    next.hidden = n === 5;
    next.textContent = nextText[n-1] || "";
    save.hidden = n !== 5;
    if (preview) preview.disabled = n !== 5;
    get("[data-live-totals]").hidden = n < 2;
    setupRows();
    if (focus) {
      const title = get('[data-step]:not([hidden]) h2');
      title.tabIndex = -1;
      title.focus({preventScroll:true});
      steps.scrollIntoView({block:"start"});
    }
  }
  function validate() {
    if (step === 2 && !rows().length) {
      message("Agrega un producto o servicio para continuar.");
      get("[data-add-item]").focus();
      return false;
    }
    for (const row of rows()) {
      const description = row.querySelector("[name=item_description]");
      description.setCustomValidity(description.value.trim() ? "" : "Escribe el nombre del producto o servicio.");
      row.querySelector("[data-quantity]").required = true;
    }
    field("validity_days").required = true;
    syncSharing();
    for (const input of form.querySelectorAll("input,textarea,select")) {
      if (!input.getClientRects().length || input.disabled) continue;
      if (input.matches("[data-price],#profit-usd")) {
        const value = input.value.trim();
        input.setCustomValidity((!value && input.id === "profit-usd") ||
          /^\d+(?:[.,]\d+)*$/.test(value) ? "" : "Escribe un importe positivo o cero, sin símbolos de moneda.");
      }
      if (!input.reportValidity()) return false;
    }
    return true;
  }

  async function advance() {
    if (reviewing || !validate()) return;
    if (step < 4) return show(step + 1);
    const start = revision;
    reviewing = true;
    prev.disabled = next.disabled = true;
    next.textContent = "Comprobando importes…";
    message();
    try {
      const response = await fetch(review.dataset.reviewUrl, {method:"POST", body:new FormData(form)});
      const html = await response.text();
      if (response.redirected) return message("La sesión terminó. Inicia sesión en otra pestaña y vuelve a intentarlo.");
      if (start !== revision) return message("Cambiaste datos durante la revisión. Revisa la propuesta otra vez.");
      if (!response.ok) {
        return message(response.status === 409 || response.headers.get("content-type")?.includes("text/plain")
          ? html : "No pudimos validar la oferta. Comprueba los datos e inténtalo de nuevo.");
      }
      const totals = get("[data-live-totals]");
      const previousTotals = totals.textContent;
      body.innerHTML = html;
      show(5);
      totals.textContent = body.querySelector("h3").textContent;
      prev.addEventListener("click", () => { totals.textContent = previousTotals; }, {once:true});
    } catch {
      message("No pudimos revisar la oferta. Comprueba tu conexión y vuelve a intentarlo.");
    } finally {
      prev.disabled = next.disabled = reviewing = false;
      next.textContent = nextText[step-1] || "";
    }
  }
  form.addEventListener("input", () => { changed = true; revision++; message(); });
  form.addEventListener("click", event => {
    const button = event.target.closest("[data-add-item],[data-remove-item],[data-copy]");
    if (!button) return;
    if (!button.matches("[data-remove-item]") && rows().length >= 100) {
      event.stopImmediatePropagation();
      return message("Cada oferta admite hasta 100 líneas.");
    }
    changed = true;
    revision++;
    message();
    let target;
    if (button.matches("[data-copy]")) {
      const row = button.closest("tr");
      target = row.cloneNode(true);
      target.querySelector("select").value = row.querySelector("select").value;
      row.after(target);
    }
    queueMicrotask(() => {
      setupRows();
      if (button.matches("[data-add-item]")) target = items.lastElementChild;
      if (target) {
        target.querySelector("[data-quantity]").dispatchEvent(new Event("input", {bubbles:true}));
        target.querySelector("[name=item_description]").focus();
      }
    });
  }, true);
  prev.addEventListener("click", () => show(step - 1));
  next.addEventListener("click", advance);
  form.addEventListener("submit", event => {
    if (step !== 5 || reviewing) {
      event.preventDefault();
      if (step < 5) advance();
    } else if (event.submitter === save) changed = false;
  });
  window.addEventListener("beforeunload", event => {
    if (changed && !form.dataset.recovery) { event.preventDefault(); event.returnValue = true; }
  });
  form.addEventListener("recovered", () => {
    syncSharing();
    setupRows();
    get("[data-currency]").dispatchEvent(new Event("change"));
    show(1);
  });
  form.noValidate = true;
  save.name = "guided";
  save.value = "1";
  steps.hidden = false;
  form.closest(".commercial-record-editor").classList.add("guided-offer");
  show(1, false);
})();
