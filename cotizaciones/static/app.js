(() => {
  const timeline = document.querySelector("[data-quote-timeline]");
  if (!timeline) return;

  let active;
  let pinned = false;
  const setTooltip = (trigger, visible) => {
    document.getElementById(trigger.getAttribute("aria-describedby")).hidden = !visible;
    trigger.setAttribute("aria-expanded", String(visible));
  };
  const show = (trigger, keepOpen = false) => {
    if (active) setTooltip(active, false);
    active = trigger;
    pinned = keepOpen;
    if (active) setTooltip(active, true);
  };

  for (const trigger of timeline.querySelectorAll(".quote-milestone-trigger")) {
    const milestone = trigger.parentElement;
    milestone.addEventListener("pointerenter", (event) => {
      if (event.pointerType !== "touch" && !pinned) show(trigger);
    });
    milestone.addEventListener("pointerleave", () => {
      if (active === trigger && !pinned && !trigger.matches(":focus-visible")) show();
    });
    trigger.addEventListener("focus", () => {
      if (trigger.matches(":focus-visible")) show(trigger);
    });
    trigger.addEventListener("blur", () => {
      if (active === trigger && !pinned) show();
    });
    trigger.addEventListener("click", () => {
      if (active === trigger && pinned) show();
      else show(trigger, true);
    });
  }
  document.addEventListener("click", (event) => {
    if (active && !active.parentElement.contains(event.target)) show();
  });
  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape" && active) show();
  });
})();

(() => {
  const toggle = document.querySelector("[data-password-toggle]");
  const password = document.getElementById(toggle?.getAttribute("aria-controls"));
  if (!toggle || !password) return;

  toggle.addEventListener("click", () => {
    const showPassword = password.type === "password";
    password.type = showPassword ? "text" : "password";
    toggle.setAttribute("aria-pressed", String(showPassword));
    toggle.setAttribute(
      "aria-label",
      showPassword ? "Ocultar contraseña" : "Mostrar contraseña",
    );
    toggle.querySelector("[data-password-hidden-icon]").hidden = showPassword;
    toggle.querySelector("[data-password-visible-icon]").hidden = !showPassword;
    password.focus();
  });
})();

(() => {
  const picker = document.querySelector("[data-initial-attachments]");
  if (!picker) return;

  const list = picker.querySelector("[data-attachment-list]");
  const template = picker.querySelector("[data-attachment-template]");
  const add = picker.querySelector("[data-add-attachment]");
  const count = picker.querySelector("[data-attachment-count]");
  const maxFiles = Number.parseInt(picker.dataset.maxFiles || "5", 10);

  const sync = () => {
    const rows = [...list.querySelectorAll("[data-attachment-row]")];
    rows.forEach((row, index) => {
      const input = row.querySelector("input[type='file']");
      const remove = row.querySelector("[data-remove-attachment]");
      input.setAttribute("aria-label", `Archivo ${index + 1}`);
      remove.hidden = rows.length === 1;
    });
    count.textContent = `${rows.length} de ${maxFiles}`;
    add.disabled = rows.length >= maxFiles;
  };

  add.addEventListener("click", () => {
    if (list.querySelectorAll("[data-attachment-row]").length >= maxFiles) return;
    const row = template.content.cloneNode(true);
    list.append(row);
    sync();
    list.querySelector("[data-attachment-row]:last-child input")?.focus();
  });
  list.addEventListener("click", (event) => {
    const remove = event.target.closest("[data-remove-attachment]");
    if (!remove) return;
    remove.closest("[data-attachment-row]").remove();
    sync();
  });
  sync();
})();

(() => {
  const toggle = document.querySelector("[data-nav-toggle]");
  const panel = document.querySelector("[data-nav-panel]");
  if (!toggle || !panel) return;

  const alerts = panel.querySelector(".deadline-alerts");
  const profile = panel.querySelector(".profile-menu");
  const menus = [alerts, profile].filter(Boolean);
  const alertsPosition = alerts && document.createComment("desktop alerts");
  const mobile = window.matchMedia("(max-width: 700px)");
  if (alerts) alerts.before(alertsPosition);

  document.documentElement.classList.add("js");
  const close = (restoreFocus = false) => {
    toggle.setAttribute("aria-expanded", "false");
    panel.classList.remove("is-open");
    if (restoreFocus) toggle.focus();
  };
  const placeAlerts = () => {
    close();
    menus.forEach((menu) => { menu.open = false; });
    if (!alerts) return;
    if (mobile.matches) toggle.before(alerts);
    else alertsPosition.after(alerts);
  };
  placeAlerts();
  mobile.addEventListener("change", placeAlerts);

  toggle.addEventListener("click", () => {
    const open = toggle.getAttribute("aria-expanded") !== "true";
    toggle.setAttribute("aria-expanded", String(open));
    panel.classList.toggle("is-open", open);
  });
  panel.addEventListener("click", (event) => {
    if (event.target.closest("a")) close();
  });
  document.addEventListener("click", (event) => {
    if (!panel.contains(event.target) && !toggle.contains(event.target)) close();
    menus.forEach((menu) => {
      if (!menu.contains(event.target)) menu.open = false;
    });
  });
  document.addEventListener("keydown", (event) => {
    if (event.key !== "Escape") return;
    const openMenu = menus.find((menu) => menu.open);
    if (openMenu) {
      openMenu.open = false;
      openMenu.querySelector("summary").focus();
    } else if (panel.classList.contains("is-open")) {
      close(true);
    }
  });
})();

(() => {
  const toggle = document.querySelector("[data-filter-toggle]");
  const panel = document.querySelector("[data-filter-panel]");
  if (!toggle || !panel) return;

  const sync = (open) => {
    toggle.setAttribute("aria-expanded", String(open));
    panel.classList.toggle("is-open", open);
  };
  sync(toggle.getAttribute("aria-expanded") === "true");
  panel.addEventListener("keydown", event => {
    if (event.key === "Escape") {
      sync(false);
      toggle.focus();
    }
  });
  toggle.addEventListener("click", () => {
    const open = toggle.getAttribute("aria-expanded") !== "true";
    sync(open);
    if (open) panel.querySelector("input,select")?.focus();
  });
})();

(() => {
  document.querySelectorAll("table").forEach((table) => {
    if (table.closest("[data-commercial-form]")) {
      table.classList.add("mobile-scroll-table");
      return;
    }

    const headers = [...table.querySelectorAll("thead th")].map((header) =>
      header.textContent.trim()
    );
    if (!headers.length) return;

    if (table.closest(".offer-breakdown")) {
      table.classList.add("offer-breakdown-table");
      headers[0] = "Línea";
      headers[5] = "Descuento";
    } else {
      table.classList.add("mobile-card-table");
    }
    table.closest(".scroll")?.classList.add("mobile-card-table-wrap");
    table.querySelectorAll("thead th").forEach(header => {
      if (!header.scope) header.scope = "col";
    });

    table.querySelectorAll("tbody tr").forEach((row) => {
      const cells = [...row.children].filter((cell) => cell.tagName === "TD");
      const isEmptyRow = cells.length === 1 && Number(cells[0].colSpan) > 1;
      if (isEmptyRow) {
        row.classList.add("mobile-empty-row");
        return;
      }
      cells.forEach((cell, index) => {
        cell.dataset.label = headers[index] || "Detalle";
      });
    });
  });
})();

(() => {
  const revisionUrl = document.body.dataset.platformRevisionUrl;
  let revision = Number.parseInt(document.body.dataset.platformRevision || "0", 10);
  if (!revisionUrl || !Number.isFinite(revision)) return;

  let hasUnsavedChanges = false;
  let isNavigating = false;
  let pollTimer;
  let requestInFlight = false;
  let updateNotice;
  const pollIntervalMs = 30000;
  const maxPollIntervalMs = 300000;
  let nextPollIntervalMs = pollIntervalMs;

  const isEditableField = (element) =>
    element.matches("input:not([type='hidden']):not([readonly]), select, textarea");
  document.addEventListener("input", (event) => {
    if (isEditableField(event.target)) hasUnsavedChanges = true;
  });
  document.addEventListener("change", (event) => {
    if (isEditableField(event.target)) hasUnsavedChanges = true;
  });
  document.addEventListener("submit", () => {
    isNavigating = true;
  });

  const showUpdateNotice = () => {
    if (updateNotice) return;
    updateNotice = document.createElement("div");
    updateNotice.className = "flash";
    updateNotice.innerHTML =
      "Hay cambios nuevos en la plataforma. " +
      '<button type="button" style="margin-left:8px">Actualizar ahora</button>';
    updateNotice.querySelector("button").addEventListener("click", () => location.reload());
    document.querySelector("main")?.prepend(updateNotice);
  };

  const checkForUpdates = async () => {
    if (isNavigating || document.hidden || requestInFlight) return;
    requestInFlight = true;
    try {
      const response = await fetch(revisionUrl, {
        cache: "no-store",
        headers: { Accept: "application/json" },
        signal: AbortSignal.timeout(10000),
      });
      if (!response.ok) {
        nextPollIntervalMs = Math.min(nextPollIntervalMs * 2, maxPollIntervalMs);
        return;
      }
      const latest = Number.parseInt((await response.json()).revision, 10);
      if (!Number.isFinite(latest)) {
        nextPollIntervalMs = Math.min(nextPollIntervalMs * 2, maxPollIntervalMs);
        return;
      }
      nextPollIntervalMs = pollIntervalMs;
      if (latest <= revision) return;
      revision = latest;
      if (hasUnsavedChanges) {
        showUpdateNotice();
      } else {
        isNavigating = true;
        location.reload();
      }
    } catch (_error) {
      nextPollIntervalMs = Math.min(nextPollIntervalMs * 2, maxPollIntervalMs);
    } finally {
      requestInFlight = false;
    }
  };

  const scheduleCheck = () => {
    window.clearTimeout(pollTimer);
    if (isNavigating || document.hidden) return;
    const delay = nextPollIntervalMs + Math.random() * 5000;
    pollTimer = window.setTimeout(runScheduledCheck, delay);
  };

  async function runScheduledCheck() {
    await checkForUpdates();
    scheduleCheck();
  }

  document.addEventListener("visibilitychange", () => {
    window.clearTimeout(pollTimer);
    if (!document.hidden && nextPollIntervalMs === pollIntervalMs) {
      void runScheduledCheck();
    } else {
      scheduleCheck();
    }
  });

  scheduleCheck();
})();

(() => {
  const statusForm = document.querySelector("[data-commercial-status-form]");
  if (!statusForm) return;
  const status = statusForm.querySelector("[data-commercial-status]");
  const reason = statusForm.querySelector("[data-status-reason]");
  const reasonLabel = statusForm.querySelector("[data-status-reason-label]");
  const currentStatus = statusForm.dataset.currentStatus;
  const syncRequirement = () => {
    const isAwarded = status.value === "Ganada";
    reason.required = status.value !== currentStatus;
    reasonLabel.textContent = isAwarded ? "Orden de compra" : "Justificación del cambio";
    reason.placeholder = isAwarded
      ? "Ingrese la referencia de la orden"
      : "Ingrese la justificación del cambio";
  };
  status.addEventListener("change", syncRequirement);
  syncRequirement();
})();

(() => {
  document.querySelectorAll("[data-catalog-row]").forEach((row) => {
    const edit = row.querySelector("[data-catalog-edit]");
    const cancel = row.querySelector("[data-catalog-cancel]");
    const actions = row.querySelector("[data-catalog-edit-actions]");
    const menu = row.querySelector("[data-catalog-menu]");
    const fields = [...row.querySelectorAll("[data-catalog-field]")];
    const displays = [...row.querySelectorAll("[data-catalog-display]")];
    const statusInput = row.querySelector(".catalog-status-toggle input");
    const statusLabel = row.querySelector("[data-catalog-status-label]");
    if (!edit || !cancel || !actions || !fields.length) return;

    const initialValues = fields.map((field) =>
      field.type === "checkbox" ? field.checked : field.value
    );
    const syncStatus = () => {
      if (!statusInput || !statusLabel) return;
      statusLabel.textContent = statusInput.checked ? "Activa" : "Inactiva";
      statusLabel.classList.toggle("open", statusInput.checked);
      statusLabel.classList.toggle("lock", !statusInput.checked);
    };
    const setEditing = (editing, restore = false) => {
      if (restore) {
        fields.forEach((field, index) => {
          if (field.type === "checkbox") field.checked = initialValues[index];
          else field.value = initialValues[index];
        });
      }
      fields.forEach((field) => { field.disabled = !editing; });
      displays.forEach((display) => { display.hidden = editing; });
      menu.hidden = editing;
      if (editing) menu.open = false;
      actions.hidden = !editing;
      row.classList.toggle("is-editing", editing);
      syncStatus();
      if (editing) fields[0].focus();
    };
    statusInput?.addEventListener("change", syncStatus);
    edit.addEventListener("click", () => setEditing(true));
    cancel.addEventListener("click", () => setEditing(false, true));
  });

  document.querySelectorAll("[data-catalog-delete]").forEach((form) => {
    form.addEventListener("submit", (event) => {
      const name = form.dataset.catalogDelete;
      if (!window.confirm(`¿Borrar "${name}" del catálogo?`)) event.preventDefault();
    });
  });
})();

(() => {
  const form = document.querySelector("[data-commercial-form]");
  if (!form) return;

  const items = form.querySelector("[data-items]");
  const itemTemplate = form.querySelector("[data-item-template]");
  const currencyInput = form.querySelector("[data-currency]");
  const usdProfitField = form.querySelector("[data-usd-profit]");
  const usdProfitInput = usdProfitField.querySelector("input");
  const percentProfitField = form.querySelector("[data-percent-profit]");
  const percentProfitInput = percentProfitField.querySelector("input");
  const globalDiscountInput = form.querySelector("[data-global-discount]");
  const liveTotals = form.querySelector("[data-live-totals]");
  const amountFormatters = new Map();
  const rowControls = new WeakMap();
  const groupedNumberPattern = /^[+-]?\d{1,3}([.,]\d{3})+$/;
  const calculationInputSelector =
    "[data-quantity], [data-price], [data-discount], [data-global-discount]";
  let recalculationFrame;

  const number = (element, grouped = false) => {
    let text = (element?.value || "0").trim().replaceAll(" ", "");
    if (text.includes(",") && text.includes(".")) {
      const decimal = text.lastIndexOf(",") > text.lastIndexOf(".") ? "," : ".";
      const grouping = decimal === "," ? "." : ",";
      text = text.replaceAll(grouping, "").replace(decimal, ".");
    } else if (grouped && groupedNumberPattern.test(text)) {
      text = text.replaceAll(".", "").replaceAll(",", "");
    } else if ((text.match(/,/g) || []).length === 1) {
      text = text.replace(",", ".");
    } else if (text.includes(",")) {
      text = text.replaceAll(",", "");
    }
    const value = Number.parseFloat(text);
    return Number.isFinite(value) ? value : 0;
  };

  const formatterFor = (currency) => {
    let formatter = amountFormatters.get(currency);
    if (formatter) return formatter;
    formatter = new Intl.NumberFormat("es-CL", {
      minimumFractionDigits: currency === "CLP" ? 0 : 2,
      maximumFractionDigits: currency === "CLP" ? 0 : 2,
    });
    amountFormatters.set(currency, formatter);
    return formatter;
  };
  const amount = (value, currency) => formatterFor(currency).format(value);

  const controlsFor = (row) => {
    let controls = rowControls.get(row);
    if (controls) return controls;
    controls = {
      quantity: row.querySelector("[data-quantity]"),
      price: row.querySelector("[data-price]"),
      discount: row.querySelector("[data-discount]"),
      total: row.querySelector("[data-line-total]"),
    };
    rowControls.set(row, controls);
    return controls;
  };

  const recalculate = () => {
    let subtotal = 0;
    const currency = currencyInput.value;
    items.querySelectorAll("[data-item]").forEach((row) => {
      const controls = controlsFor(row);
      const quantity = number(controls.quantity);
      const price = number(controls.price, true);
      const discount = number(controls.discount);
      const total = quantity * price * (1 - discount / 100);
      const formattedTotal = amount(total, currency);
      if (controls.total.textContent !== formattedTotal) {
        controls.total.textContent = formattedTotal;
      }
      subtotal += total;
    });
    const globalDiscount = number(globalDiscountInput);
    const discountTotal = subtotal * globalDiscount / 100;
    const netTotal = subtotal - discountTotal;
    const totalsText =
      `Subtotal ${currency} ${amount(subtotal, currency)} · ` +
      `Descuento ${amount(discountTotal, currency)} · ` +
      `Total neto ${amount(netTotal, currency)}`;
    if (liveTotals.textContent !== totalsText) liveTotals.textContent = totalsText;
  };

  const scheduleRecalculate = () => {
    if (recalculationFrame !== undefined) return;
    recalculationFrame = window.requestAnimationFrame(() => {
      recalculationFrame = undefined;
      recalculate();
    });
  };

  form.addEventListener("input", (event) => {
    if (event.target.matches(calculationInputSelector)) scheduleRecalculate();
  });
  const updateProfitFields = () => {
    const isUsd = currencyInput.value === "USD";
    usdProfitField.hidden = !isUsd;
    usdProfitInput.disabled = !isUsd;
    percentProfitField.hidden = isUsd;
    percentProfitInput.disabled = isUsd;
  };
  currencyInput.addEventListener("change", () => {
    updateProfitFields();
    scheduleRecalculate();
  });
  form.addEventListener("click", (event) => {
    const addButton = event.target.closest("[data-add-item]");
    if (addButton) {
      items.append(itemTemplate.content.cloneNode(true));
      scheduleRecalculate();
      return;
    }
    const removeButton = event.target.closest("[data-remove-item]");
    if (removeButton) {
      removeButton.closest("[data-item]").remove();
      scheduleRecalculate();
    }
  });
  updateProfitFields();
  recalculate();
})();
document.querySelectorAll("[data-correction-deadline]").forEach((correction) => {
  const dialog = document.getElementById(correction.getAttribute("aria-controls"));
  correction.addEventListener("click", () => {
    correction.closest(":popover-open")?.hidePopover();
    dialog.showModal();
  });
  dialog.querySelector("[data-close-correction]").addEventListener("click", () => {
    dialog.close();
  });
  const remaining = Date.parse(correction.dataset.correctionDeadline) - Date.now();
  window.setTimeout(() => {
    if (dialog.open) dialog.close();
    correction.hidden = true;
  }, Math.max(0, remaining));
});
document.querySelectorAll('input[list="technical-responsibles"]').forEach((input) => {
  const names = Array.from(input.list.options, (option) => option.value);
  const list = document.createElement("ul");
  list.id = input.id + "-suggestions";
  list.className = "responsible-suggestions";
  list.setAttribute("role", "listbox");
  input.after(list);
  input.removeAttribute("list");
  input.setAttribute("role", "combobox");
  input.setAttribute("aria-autocomplete", "list");
  input.setAttribute("aria-controls", list.id);

  let active = -1;
  function close() {
    active = -1;
    list.hidden = true;
    input.setAttribute("aria-expanded", "false");
    input.removeAttribute("aria-activedescendant");
  }
  function choose(option) {
    input.value = option.textContent;
    close();
  }
  function show() {
    close();
    const query = input.value.trim().toLocaleLowerCase("es");
    const matches = names.filter((name) => name.toLocaleLowerCase("es").includes(query));
    list.replaceChildren(...matches.map((name, index) => {
      const option = document.createElement("li");
      option.id = list.id + "-" + index;
      option.setAttribute("role", "option");
      option.setAttribute("aria-selected", "false");
      option.textContent = name;
      return option;
    }));
    list.hidden = matches.length === 0;
    input.setAttribute("aria-expanded", String(!list.hidden));
  }

  close();
  input.addEventListener("input", show);
  input.addEventListener("focus", show);
  input.addEventListener("click", () => {
    if (list.hidden) show();
  });
  input.addEventListener("blur", close);
  list.addEventListener("mousedown", (event) => event.preventDefault());
  list.addEventListener("click", (event) => {
    const option = event.target.closest('[role="option"]');
    if (option) choose(option);
  });
  input.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      close();
    } else if (event.key === "Enter" && !list.hidden && active >= 0) {
      event.preventDefault();
      choose(list.children[active]);
    } else if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      if (list.hidden) show();
      if (list.hidden) return;
      event.preventDefault();
      list.children[active]?.setAttribute("aria-selected", "false");
      const step = event.key === "ArrowDown" ? 1 : -1;
      active = Math.max(0, Math.min(active + step, list.children.length - 1));
      const option = list.children[active];
      option.setAttribute("aria-selected", "true");
      input.setAttribute("aria-activedescendant", option.id);
      option.scrollIntoView({ block: "nearest" });
    }
  });
});

const clientSelect = document.querySelector("#cliente");
const contactSelect = document.querySelector("#client-contact-id");
if (clientSelect && contactSelect) {
  const contactOptions = Array.from(contactSelect.options);
  const nameInput = document.querySelector("#client-contact-name");
  const positionInput = document.querySelector("#client-contact-position");
  const emailInput = document.querySelector("#client-email");
  const phoneInput = document.querySelector("#client-phone");
  function filterContacts() {
    const clientId = clientSelect.value;
    contactOptions.forEach((option) => {
      option.hidden = Boolean(option.value && option.dataset.clientId !== clientId);
      option.disabled = option.hidden;
    });
    if (contactSelect.selectedOptions[0]?.disabled) contactSelect.value = "";
  }
  const fields = [nameInput, positionInput, emailInput, phoneInput];
  clientSelect.addEventListener("change", () => {
    filterContacts();
    fields.forEach((field) => { field.value = ""; });
  });
  fields.forEach((field) => field.addEventListener("input", () => {
    contactSelect.value = "";
  }));
  contactSelect.addEventListener("change", () => {
    const option = contactSelect.selectedOptions[0];
    if (!option?.value) return;
    nameInput.value = option.dataset.name || "";
    positionInput.value = option.dataset.position || "";
    emailInput.value = option.dataset.email || "";
    phoneInput.value = option.dataset.phone || "";
  });
  filterContacts();
}
