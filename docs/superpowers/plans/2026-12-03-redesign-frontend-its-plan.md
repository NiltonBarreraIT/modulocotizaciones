# Plan de implementación del rediseño progresivo de ITS Cotizaciones

> **Diseño aprobado:** `docs/superpowers/specs/2026-12-02-redesign-frontend-its-design.md`

**Objetivo:** transformar la interfaz Flask/Jinja existente en una mesa técnica-comercial orientada a prioridades, con navegación compacta, filtros progresivos, formularios estructurados y una identidad visual documental, sin cambiar reglas comerciales.

**Arquitectura:** mantener renderizado servidor con Jinja y mejora progresiva en `app.js`. Consolidar el sistema visual dentro de un único `theme.css`, organizado por capas. Cada fase comienza con una prueba de caracterización o regresión, cambia una superficie acotada y termina con pruebas automatizadas más revisión visual a 1440 × 900 y 390 × 844.

**Stack:** Python 3.12, Flask, Jinja, CSS nativo, JavaScript nativo, `unittest`, Ruff y el servidor aislado `scripts/run_validation_server.py`.

---

## Reglas de ejecución

- Trabajar en una rama o worktree aislado antes de modificar código.
- Conservar permisos, transiciones, cálculos, numeración, documentos y rutas existentes.
- No debilitar pruebas que verifican alcance por rol; sustituir aserciones frágiles por marcadores semánticos equivalentes.
- Usar `apply_patch` para cambios manuales y commits pequeños al final de cada tarea.
- No descargar fuentes desde el navegador. Si se incorpora IBM Plex Sans, versionar WOFF2 locales y licencia OFL; si no se puede hacer correctamente, usar el fallback aprobado `"Segoe UI", system-ui, sans-serif`.
- No introducir un framework CSS, iconos remotos ni una dependencia JavaScript.
- Tras cada fase: pruebas focalizadas, suite completa, captura escritorio/móvil y `git diff --check`.

## Tarea 1: Congelar la estructura visual como contrato

**Archivos:**

- Crear: `tests/test_frontend_design.py`
- Consultar: `templates/base.html`
- Consultar: `templates/dashboard.html`
- Consultar: `templates/index.html`
- Consultar: `templates/form.html`
- Consultar: `templates/detail.html`
- Consultar: `templates/admin_panel.html`

### Paso 1: Crear fixture aislado y ayudante de login

Crear `FrontendDesignTests(unittest.TestCase)` siguiendo el patrón de `tests/test_phase7.py`: `TemporaryDirectory`, `create_app(TESTING=True, DATABASE_PATH=..., UPLOAD_FOLDER=...)` y login por sesión CSRF.

### Paso 2: Escribir pruebas fallidas de los contratos nuevos

Añadir pruebas HTML para:

- `test_shell_has_compact_semantic_navigation`: espera `class="app-header"`, botón `data-nav-toggle`, panel `id="primary-navigation"`, `aria-expanded="false"` y menú de perfil que contiene la acción POST de salida.
- `test_dashboard_puts_operational_summary_before_commercial_summary`: comprueba que `data-dashboard-today` aparece antes que `data-commercial-summary` para admin/cotizador, y que el bloque operativo no se muestra a un vendedor cuando no corresponde.
- `test_quote_filters_have_progressive_controls_and_removal_links`: espera `data-filter-toggle`, `data-filter-panel` y un chip que conserva los filtros restantes.
- `test_request_form_has_three_named_sections`: espera `data-form-section="request"`, `contact` y `requirement`, además de la etiqueta “Persona de contacto”.
- `test_admin_panel_uses_module_list`: espera `admin-module-list` y ausencia de `admin-module-grid`.

### Paso 3: Ejecutar y confirmar RED

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_frontend_design -v
```

Esperado: fallos porque los nuevos marcadores aún no existen; ningún error de fixture.

### Paso 4: Registrar línea base completa

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

Guardar el conteo de pruebas aprobadas antes de cambiar plantillas.

### Paso 5: Commit

```powershell
git add tests/test_frontend_design.py
git commit -m "test: define frontend redesign contracts"
```

## Tarea 2: Consolidar fundaciones visuales

**Archivos:**

- Modificar: `cotizaciones/static/theme.css`
- Crear opcionalmente: `cotizaciones/static/fonts/IBMPlexSans-Regular.woff2`
- Crear opcionalmente: `cotizaciones/static/fonts/IBMPlexSans-Medium.woff2`
- Crear opcionalmente: `cotizaciones/static/fonts/IBMPlexSans-SemiBold.woff2`
- Crear opcionalmente: `cotizaciones/static/fonts/OFL.txt`
- Modificar: `tests/test_frontend_design.py`

### Paso 1: Añadir pruebas de assets y tokens

Comprobar en el CSS servido que existen los tokens aprobados:

- `--color-ink: #07334d`
- `--color-action: #0079ad`
- `--color-canvas: #edf3f6`
- `--color-warning: #a86400`
- `--color-danger: #b4232d`
- radios de control/panel y escala de espacio.

Si se incluyen fuentes, probar que cada URL responde 200 y que existe `OFL.txt`. Si falta cualquier archivo o licencia, probar que el CSS usa explícitamente el fallback y no contiene una URL remota.

### Paso 2: Ejecutar la prueba focalizada y confirmar RED

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_frontend_design.FrontendDesignTests.test_design_tokens_and_font_assets -v
```

### Paso 3: Reescribir `theme.css` por capas

Conservar las clases todavía usadas, pero ordenar el archivo así:

1. `@font-face` opcional y tokens.
2. Reset/base y tipografía.
3. Shell y layouts.
4. Controles y feedback.
5. Datos: tablas, badges, estados y línea vertical.
6. Componentes por superficie.
7. Responsive.
8. Movimiento reducido.

Eliminar las reglas antiguas minificadas de las primeras líneas solo después de trasladar cada selector aún utilizado. Cambios visuales centrales:

- fondo gris técnico plano;
- encabezado tinta ITS sin gradiente;
- radios 4/6 px;
- sombras solo para overlays;
- números tabulares en `.money`, folios y métricas;
- botones sin `translateY`;
- línea `.status-rail` con variantes `is-critical`, `is-attention`, `is-normal`;
- utilidades `.page-heading`, `.surface`, `.stack`, `.cluster`, `.visually-hidden`.

### Paso 4: Ejecutar pruebas

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_frontend_design -v
.\.venv\Scripts\python.exe -m ruff check .
git diff --check
```

### Paso 5: Commit

```powershell
git add cotizaciones/static/theme.css cotizaciones/static/fonts tests/test_frontend_design.py
git commit -m "style: establish ITS technical design system"
```

## Tarea 3: Implementar el shell y navegación responsive

**Archivos:**

- Modificar: `templates/base.html`
- Modificar: `templates/login.html`
- Modificar: `cotizaciones/static/app.js`
- Modificar: `cotizaciones/static/theme.css`
- Modificar: `tests/test_frontend_design.py`
- Modificar si corresponde: `tests/test_phase7.py`

### Paso 1: Añadir pruebas RED de navegación

Extender la prueba del shell para verificar:

- `<header class="app-header">` y `<nav id="primary-navigation">`;
- botón con `aria-controls` y `aria-expanded`;
- enlace activo mediante comparación con `request.endpoint` y `aria-current="page"`;
- salida sigue siendo formulario POST con CSRF;
- flashes tienen `role="status"` o `role="alert"` según categoría;
- el login utiliza una clase propia y no estilos inline.

### Paso 2: Reestructurar `base.html`

- Separar wordmark, botón de navegación, enlaces y menú de perfil.
- Mantener todos los destinos existentes según rol.
- Incluir rol y nombre dentro del control de perfil.
- Mover “Salir” dentro del panel de perfil sin cambiar el POST.
- Añadir un enlace “Saltar al contenido”.
- Añadir `id="main-content"` al `<main>`.
- Formatear la plantilla en múltiples líneas para que sea mantenible.

### Paso 3: Añadir mejora progresiva en `app.js`

Implementar un controlador acotado que:

- sincronice `aria-expanded` y `hidden`;
- cierre menú con Escape, clic exterior y activación de enlace;
- restaure foco al botón;
- no elimine destinos del DOM cuando JavaScript falla.

No mezclar este controlador con la lógica de actualización o cálculo comercial.

### Paso 4: Rediseñar login

Sustituir el `style` inline por `.login-layout` y `.login-panel`. Usar wordmark textual salvo que ya existan assets de marca verificables. En móvil mostrar una sola columna.

### Paso 5: Verificar

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_frontend_design tests.test_phase0 tests.test_phase7 -v
.\.venv\Scripts\python.exe scripts\run_validation_server.py --smoke-test
```

Revisión manual:

- 1440 × 900: enlaces visibles y activo inequívoco.
- 390 × 844: encabezado cerrado de 56–64 px; apertura/cierre por teclado.
- 200 % de zoom: navegación y salida accesibles.

### Paso 6: Commit

```powershell
git add templates/base.html templates/login.html cotizaciones/static/app.js cotizaciones/static/theme.css tests
git commit -m "feat: add compact responsive application shell"
```

## Tarea 4: Reordenar el dashboard alrededor del trabajo de hoy

**Archivos:**

- Modificar: `templates/dashboard.html`
- Modificar solo si el template lo requiere: `cotizaciones/dashboard.py`
- Modificar: `cotizaciones/static/theme.css`
- Modificar: `tests/test_frontend_design.py`
- Modificar: `tests/test_phase7.py`
- Modificar: `tests/test_role_scopes.py`

### Paso 1: Sustituir aserciones HTML frágiles

Antes de cambiar la plantilla, reemplazar divisiones por textos/cierres `</div>` en `test_phase7.py` y `test_role_scopes.py` por marcadores estables:

- `data-metric="year-quotes"`
- `data-metric="won"`
- `data-metric="win-rate"`
- `data-metric="active-business"`
- `data-seller-ranking`

Ejecutar y comprobar que las pruebas siguen verdes con el HTML actual después de añadir los marcadores mínimos.

### Paso 2: Escribir pruebas RED del nuevo orden

Verificar:

- bloque `data-dashboard-today` antes de prioridades y resumen comercial;
- cantidades de fuera de plazo, por asignar y por aprobar cuando corresponden al rol;
- ausencia del bloque operativo para vendedores si no tienen ese alcance;
- estado inicial único cuando no existen clientes/solicitudes relevantes;
- selector de año dentro de `data-commercial-summary`;
- métricas no interactivas no son `<a>`.

### Paso 3: Reestructurar `dashboard.html`

- Retirar “Vista general / Centro de gestión”.
- Crear franja “Hoy” con enlaces únicamente para conteos accionables.
- Situar prioridades en la columna dominante.
- Agrupar métricas comerciales en una banda compacta, no cuatro tarjetas flotantes.
- Mantener distribución y ranking como listas comparables.
- Mantener solicitudes recientes y sus permisos.
- Eliminar `<style>` interno y estilos inline; mover todo a `theme.css`.

Usar los datos ya entregados por `dashboard.py`. Añadir contexto nuevo solo si es indispensable para un enlace o estado inicial; no recalcular reglas en Jinja.

### Paso 4: Verificar lógica y roles

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_frontend_design tests.test_phase7 tests.test_role_scopes tests.test_phase3 -v
```

Revisar con datos vacíos y con fixtures de atrasos/ranking en ambos tamaños.

### Paso 5: Commit

```powershell
git add templates/dashboard.html cotizaciones/dashboard.py cotizaciones/static/theme.css tests
git commit -m "feat: make dashboard operational priorities first"
```

## Tarea 5: Hacer progresivos los filtros de solicitudes

**Archivos:**

- Modificar: `cotizaciones/quotes.py:524-629`
- Modificar: `templates/index.html`
- Modificar: `cotizaciones/static/app.js`
- Modificar: `cotizaciones/static/theme.css`
- Modificar: `tests/test_frontend_design.py`
- Modificar: `tests/test_phase2.py`
- Modificar: `tests/test_phase7.py`

### Paso 1: Probar URLs de eliminación de filtros

Agregar una función privada en `quotes.py`, por ejemplo `_filter_removal_urls(filters)`, y pruebas que verifiquen:

- al eliminar `cliente`, se conservan `vendedor`, `timing` y fechas;
- no se conserva `page` al cambiar filtros;
- valores se codifican mediante `url_for`, no concatenación manual;
- sin filtros activos no se renderiza la lista de chips.

Ejecutar la prueba y confirmar RED.

### Paso 2: Implementar contexto de filtros

Pasar al template:

- `active_filter_chips`: lista de `{key, label, value, remove_url}`;
- `has_secondary_filters`: booleano;
- texto de resultados con singular/plural correcto.

Mantener el diccionario `filters` actual para compatibilidad.

### Paso 3: Reestructurar `index.html`

- Mantener búsqueda general siempre visible.
- Añadir botón `data-filter-toggle` con conteo de filtros secundarios.
- Encerrar filtros secundarios en `data-filter-panel`.
- En móvil comenzar cerrado; en escritorio visible mediante CSS, sin depender de JS.
- Renderizar chips removibles y “Limpiar filtros”.
- Reducir columnas visibles agrupando cliente/requerimiento y responsable.
- Aplicar `status-rail` y etiqueta textual a cada registro.
- Mejorar el estado vacío con acción contextual.

### Paso 4: Controlador JS

Añadir un controlador independiente para el panel móvil de filtros: `aria-expanded`, `hidden` y conservación de comportamiento GET. No interceptar el envío del formulario.

### Paso 5: Verificar

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_frontend_design tests.test_phase2 tests.test_phase7 -v
```

Revisión visual:

- 390 × 844: búsqueda y botón Filtros antes del pliegue.
- Chips eliminan solo un filtro.
- Tabla convertida en fichas mantiene folio, cliente, estado, plazo y acción.

### Paso 6: Commit

```powershell
git add cotizaciones/quotes.py templates/index.html cotizaciones/static/app.js cotizaciones/static/theme.css tests
git commit -m "feat: add progressive quote filters"
```

## Tarea 6: Estructurar los formularios de solicitud

**Archivos:**

- Modificar: `templates/form.html`
- Modificar si se necesita presentación de errores: `cotizaciones/quotes.py`
- Modificar: `cotizaciones/static/theme.css`
- Modificar: `tests/test_frontend_design.py`
- Modificar: `tests/test_phase4.py`
- Modificar: `tests/test_clients.py`

### Paso 1: Probar secciones y vocabulario

Verificar que el formulario de nueva solicitud contiene tres `fieldset` o secciones con encabezados “Solicitud”, “Contacto” y “Requerimiento”; que el campo `client_contact_name` conserva su nombre técnico pero muestra “Persona de contacto”; y que ayudas redundantes no repiten “Obligatorio”.

### Paso 2: Reestructurar `form.html`

- Usar grupos semánticos con descripciones breves.
- Mantener names, IDs, tipos, límites, valores y atributos requeridos.
- Mantener el selector de cliente y sus reglas de cartera.
- Trasladar estilos inline a clases.
- Añadir `.form-actions`; hacerla sticky solo a alturas donde no tape contenido.
- Conservar “Registrar solicitud”, “Guardar cambios” y “Cancelar”.

### Paso 3: Mejorar errores sin cambiar validación

Solo si las rutas ya permiten recuperar valores sin cambio de contrato, renderizar resumen y errores junto al campo. Si esto exige convertir ampliamente `abort(400)` en un nuevo sistema de errores, separar esa mejora en una tarea posterior y conservar por ahora las respuestas actuales. No mezclar refactor de validación con el rediseño visual.

### Paso 4: Verificar

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_frontend_design tests.test_phase4 tests.test_clients tests.test_phase1 -v
```

Probar teclado, adjunto, estado sin clientes y zoom 200 %.

### Paso 5: Commit

```powershell
git add templates/form.html cotizaciones/static/theme.css cotizaciones/quotes.py tests
git commit -m "feat: structure request forms by user intent"
```

## Tarea 7: Convertir el detalle en expediente técnico

**Archivos:**

- Modificar: `templates/detail.html`
- Modificar: `templates/commercial_form.html`
- Modificar: `templates/version_detail.html`
- Modificar: `templates/conflict.html`
- Modificar: `templates/commercial_conflict.html`
- Modificar: `cotizaciones/static/theme.css`
- Modificar: `cotizaciones/static/app.js` solo si se requiere una indicación de scroll
- Modificar: `tests/test_frontend_design.py`
- Modificar: `tests/test_phase3.py`
- Modificar: `tests/test_phase5.py`
- Modificar: `tests/test_phase6.py`

### Paso 1: Añadir contratos de expediente

Probar que la página de detalle incluye:

- `data-quote-header` con folio, cliente, versión, etapa, estado comercial y plazo;
- grupos `data-action-group="content|workflow|document|secondary"` según permisos;
- historial `data-activity-timeline`;
- la tabla comercial mantiene `commercial-lines-table mobile-scroll-table` tras ejecutar JS;
- la versión afectada aparece en aprobación, rechazo y envío.

### Paso 2: Reestructurar cabecera y acciones

- Crear encabezado compacto con línea de estado.
- Mantener todos los formularios POST, CSRF y condiciones por rol.
- Agrupar acciones sin cambiar endpoints o valores ocultos.
- Hacer que aprobación/rechazo indiquen versión actual.
- Compactar actividad y conservar detalles expandibles.

### Paso 3: Ajustar formulario comercial y conflictos

- Mantener alta densidad y scroll horizontal explícito para líneas.
- Añadir texto accesible “Desplaza horizontalmente para comparar columnas” visible solo en móvil.
- Alinear cantidades, moneda y totales con números tabulares.
- Aplicar el mismo encabezado documental a versiones y conflictos.

### Paso 4: Verificar flujos sensibles

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_frontend_design tests.test_phase3 tests.test_phase5 tests.test_phase6 tests.test_phase2 -v
```

Revisar visualmente borrador, revisión, aprobación, rechazo, envío, conflicto y móvil.

### Paso 5: Commit

```powershell
git add templates/detail.html templates/commercial_form.html templates/version_detail.html templates/conflict.html templates/commercial_conflict.html cotizaciones/static tests
git commit -m "feat: present quotes as technical commercial records"
```

## Tarea 8: Reordenar administración y superficies secundarias

**Archivos:**

- Modificar: `templates/admin_panel.html`
- Modificar: `templates/clients.html`
- Modificar: `templates/client_edit.html`
- Modificar: `templates/users.html`
- Modificar: `templates/user_edit.html`
- Modificar: `templates/catalogs.html`
- Modificar: `templates/import.html`
- Modificar: `templates/import_preview.html`
- Modificar: `templates/approvals.html`
- Modificar: `templates/change_password.html`
- Modificar: `cotizaciones/static/theme.css`
- Modificar: `tests/test_frontend_design.py`
- Modificar: `tests/test_phase7.py`
- Modificar: `tests/test_clients.py`

### Paso 1: Escribir pruebas de estructura

Esperar una lista de módulos con grupos “Configuración” y “Datos”, conteos existentes y destinos actuales. Verificar que clientes, usuarios y catálogos aparecen antes que importación/exportación.

### Paso 2: Cambiar panel administrativo

- Sustituir `admin-module-grid` y abreviaturas decorativas por filas funcionales.
- Mantener título, descripción, cantidad y acción.
- Usar “Acceso de administrador” como contexto textual discreto, no eyebrow en mayúsculas.

### Paso 3: Aplicar componentes comunes

Migrar las demás pantallas a `.page-heading`, `.surface`, `.data-table`, `.form-section`, `.empty-state` y `.form-actions`. No alterar campos, rutas o permisos.

### Paso 4: Verificar

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_frontend_design tests.test_phase7 tests.test_clients tests.test_phase1 -v
```

### Paso 5: Commit

```powershell
git add templates cotizaciones/static/theme.css tests
git commit -m "style: unify administration and secondary screens"
```

## Tarea 9: Completar estados vacíos y mensajes

**Archivos:**

- Modificar: `templates/dashboard.html`
- Modificar: `templates/index.html`
- Modificar: plantillas secundarias que todavía usen celdas vacías genéricas
- Modificar: `templates/base.html`
- Modificar: `cotizaciones/static/theme.css`
- Modificar: `tests/test_frontend_design.py`

### Paso 1: Probar estados diferenciados

Crear casos para:

- instalación sin clientes/solicitudes: secuencia `Crear cliente → asignar vendedor → registrar solicitud`;
- filtros sin resultados: explicación y enlace para limpiar;
- lista sin datos pero sin filtros: acción de creación cuando el rol puede crear;
- flash de éxito y error con rol ARIA adecuado.

### Paso 2: Implementar copy consistente

Usar verbos de interfaz coherentes con acciones existentes. Evitar “No hay…” sin salida. No añadir humor, disculpas o mensajes promocionales.

### Paso 3: Verificar

```powershell
.\.venv\Scripts\python.exe -m unittest tests.test_frontend_design -v
```

### Paso 4: Commit

```powershell
git add templates cotizaciones/static/theme.css tests/test_frontend_design.py
git commit -m "feat: make empty and feedback states actionable"
```

## Tarea 10: Endurecimiento visual, accesible y funcional

**Archivos:**

- Modificar según hallazgos: `cotizaciones/static/theme.css`
- Modificar según hallazgos: `cotizaciones/static/app.js`
- Modificar según hallazgos: `templates/*.html`
- Modificar: `tests/test_frontend_design.py`
- Modificar: `README.md`

### Paso 1: Ejecutar calidad automatizada completa

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts\run_validation_server.py --smoke-test
git diff --check
```

No continuar hasta obtener cero fallos.

### Paso 2: Revisión visual sistemática

Arrancar la instancia aislada:

```powershell
.\.venv\Scripts\python.exe scripts\run_validation_server.py --port 5055
```

Revisar login, dashboard, solicitudes, nueva solicitud, detalle, formulario comercial, aprobaciones y administración en:

- 1440 × 900;
- 390 × 844;
- 200 % de zoom;
- `prefers-reduced-motion: reduce`;
- navegación completa solo con teclado.

Comprobar explícitamente:

- cabecera móvil ≤ 64 px cerrada;
- búsqueda y botón Filtros antes del primer pliegue;
- foco nunca oculto por barra sticky;
- contraste suficiente;
- sin scroll horizontal global;
- scroll horizontal explícito solo en líneas comerciales;
- estados con texto además de color;
- ningún elemento no interactivo parece clicable.

### Paso 3: Corregir y repetir

Por cada defecto, añadir primero una aserción automatizable cuando sea razonable; después corregir CSS/template/JS y repetir el comando focalizado más la suite completa.

### Paso 4: Actualizar documentación

En `README.md`, documentar:

- estructura del sistema visual;
- fuente local o fallback elegido;
- tamaños usados para validación responsive;
- comando del servidor aislado para futuras revisiones.

### Paso 5: Revisión de alcance

```powershell
git diff --stat
git diff -- cotizaciones templates tests README.md
```

Confirmar que no existen cambios en migraciones, esquema, cálculos, generación documental o permisos salvo los estrictamente necesarios para presentar datos ya existentes.

### Paso 6: Commit final

```powershell
git add README.md cotizaciones/static templates tests
git commit -m "test: verify responsive accessible frontend redesign"
```

## Verificación final de entrega

Ejecutar desde un checkout limpio:

```powershell
.\.venv\Scripts\python.exe -m ruff check .
.\.venv\Scripts\python.exe -m ruff format --check .
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe scripts\run_validation_server.py --smoke-test
git status --short
```

La implementación está lista para revisión solo si todos los comandos pasan, las capturas cumplen ambos tamaños y el diff no contiene cambios fuera del alcance aprobado.
