(() => {
  const panel = document.querySelector("[data-recovery-state]");
  if (!panel) return;
  const state = JSON.parse(panel.dataset.recoveryState);
  const form = panel.nextElementSibling;
  const choice = panel.querySelector("[data-recovery-choice]");
  const retry = panel.querySelector("[data-retry]");
  const note = panel.querySelector("[data-save-note]");
  const items = form.querySelector("[data-items]");
  const footer = document.createElement("small");
  footer.className = "copy-status";
  footer.setAttribute("aria-hidden", "true");
  form.querySelector(".form-actions")?.prepend(footer);
  const revision = document.createElement("input");
  revision.type = "hidden";
  revision.name = "recovery_revision";
  revision.value = state.revision;
  form.append(revision);
  const controls = () => [...form.querySelectorAll("input[name],select[name],textarea[name]")]
    .filter(el => !["file","hidden","submit"].includes(el.type) && el.name !== "solicitud");
  const clock = new Intl.DateTimeFormat("es-CL", {hourCycle:"h23", hour:"2-digit", minute:"2-digit",second:"2-digit"});
  let waiting = !!state.payload;
  let dirty = false;
  let conflict = false;
  let submitting = false;
  let timer;
  let moving = false;
  let active;
  function status(text, level = "", canRetry = false) {
    panel.dataset.level = level;
    note.textContent = text;
    retry.hidden = !canRetry;
    footer.textContent = level === "warning" ? "Revisa el aviso de guardado" : text;
    footer.dataset.level = level;
    footer.hidden = waiting || !text;
    if (canRetry) panel.scrollIntoView({block:"center"});
  }
  function collect() {
    const data = Object.create(null);
    for (const input of controls()) (data[input.name] ??= []).push(input.value);
    if (items) data.lineCount = [String(items.children.length)];
    return JSON.stringify(data);
  }
  function showCopy() {
    const list = panel.querySelector("[data-recovery-values]");
    const seen = new Set();
    for (const control of controls()) {
      if (seen.has(control.name)) continue;
      seen.add(control.name);
      const values = state.payload[control.name] || [];
      values.forEach((value, index) => {
        if (!value) return;
        const label = document.createElement("dt");
        const content = document.createElement("dd");
        const name = control.labels?.[0]?.textContent || control.closest("td")?.dataset.field || control.name;
        label.textContent = values.length > 1 ? (index+1) + ". " + name : name;
        content.textContent = [...(control.options || [])].find(o => o.value === value)?.textContent || value;
        list.append(label,content);
      });
    }
  }
  function resume() {
    const data = state.payload;
    if (items) {
      const count = data.item_description?.length || 0;
      items.replaceChildren();
      for (let i=0; i<count; i++) items.append(form.querySelector("[data-item-template]").content.cloneNode(true));
    }
    const indexes = Object.create(null);
    let missed = false;
    for (const input of controls()) {
      const index = indexes[input.name] || 0;
      indexes[input.name] = index + 1;
      const value = data[input.name]?.[index];
      if (value === undefined) continue;
      if (input.options && ![...input.options].some(o => o.value === value && !o.disabled)) {
        missed = true;
        continue;
      }
      input.value = value;
      if (input.name === "client_id") input.dispatchEvent(new Event("change"));
    }
    form.dispatchEvent(new Event("recovered"));
    observer?.takeRecords();
    choice.hidden = true;
    waiting = form.inert = false;
    status(missed ? "Algunas opciones ya no están disponibles. Comprueba los campos antes de guardar."
      : "Datos recuperados. Revisa los campos antes de continuar.", missed ? "warning" : "saved");
  }
  async function send(discard) {
    const data = new URLSearchParams({
      csrf:form.elements.csrf.value, base_version:state.version,
      recovery_revision:revision.value,
    });
    if (discard) data.set("discard","1");
    else data.set("payload",collect());
    status(discard ? "Descartando copia…" : "Guardando copia privada…");
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(),15000);
    try {
      const response = await fetch(state.url,{method:"POST",body:data,signal:controller.signal});
      if (response.status === 409) {
        panel.scrollIntoView({block:"center"});
        conflict = true;
        status("Otra pestaña o persona cambió los datos. Conserva esta página y abre la ficha en otra pestaña para comparar las versiones.", "warning");
        return false;
      }
      if (response.redirected || [400,401,403].includes(response.status)) {
        status("No se guardó la copia. Comprueba tu sesión y tus permisos antes de reintentar.", "warning", !discard);
        return false;
      }
      if (!response.ok) throw new Error();
      const result = await response.json();
      if (discard) {
        revision.value = "";
        choice.hidden = true;
        waiting = form.inert = false;
        status("Copia descartada. El guardado automático sigue activo.");
      } else {
        revision.value = result.revision;
        status("Copia privada guardada a las " + clock.format(new Date(result.saved)) + ".", "saved");
      }
      return true;
    } catch {
      status("No se guardó la copia. Mantén esta página abierta y comprueba tu conexión.", "warning", !discard);
      return false;
    } finally {
      clearTimeout(timeout);
    }
  }
  function flush() {
    clearTimeout(timer);
    if (active) return active;
    if (conflict || waiting) return Promise.resolve(false);
    active = (async () => {
      while (dirty) {
        dirty = false;
        if (!await send(false)) {
          dirty = true;
          return false;
        }
      }
      return true;
    })().finally(() => {active = null;});
    return active;
  }
  function schedule() {
    if (waiting || moving || conflict) return;
    dirty = true;
    status("Cambios pendientes de guardar…");
    clearTimeout(timer);
    timer = setTimeout(flush,800);
  }
  form.addEventListener("input", event => { if (event.target.type !== "file") schedule(); });
  form.addEventListener("change", event => {
    const input = event.target;
    if (input.type === "file") {
      const file = input.files[0];
      input.setCustomValidity("");
      if (!file) return;
      const allowed = input.accept.split(",").map(ext => ext.trim().toLowerCase());
      if (!allowed.some(ext => file.name.toLowerCase().endsWith(ext))) {
        input.setCustomValidity("Elige un archivo PDF, Excel, Word o una imagen JPG o PNG.");
      } else if (!file.size || file.size > Number(panel.dataset.fileLimit)) {
        input.setCustomValidity("El archivo está vacío o supera el tamaño permitido. Elige otro.");
      }
      input.reportValidity();
      return;
    }
    schedule();
  });
  const observer = items ? new MutationObserver(schedule) : null;
  observer?.observe(items,{childList:true});
  retry.addEventListener("click",flush);
  form.addEventListener("flush-recovery", flush);
  window.addEventListener("online", () => { if (dirty) flush(); });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden && dirty) flush();
  });
  window.addEventListener("beforeunload", event => {
    const files = [...form.querySelectorAll("input[type=file]")].some(input => input.files.length);
    if (!moving && (dirty || active || conflict || files)) {
      event.preventDefault();
      event.returnValue = true;
    }
  });
  form.addEventListener("submit", async event => {
    if (event.defaultPrevented || event.submitter?.name === "preview") return;
    if (waiting || submitting || moving || conflict) {
      event.preventDefault();
      panel.scrollIntoView({block:"center"});
      return;
    }
    if (dirty || active) {
      event.preventDefault();
      submitting = true;
      const saved = await flush();
      submitting = false;
      if (saved) form.requestSubmit(event.submitter || undefined);
      else panel.scrollIntoView({block:"center"});
      return;
    }
    moving = true;
    status("Guardando el formulario…");
  });
  window.addEventListener("pageshow", event => {
    if (event.persisted && moving) location.reload();
  });
  panel.querySelector("[data-restore]")?.addEventListener("click",resume);
  panel.querySelector("[data-discard]").addEventListener("click",async () => {
    if (!confirm("¿Descartar la copia privada? Se perderán los cambios de esa copia.")) return;
    const buttons = choice.querySelectorAll("button");
    buttons.forEach(button => {button.disabled = true;});
    await send(true);
    buttons.forEach(button => {button.disabled = false;});
  });
  if (waiting) {
    showCopy();
    history.scrollRestoration = "manual";
    choice.hidden = false;
    form.inert = true;
    status("Elige qué hacer con la copia antes de editar.", "warning");
  }
  footer.hidden = true;
  form.dataset.recovery = "active";
  panel.hidden = false;
  if (waiting) panel.scrollIntoView({block:"start"});
})();
