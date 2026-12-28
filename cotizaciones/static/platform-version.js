(() => {
  const currentVersion = document.body.dataset.platformVersion;
  const versionUrl = document.body.dataset.platformVersionUrl;
  if (!currentVersion || !versionUrl) return;

  let hasUnsavedChanges = false;
  let isNavigating = false;
  let checking = false;
  let timer;
  let notice;
  const intervalMs = 60000;

  const editable = (element) =>
    element instanceof Element &&
    element.matches("input:not([type='hidden']):not([readonly]), select, textarea");

  document.addEventListener("input", (event) => {
    if (editable(event.target)) hasUnsavedChanges = true;
  });
  document.addEventListener("change", (event) => {
    if (editable(event.target)) hasUnsavedChanges = true;
  });
  document.addEventListener("submit", () => {
    isNavigating = true;
  });

  const showNotice = (latestVersion) => {
    if (notice) return;
    notice = document.createElement("div");
    notice.className = "flash platform-update-notice";
    notice.setAttribute("role", "status");
    const message = document.createElement("span");
    message.textContent = `Hay una nueva versión de la plataforma (${latestVersion}).`;
    const button = document.createElement("button");
    button.type = "button";
    button.textContent = "Actualizar ahora";
    button.addEventListener("click", () => {
      if (
        hasUnsavedChanges &&
        !window.confirm("Hay cambios sin guardar. ¿Actualizar y descartarlos?")
      ) return;
      window.location.reload();
    });
    notice.append(message, button);
    document.querySelector("main")?.prepend(notice);
  };

  const checkVersion = async () => {
    if (document.hidden || isNavigating || checking) return;
    checking = true;
    try {
      const response = await fetch(versionUrl, {
        cache: "no-store",
        headers: { Accept: "application/json" },
        signal: AbortSignal.timeout(10000),
      });
      if (!response.ok) return;
      const latestVersion = (await response.json()).version;
      if (typeof latestVersion !== "string" || latestVersion === currentVersion) {
        return;
      }
      if (hasUnsavedChanges) showNotice(latestVersion);
      else {
        isNavigating = true;
        window.location.reload();
      }
    } catch (_error) {
      // A temporary connection error should not interrupt the user's work.
    } finally {
      checking = false;
    }
  };

  const schedule = () => {
    window.clearInterval(timer);
    if (!document.hidden) timer = window.setInterval(checkVersion, intervalMs);
  };
  document.addEventListener("visibilitychange", () => {
    schedule();
    if (!document.hidden) checkVersion();
  });
  window.addEventListener("pageshow", () => checkVersion());
  schedule();
})();
