(() => {
  const table = document.querySelector("#request-table");
  const toggle = document.querySelector("[data-columns]");
  if (toggle) {
    function setColumns(expanded) {
      table.classList.toggle("compact-list", !expanded);
      toggle.setAttribute("aria-expanded", String(expanded));
      toggle.textContent = expanded ? "Mostrar menos columnas" : "Mostrar todas las columnas";
    }
    setColumns(false);
    toggle.hidden = false;
    toggle.addEventListener("click", () => setColumns(table.classList.contains("compact-list")));
  }

  const search = document.querySelector("#q[data-clients]");
  const results = document.querySelector("#client-matches");
  if (!search || !results) return;
  let timer;
  let controller;
  search.addEventListener("input", () => {
    clearTimeout(timer);
    controller?.abort();
    results.replaceChildren();
    const query = search.value.trim();
    if (query.length < 2 || !/\p{L}/u.test(query)) return;
    timer = setTimeout(async () => {
      controller = new AbortController();
      const url = new URL(search.dataset.clients, location.origin);
      url.searchParams.set("q", query);
      try {
        const response = await fetch(url, {signal: controller.signal});
        if (!response.ok || !response.headers.get("content-type")?.includes("json")) return;
        const names = await response.json();
        if (query === search.value.trim()) {
          results.replaceChildren(...names.map(name => new Option(name, name)));
        }
      } catch (error) {
        // Suggestions are optional. The search form still works offline once reconnected.
        if (error.name !== "AbortError") results.replaceChildren();
      }
    }, 250);
  });
})();
