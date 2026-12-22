(() => {
  const link = document.querySelector(".profile-menu-action");
  const panel = document.querySelector("#help-panel");
  if (!link || !panel) return;

  const tour = document.querySelector(".welcome-tour");
  if (tour) {
    const steps = [...tour.querySelectorAll("li")];
    const title = tour.querySelector("h2");
    const next = tour.querySelector("[data-tour-next]");
    const back = tour.querySelector("[data-tour-back]");
    const exit = tour.querySelector("[data-tour-exit]");
    const text = tour.querySelector("[data-tour-text]");
    let index = -1;
    let target;
    function show(n) {
      target?.classList.remove("tour-highlight");
      index = n;
      const step = steps[n];
      tour.hidden = false;
      tour.querySelector("[data-intro]").hidden = true;
      title.textContent = (n+1) + " de " + steps.length + ". " + step.dataset.title;
      text.textContent = step.textContent;
      text.hidden = false;
      back.hidden = n === 0;
      next.textContent = n === steps.length-1 ? "Terminar" : "Siguiente";
      target = document.querySelector(step.dataset.target);
      target?.classList.add("tour-highlight");
      title.focus({preventScroll:true});
      tour.scrollIntoView({block:"center"});
    }
    async function finish() {
      target?.classList.remove("tour-highlight");
      next.disabled = back.disabled = exit.disabled = true;
      try {
        const response = await fetch(tour.dataset.finish,{
          method:"POST", body:new URLSearchParams({csrf:tour.dataset.token})
        });
        if (!response.ok || response.redirected || !(await response.json()).saved) throw new Error();
        tour.hidden = true;
        link.focus();
      } catch {
        tour.querySelector("[data-tour-error]").textContent = "No se pudo guardar tu preferencia. Puedes seguir trabajando y volver a intentarlo.";
      } finally {
        next.disabled = back.disabled = exit.disabled = false;
      }
    }
    next.addEventListener("click",()=>index+1 === steps.length ? finish() : show(index+1));
    back.addEventListener("click",()=>show(index-1));
    exit.addEventListener("click",finish);
    tour.addEventListener("replay",()=>show(0));
    const url = new URL(location.href);
    if (url.searchParams.get("tour") === "1") {
      url.searchParams.delete("tour");
      history.replaceState(null,"",url);
      show(0);
    } else tour.hidden = tour.dataset.welcome !== "yes";
  }

  const normalize = value => value.normalize("NFD").replace(/[\u0300-\u036f]/g,"").toLowerCase();
  function prepare(root) {
    const input = root.querySelector("input");
    const articles = [...root.querySelectorAll("[data-topic]")];
    const empty = root.querySelector("[data-help-empty]");
    const search = () => {
      const words = normalize(input.value).trim().split(/\s+/);
      for (const item of articles) {
        const text = normalize(item.textContent);
        item.hidden = !words.every(word => text.includes(word));
      }
      empty.hidden = articles.some(item=>!item.hidden);
    };
    input.addEventListener("input",search);
    root.querySelector("[data-replay]").addEventListener("click",event=>{
      if (tour) {
        event.preventDefault();
        panel.close();
        tour.dispatchEvent(new Event("replay"));
      } else if (document.querySelector("[data-recovery-state]")) {
        event.preventDefault();
        window.open(event.currentTarget.href,"_blank","noopener");
      }
    });
    if (root.closest(".help-page")) return;
    let key = ({
      "dashboard.dashboard":"home","quotes.create":"new","quotes.edit":"recover",
      "quotes.index":"search","quotes.detail":"progress","quotes.notifications":"alerts",
      "commercial.commercial_form":"offer","dashboard.approvals":"approve",
      "commercial.version_detail":"progress"
    })[link.dataset.context];
    if (link.dataset.context.startsWith("admin.")) key = "admin";
    const requestStep = document.querySelector(".request-progress [aria-current]");
    const offer = document.querySelector("[data-commercial-form]");
    const tip = root.querySelector("[data-context-tip]");
    let hint;
    if (requestStep) {
      const n = [...requestStep.parentElement.children].indexOf(requestStep);
      hint = [
        "El vendedor y la fecha se completan automáticamente. Solo indica una fecha límite si existe un compromiso.",
        "Si eliges un contacto guardado, sus datos se completarán solos. Comprueba el correo antes de avanzar.",
        "Describe lo que necesita el cliente e informa si el negocio es compartido y quién brindó apoyo técnico PM."
      ][n];
      if (n === 2) key = "files";
    } else if (offer) {
      hint = [
        "Comprueba que el pedido coincida con lo que solicitó el cliente.",
        "Usa Duplicar para agregar una línea similar. Revisa la descripción y la cantidad de la copia.",
        "El precio unitario es el valor por una unidad. Un descuento de 10 % sobre 10.000 deja 9.000.",
        "Completa las condiciones de pago y entrega. La colaboración ya fue informada por el vendedor en la solicitud.",
        "Comprueba los importes. Guardar crea una nueva versión. La aprobación se solicita después."
      ][Number(offer.dataset.current)-1];
    } else if (document.querySelector(".quote-guide")) {
      hint = document.querySelector(".quote-guide p")?.textContent;
      if (document.querySelector("#information-response")) key="reply";
      else if (document.querySelector("#offer-deliveries")) key="pdf";
    }
    if (document.querySelector("[data-recovery-choice]:not([hidden])")) {
      key = "recover";
      hint = "Hay una copia pendiente. Comprueba sus datos antes de descartarla.";
    }
    if (hint) { tip.textContent = hint; tip.hidden = false; }
    const current = articles.find(item=>item.dataset.topic===key);
    if (current) {
      current.parentElement.prepend(current);
      current.open = true;
    }
  }
  const page = document.querySelector(".help-page [data-help-topics]");
  if (page) prepare(page);
  if (!panel.showModal) return;

  const content = panel.querySelector("[data-help-content]");
  panel.querySelector("[data-close-help]").addEventListener("click",()=>panel.close());
  let controller;
  panel.addEventListener("close",()=>controller?.abort());
  link.addEventListener("click",async event=>{
    if (event.ctrlKey || event.metaKey || event.shiftKey) return;
    event.preventDefault();
    panel.showModal();
    content.textContent="Cargando ayuda…";
    controller = new AbortController();
    const signal = controller.signal;
    try {
      const response = await fetch(link.href+"?panel=1",{signal});
      if (response.redirected || !response.ok) throw new Error();
      const html = await response.text();
      if (signal.aborted) return;
      content.innerHTML=html;
      prepare(content.querySelector("[data-help-topics]"));
      panel.scrollTop=0;
    } catch {
      if (!signal.aborted) content.textContent="No se pudo cargar la ayuda. Comprueba tu conexión y vuelve a abrirla.";
    }
  });
})();
