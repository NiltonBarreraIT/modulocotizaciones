(() => {
  document.addEventListener("submit", event => {
    const form = event.target;
    if (event.defaultPrevented || form.method !== "post" || form.target === "_blank") return;
    if (form.dataset.sending) {
      event.preventDefault();
      return;
    }
    if (form.hasAttribute("data-confirm-removal") &&
        !confirm("¿Quitar el archivo del borrador? Para recuperarlo tendrás que volver a subirlo.")) {
      event.preventDefault();
      return;
    }
    form.dataset.sending = "true";
    form.setAttribute("aria-busy", "true");
  });
  window.addEventListener("pageshow", () => {
    document.querySelectorAll("form[data-sending]").forEach(form => {
      delete form.dataset.sending;
      form.removeAttribute("aria-busy");
    });
  });
})();
