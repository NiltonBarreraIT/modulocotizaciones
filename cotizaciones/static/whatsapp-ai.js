const suggest = document.querySelector("[data-ai]");
suggest.addEventListener("click", async () => {
  const field = document.querySelector("#wa-value");
  const output = document.querySelector("#wa-suggestion");
  if (!field.reportValidity()) return;
  suggest.disabled = true;
  output.textContent = "Preparando sugerencia…";
  try {
    const response = await fetch(suggest.dataset.ai, {method:"POST", body:new FormData(suggest.form)});
    if (!response.ok) throw new Error();
    const {suggestion} = await response.json();
    const apply = document.createElement("button");
    apply.type = "button";
    apply.textContent = "Usar sugerencia";
    apply.onclick = () => { field.value = suggestion; output.replaceChildren(); field.focus(); };
    output.replaceChildren(suggestion, document.createElement("br"), apply);
  } catch {
    output.textContent = "No se pudo generar la sugerencia. Puedes continuar con tu texto.";
  } finally { suggest.disabled = false; }
});
