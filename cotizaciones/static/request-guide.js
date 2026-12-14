(() => {
  const progress = document.querySelector(".request-progress");
  if (!progress) return;
  const form = progress.closest("form");
  const steps = [...form.querySelectorAll("[data-form-section]")];
  const back = form.querySelector("[data-back]");
  const next = form.querySelector("[data-next]");
  const save = form.querySelector("[data-save]");
  const cancel = form.querySelector(".form-actions a");
  back.before(cancel);
  let current = 0;
  let changed = false;

  function show(index, focus = true) {
    current = index;
    steps.forEach((section, i) => {
      section.hidden = i !== index;
      const item = progress.children[i];
      item.classList.toggle("done", i < index);
      if (i === index) item.setAttribute("aria-current", "step");
      else item.removeAttribute("aria-current");
    });
    back.hidden = index === 0;
    next.hidden = index === steps.length - 1;
    next.textContent = index === 0 ? "Continuar al contacto" : "Continuar al pedido";
    save.hidden = !next.hidden;
    if (focus) {
      steps[index].querySelector("h2").focus({preventScroll: true});
      progress.scrollIntoView({block: "start"});
    }
  }

  steps.forEach((section, i) => {
    const heading = section.querySelector("h2");
    heading.tabIndex = -1;
    heading.setAttribute("aria-label", `Paso ${i + 1} de ${steps.length}. ${heading.textContent}`);
  });
  const description = form.elements.descripcion;
  function validateDescription() {
    description.setCustomValidity(description.value.trim() ? "" : "Escribe qué necesita cotizar el cliente.");
  }
  description.addEventListener("input", validateDescription);
  function advance() {
    validateDescription();
    const invalid = steps[current].querySelector(":invalid");
    if (invalid) return invalid.reportValidity();
    show(current + 1);
  }
  back.addEventListener("click", () => show(current - 1));
  next.addEventListener("click", advance);
  form.addEventListener("input", () => { changed = true; });
  cancel.addEventListener("click", event => {
    if (!form.dataset.recovery && changed && !confirm("¿Salir sin guardar? Se perderán los datos de esta solicitud.")) event.preventDefault();
  });
  form.addEventListener("submit", event => {
    validateDescription();
    if (save.hidden || !form.checkValidity()) {
      event.preventDefault();
      if (save.hidden) return advance();
      const invalid = form.querySelector(":invalid");
      show(steps.findIndex(section => section.contains(invalid)));
      invalid.reportValidity();
    }
  });
  form.closest(".panel").classList.add("guided-request");
  progress.hidden = false;
  show(0, false);
  form.noValidate = true;
})();
