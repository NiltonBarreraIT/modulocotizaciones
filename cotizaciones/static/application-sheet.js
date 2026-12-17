(() => {
  const root = document.querySelector("#application-sheets");
  if (!root) return;
  const catalog = JSON.parse(root.dataset.catalog);
  const store = root.querySelector("[name=abb_sheets]");
  const dialog = root.querySelector("dialog");
  const body = root.querySelector("[data-sheet-fields]");
  const list = root.querySelector("[data-sheet-list]");
  const picker = root.querySelector("#add-sheet");
  let sheets = JSON.parse(store.value);
  let current;
  function element(tag, text) {
    const el = document.createElement(tag);
    if (text) el.textContent = text;
    return el;
  }
  function save() {
    store.value = JSON.stringify(sheets);
    store.dispatchEvent(new Event("input", {bubbles:true}));
  }
  function renderList() {
    list.replaceChildren();
    sheets.forEach((sheet, i) => {
      const button = element("button", catalog.title + " · " + (sheet.answers.tag || (i + 1)) + " · " + sheet.status + " · Editar");
      button.type = "button";
      button.className = "secondary";
      button.onclick = () => openSheet(sheet);
      list.append(button);
    });
  }
  function addControl(parent, field, key, label, type) {
    const wrapper = element("label", label);
    const el = element(type === "single" ? "select" : type === "textarea" ? "textarea" : "input");
    if (type === "single") {
      el.add(new Option("Seleccionar", ""));
      field.options.forEach(v => el.add(new Option(v,v)));
    } else if (el.tagName === "INPUT") {
      el.type = ["number","integer"].includes(type) ? "number" : "text";
      if (el.type === "number") el.step = type === "integer" ? "1" : "any";
    }
    el.dataset.key = key;
    el.value = current.answers[key] || "";
    wrapper.append(el);
    parent.append(wrapper);
    return wrapper;
  }
  function showApplicable() {
    for (const group of body.querySelectorAll("[data-question]")) {
      const answers = current.answers;
      const visible = !group.dataset.dep || answers[group.dataset.dep] === group.dataset.match;
      group.hidden = !visible;
      const other = group.querySelector("[data-other]");
      if (other) other.hidden = ![answers[group.dataset.question]].flat().includes("Otro");
      for (const control of group.querySelectorAll("[data-key]")) {
        if (!visible || (other?.hidden && other.contains(control))) {
          delete answers[control.dataset.key];
          if (control.type === "checkbox") control.checked = false;
          else control.value = "";
        }
      }
    }
  }
  function openSheet(sheet) {
    current = sheet;
    body.replaceChildren();
    catalog.sections.forEach((section,i) => {
      const details = element("details");
      details.open = i === 0;
      details.append(element("summary",section.label));
      section.fields.forEach(f => {
        const group = element("div");
        group.dataset.question = f.id;
        if (f.visibleWhen) {
          group.dataset.dep = f.visibleWhen.field;
          group.dataset.match = f.visibleWhen.equals;
        }
        if (f.type === "multiple") {
          group.append(element("strong",f.label));
          const choices = element("div");
          for (const option of f.options) {
            const label = element("label");
            label.className = "sheet-option";
            const box = element("input");
            box.type = "checkbox";
            box.dataset.key = f.id;
            box.value = option;
            box.checked = (sheet.answers[f.id] || []).includes(option);
            label.append(box,option);
            choices.append(label);
          }
          group.append(choices);
        } else if (f.type === "range") {
          group.append(element("strong",f.label));
          for (const part of [...f.components,"unidad"]) {
            addControl(group,f,f.id+"_"+part,part,part === "unidad" ? "text" : "number");
          }
        } else addControl(group,f,f.id,f.label,f.type);
        if (f.otherText) addControl(group,f,f.id+"_otro","Especificar otro","text").dataset.other = "";
        details.append(group);
      });
      body.append(details);
    });
    showApplicable();
    dialog.showModal();
    dialog.scrollTop = 0;
  }
  body.addEventListener("input", event => {
    const el = event.target;
    if (!el.dataset.key) return;
    const key = el.dataset.key;
    const value = el.type === "checkbox"
      ? [...el.closest("[data-question]").querySelectorAll("input:checked")].map(box => box.value)
      : el.value;
    if (value.length) current.answers[key] = value;
    else delete current.answers[key];
    current.status = "Borrador";
    showApplicable();
    save();
  });
  dialog.addEventListener("keydown", event => {
    if (event.key === "Enter" && event.target.tagName === "INPUT") event.preventDefault();
  });
  picker.onchange = () => {
    if (!picker.value) return;
    const sheet = {status:"Borrador",answers:{}};
    sheets.push(sheet);
    picker.value = "";
    save();
    openSheet(sheet);
  };
  dialog.querySelectorAll("[data-close]").forEach(button => button.onclick = () => dialog.close());
  dialog.querySelector("[data-complete]").onclick = () => {
    if (!Object.keys(current.answers).length) {
      body.querySelector("details").open = true;
      const first = body.querySelector("[data-key]");
      first.setCustomValidity("Ingresa los datos técnicos disponibles para completar la ficha.");
      first.reportValidity();
      first.setCustomValidity("");
      return;
    }
    current.status = "Completa";
    save();
    dialog.close();
  };
  dialog.onclose = () => {
    body.replaceChildren();
    renderList();
    store.form.dispatchEvent(new Event("flush-recovery"));
  };
  store.form.addEventListener("recovered", () => {
    sheets = JSON.parse(store.value || "[]");
    renderList();
  });
  renderList();
})();
