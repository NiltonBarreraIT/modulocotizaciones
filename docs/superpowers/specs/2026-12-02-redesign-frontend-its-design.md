# Diseño del rediseño progresivo de ITS Cotizaciones

**Fecha:** 2 de diciembre de 2026  
**Estado:** Aprobado el 3 de diciembre de 2026  
**Alcance:** Experiencia web Flask/Jinja existente, sin alterar reglas comerciales

## 1. Intención

ITS Cotizaciones es una herramienta interna para vendedores, cotizadores y administradores. Su trabajo principal no es presentar una marca al público, sino ayudar a registrar solicitudes, atender plazos, preparar ofertas, aprobar versiones y seguir resultados sin perder contexto.

El rediseño debe convertir la interfaz actual —visualmente cercana a un dashboard SaaS genérico— en una **mesa técnica-comercial**: precisa, documental, sobria y orientada a decisiones. La experiencia debe hacer evidente qué requiere atención hoy, conservar la densidad necesaria para usuarios frecuentes y mantener una relación visual reconocible con las ofertas comerciales ITS.

## 2. Usuarios y trabajos principales

### Vendedor

- Registrar una solicitud correctamente y con el menor esfuerzo posible.
- Consultar su cartera, el avance de solicitudes y los resultados asignados.
- Entender qué información falta y qué ocurrirá después de cada acción.

### Cotizador

- Identificar solicitudes pendientes, atrasadas o próximas a vencer.
- Tomar una solicitud y transformar el requerimiento en una oferta comercial.
- Trabajar con líneas, montos, condiciones, adjuntos y versiones sin perder contexto.

### Administrador

- Asignar trabajo, revisar aprobaciones y resolver excepciones.
- Supervisar operación y desempeño comercial.
- Administrar usuarios, clientes, catálogos e importaciones.

## 3. Objetivos

- Priorizar trabajo accionable antes que métricas históricas.
- Reducir el espacio ocupado por navegación, filtros y encabezados, especialmente en móvil.
- Crear una jerarquía visual distinta para acciones, datos, estados y contenido documental.
- Reservar el color para comunicar estado y acción, no como decoración general.
- Unificar tipografía, espaciado, controles, tablas, estados vacíos y retroalimentación.
- Mantener accesibilidad por teclado, contraste, movimiento reducido y responsive.
- Ejecutar el cambio por etapas verificables, manteniendo el sistema utilizable.

## 4. No objetivos

- Cambiar reglas de negocio, permisos, roles o transiciones de estado.
- Modificar cálculos, numeración, generación DOCX/PDF o persistencia.
- Añadir integraciones, autenticación empresarial o funcionalidades nuevas.
- Convertir la aplicación en una SPA o sustituir Flask/Jinja.
- Rediseñar la plantilla corporativa de la oferta comercial.
- Incorporar gráficos decorativos que no permitan una decisión concreta.

## 5. Antiobjetivos

El rediseño se considerará fallido si:

- Parece una plantilla SaaS intercambiable con tarjetas, gradientes y sombras uniformes.
- Oculta información operativa importante para obtener una apariencia minimalista.
- Depende solo del color para distinguir estados.
- Hace que tareas frecuentes requieran más navegación o más desplazamiento.
- introduce una segunda identidad que compite con los documentos comerciales ITS.
- Rompe la experiencia de teclado, lectura móvil o movimiento reducido existente.

## 6. Enfoques considerados

### A. Rediseño progresivo — elegido

Se establece primero el sistema visual y la navegación; luego se migran dashboard, solicitudes, formularios, detalle y administración. Cada etapa termina con revisión responsive y regresión funcional.

**Ventajas:** reduce riesgo, permite validar la dirección con pantallas reales y mantiene el producto utilizable.  
**Costo:** durante la migración pueden coexistir temporalmente superficies antiguas y nuevas.

### B. Dashboard y móvil primero

Ataca navegación, prioridades, dashboard y filtros móviles antes de definir todo el sistema.

**Ventajas:** mejora rápida de los problemas más visibles.  
**Costo:** eleva la probabilidad de rehacer componentes cuando se aborden formularios y detalle.

### C. Rediseño integral en una sola entrega

Reestructura todas las plantillas y estilos al mismo tiempo.

**Ventajas:** coherencia visual inmediata.  
**Costo:** mayor superficie de regresión y revisión difícil de aislar.

Se elige **A** porque el proyecto ya es funcional, contiene flujos sensibles y necesita una evolución controlada, no una sustitución total.

## 7. Concepto visual

### Expediente técnico comercial

La interfaz toma su vocabulario de una oferta comercial: folios claros, estados visibles, reglas que separan información, columnas alineadas y jerarquía documental. No imita literalmente una hoja impresa; usa esa disciplina para organizar una aplicación interactiva.

La decisión visual memorable será una **línea de estado vertical** presente en filas prioritarias, solicitudes y cabeceras de expediente. Su color y patrón acompañan siempre una etiqueta textual. El resto de la interfaz será plano y contenido.

## 8. Sistema de diseño compacto

### 8.1 Color

| Token | Valor | Uso |
|---|---:|---|
| Tinta ITS | `#07334D` | Texto principal, navegación y estructura |
| Azul de acción | `#0079AD` | Enlaces, botones primarios y foco |
| Papel | `#FFFFFF` | Superficie principal |
| Gris técnico | `#EDF3F6` | Fondo de página y áreas secundarias |
| Ámbar operativo | `#A86400` | Pendiente, próximo a vencer, atención |
| Rojo crítico | `#B4232D` | Atraso, rechazo y error |

Los estados positivos usarán verde `#14754F`, ya existente, pero no formará parte de la decoración general. Todos los estados tendrán texto o icono además de color.

### 8.2 Tipografía

- **IBM Plex Sans**, autoalojada, como familia única de interfaz. Su origen técnico y sus formas legibles se ajustan al carácter industrial/documental de ITS.
- Pesos previstos: 400 para lectura, 500 para controles, 600 para títulos y acciones, 700 solo para cifras o alertas críticas.
- Números tabulares para folios, montos, fechas, tiempos y métricas.
- Escala recomendada: 12, 14, 16, 20, 26 y 34 px.
- Texto de lectura limitado normalmente a 72 caracteres por línea.
- Etiquetas en sentence case; se eliminan kickers en mayúsculas que no aporten estructura.

Si autoalojar IBM Plex Sans no fuera viable por restricciones de distribución, se usará `Segoe UI` explícitamente y se conservará el resto de la escala. No se dependerá de una fuente remota.

### 8.3 Forma, profundidad y espaciado

- Radios: 4 px para controles, 6 px para paneles y 999 px únicamente para badges compactos.
- Sombras solo para elementos superpuestos: menú móvil, diálogo, popover o aviso flotante.
- Paneles normales definidos por fondo, separación y reglas de 1 px, no por elevación.
- Escala espacial base: 4, 8, 12, 16, 24, 32 y 48 px.
- La densidad puede variar por contexto: cómoda en formularios, compacta en tablas y operación.

### 8.4 Movimiento

- Sin animaciones de entrada por sección.
- Transiciones de 120–160 ms solo para foco, expansión, confirmación y cambio de estado.
- Sin elevación automática de tarjetas o métricas no interactivas.
- `prefers-reduced-motion` seguirá desactivando movimiento no esencial.

## 9. Arquitectura visual y responsive

### 9.1 Escritorio

La aplicación mantiene una barra superior compacta. El contenido se alinea a la izquierda y usa el ancho disponible según el trabajo: máximo moderado para formularios y mayor amplitud para tablas y detalle comercial.

```text
┌ ITS Cotizaciones   Buscar solicitudes    Inicio  Solicitudes  Perfil ┐
├───────────────────────────────────────────────────────────────────────┤
│ contexto / título de página                         acción principal │
├───────────────────────────────────────────────────────────────────────┤
│ contenido de trabajo                                                  │
└───────────────────────────────────────────────────────────────────────┘
```

- Navegación principal visible en escritorio.
- Perfil agrupa nombre, rol y salida.
- La búsqueda global puede incorporarse solo si utiliza la búsqueda existente de solicitudes; no se añadirá un backend nuevo como parte del rediseño.
- Las acciones destructivas o de cambio de estado permanecen cerca del contexto al que afectan.

### 9.2 Móvil

```text
┌ ITS Cotizaciones                         Perfil/Menu ┐
├─────────────────────────────────────────────────────┤
│ título                                      acción  │
│ contenido                                           │
└─────────────────────────────────────────────────────┘
```

- Cabecera de 56–64 px; no apila todos los enlaces.
- Menú desplegable accesible, accionado por botón con nombre visible para lectores de pantalla.
- El botón principal puede ocupar el ancho disponible, sin duplicarse en varias zonas.
- Tablas generales se presentan como registros apilados; la tabla de líneas comerciales conserva desplazamiento horizontal porque su comparación por columnas es esencial.
- Controles táctiles con área mínima de 44 × 44 px.

## 10. Diseño por superficie

### 10.1 Acceso

- Mantener formulario corto y centrado, pero incorporar el identificador visual real de ITS disponible en la plantilla comercial, si puede reutilizarse legal y técnicamente.
- Eliminar el gran vacío sin función mediante una composición 40/60 en escritorio: contexto de producto sobrio a la izquierda y acceso a la derecha.
- En móvil mostrar únicamente marca, propósito breve y formulario.
- Mantener mensajes de error específicos y próximos a los campos cuando corresponda.

### 10.2 Navegación

- Barra de fondo Tinta ITS, sin gradiente.
- Estado activo visible por posición, peso y regla inferior; no solo por cambio de color.
- “Salir” deja de competir como botón principal y pasa al menú de perfil.
- Indicador de aprobaciones permanece junto a “Aprobaciones” con cantidad y texto accesible.

### 10.3 Dashboard

El dashboard deja de abrir con un saludo genérico y comienza con trabajo accionable.

```text
┌ Hoy: 2 fuera de plazo · 4 por asignar · 3 por aprobar       [Revisar] ┐
├──────────────────────────────────┬─────────────────────────────────────┤
│ Prioridades                      │ Resumen comercial 2026              │
│ línea | folio | cliente | plazo  │ adjudicadas · tasa · cartera       │
├──────────────────────────────────┴─────────────────────────────────────┤
│ Solicitudes recientes                                                  │
└─────────────────────────────────────────────────────────────────────────┘
```

- La franja “Hoy” solo muestra categorías disponibles para el rol.
- “Prioridades” ocupa el área dominante y ordena por gravedad y vencimiento.
- Métricas comerciales se agrupan en una composición compacta, sin cuatro tarjetas idénticas.
- Distribución y top de vendedores se conservan como listas comparables, no como decoración.
- El selector de año permanece asociado al bloque comercial, no al dashboard completo.
- Los módulos ausentes se omiten o se resumen en un único estado inicial guiado.

### 10.4 Solicitudes y filtros

- Encabezado con título, cantidad redactada correctamente y acción “Nueva solicitud”.
- Escritorio: búsqueda general visible; filtros secundarios en una fila compacta expandible.
- Móvil: búsqueda y botón “Filtros” visibles; el resto se abre en panel. Los filtros aplicados aparecen como chips removibles y se ofrece “Limpiar filtros”.
- La tabla prioriza: estado/urgencia, folio, cliente/requerimiento, responsable, plazo y acción.
- La fecha y otros detalles secundarios pueden agruparse dentro del registro sin aumentar columnas.
- La línea de estado vertical distingue atrasada, atención y normal, acompañada de etiqueta textual.
- El estado vacío dice por qué no hay resultados y ofrece limpiar filtros o crear una solicitud, según el caso.

### 10.5 Nueva solicitud y edición

El formulario se divide en tres secciones semánticas:

1. **Solicitud:** fecha, vendedor, cliente y fecha límite.
2. **Contacto:** persona de contacto, correo y teléfono.
3. **Requerimiento:** descripción y adjunto.

- “Nombre del cliente” cambia visualmente a “Persona de contacto”; el nombre corporativo sigue siendo el selector “Cliente”.
- Campos requeridos se identifican de manera consistente, sin repetir “Obligatorio” en cada ayuda.
- Ayudas explican decisiones o consecuencias, no reformulan la etiqueta.
- Acción primaria y cancelar se mantienen visibles al final; en formularios largos se permite una barra de acciones sticky que no tape contenido.
- Errores se presentan en resumen y junto al campo correspondiente.

### 10.6 Detalle y oferta comercial

- Cabecera de expediente con folio, cliente, estado operativo, estado comercial, versión y plazo.
- Acciones se agrupan por intención: editar contenido, gestionar flujo, emitir documento y acciones auxiliares.
- Línea de tiempo de actividad más compacta, con diferencias expandibles.
- Datos comerciales y líneas conservan alta densidad; los totales permanecen alineados y usan números tabulares.
- En móvil, resumen y acciones se apilan; la tabla de líneas mantiene desplazamiento horizontal con indicación visible.
- Rechazo, aprobación y envío muestran claramente qué versión será afectada.

### 10.7 Administración

- Reemplazar la cuadrícula de tarjetas idénticas por una lista de módulos con título, descripción corta, cantidad y acción.
- Priorizar configuración necesaria para comenzar: clientes, usuarios/carteras y catálogos.
- Importar y exportar se agrupan como “Datos”.
- Mantener señalización de acceso restringido solo cuando ayude a entender permisos; no como eyebrow decorativo.

### 10.8 Estados vacíos, éxito y error

- Instalación inicial: una única guía con secuencia real `Crear cliente → asignar vendedor → registrar solicitud`.
- Lista filtrada vacía: explicar que los filtros no devolvieron resultados y ofrecer limpiarlos.
- Error: indicar qué ocurrió y cómo continuar; evitar disculpas vagas.
- Éxito: usar el mismo verbo que la acción (`Guardar cambios` → `Cambios guardados`).
- Los mensajes temporales deben tener roles ARIA apropiados y no depender solo de color.

## 11. Estrategia técnica del sistema visual

- Consolidar reglas antiguas y nuevas de `theme.css` antes de expandir el rediseño.
- Organizar CSS por capas: tokens, base, layout, componentes, utilidades y páginas.
- Evitar selectores que compitan por especificidad y reducir estilos inline.
- Introducir clases de componentes reutilizables sin crear un framework nuevo.
- Mantener Jinja y JavaScript progresivo; el contenido principal debe seguir funcionando sin depender de hidratación.
- Conservar la transformación responsive existente de tablas, ajustando sus prioridades por pantalla.
- Reutilizar variables y estados del servidor; la presentación no debe duplicar reglas comerciales en JavaScript.

## 12. Fases del rediseño

### Fase 1 — Fundaciones

- Consolidación CSS, tokens, tipografía, foco, botones, campos, badges, mensajes y paneles.
- Navegación responsive y menú de perfil.
- Revisión de contraste y estados interactivos.

### Fase 2 — Dashboard operativo

- Franja “Hoy”, prioridades, resumen comercial y solicitudes recientes.
- Estados iniciales y comportamiento por rol.

### Fase 3 — Solicitudes

- Cabecera, búsqueda, filtros progresivos, chips, tabla/lista responsive y estados vacíos.

### Fase 4 — Formularios y expediente

- Secciones de formulario, nomenclatura, validación visible y barra de acciones.
- Cabecera de expediente, agrupación de acciones, actividad y líneas comerciales.

### Fase 5 — Administración y superficies secundarias

- Panel administrativo, clientes, usuarios, catálogos, importación, conflictos y cambio de contraseña.

### Fase 6 — Crítica y endurecimiento

- Capturas comparativas en escritorio y móvil.
- Teclado, foco, zoom, contraste, movimiento reducido y desbordamientos.
- Pruebas funcionales existentes y regresiones específicas de navegación/Jinja.
- Eliminación final de estilos obsoletos e inline no justificados.

## 13. Criterios de aceptación

- En 390 px, la navegación no ocupa más de 64 px antes de abrirse.
- En solicitudes móviles, búsqueda y acceso a filtros aparecen antes del primer pliegue; los filtros secundarios permanecen cerrados inicialmente.
- El dashboard muestra trabajo accionable antes que métricas comerciales.
- Elementos no interactivos no presentan elevación, cursor ni animación de interacción.
- Los estados críticos tienen texto o icono además de color.
- Todos los controles interactivos muestran foco visible y tienen objetivo táctil adecuado.
- La interfaz funciona a 200 % de zoom sin pérdida de acciones esenciales.
- `prefers-reduced-motion` elimina movimiento no esencial.
- Las tablas generales son legibles en móvil; líneas comerciales mantienen comparación horizontal explícita.
- No se modifican permisos, cálculos, flujos, numeración ni documentos generados.
- La suite existente continúa aprobando y se añaden pruebas para cambios estructurales relevantes.

## 14. Revisión contra resultados genéricos

El primer borrador conceptual podía caer en dos defaults: “dashboard con cuatro KPI” y “tarjetas modulares para todo”. Ambos fueron eliminados.

- Los KPI pasan a una franja compacta y contextual.
- La prioridad visual se concentra en la lista de trabajo y su línea de estado.
- La administración se convierte en lista funcional, no mosaico de tarjetas.
- El gradiente deja de ser identidad; la relación con ITS proviene de tinta, folios, reglas, densidad y disciplina documental.
- Las etiquetas en mayúsculas dejan de repetirse como decoración.

Así, la dirección no depende de tendencias visuales intercambiables: nace del trabajo real de preparar, revisar y emitir expedientes comerciales.

## 15. Decisiones asignadas al implementador

- Ajustar detalles de espaciado dentro de la escala definida cuando el contenido real lo requiera.
- Implementar el menú móvil como un botón semántico que controla un panel; debe cerrarse con Escape, clic exterior y selección de destino. Los destinos esenciales deben seguir disponibles aunque falle el JavaScript.
- Mapear la línea vertical a tres niveles existentes: rojo para atraso/crítico, ámbar para atención o próximo vencimiento y neutro para flujo normal.
- Mantener la organización CSS por capas en un único archivo durante la migración; dividirlo solo si las dependencias y el orden de carga quedan cubiertos por pruebas.
- Omitir la búsqueda del encabezado si la búsqueda existente no puede reutilizarse sin duplicar estado o lógica; no es requisito de aceptación del rediseño.
- Mantener el wordmark textual actual si el logotipo de la plantilla DOCX no puede reutilizarse con calidad y licencia verificables.
- Fijar las revisiones visuales mínimas en 390 × 844 px para móvil y 1440 × 900 px para escritorio, añadiendo vistas intermedias cuando el contenido lo exija.
- Implementar chips de filtros como enlaces GET que eliminan un parámetro y conservan los demás filtros activos.
- Incorporar IBM Plex Sans únicamente con archivos locales y su licencia; utilizar el fallback aprobado si esos recursos no pueden incluirse correctamente.
- Determinar qué estilos heredados pueden eliminarse en cada fase una vez cubiertos por pruebas y revisión visual.
- Crear pruebas de regresión en el nivel más cercano al comportamiento existente.

El implementador no puede cambiar la dirección visual, el orden de fases ni las reglas comerciales sin volver a aprobación.

## 16. Riesgos de implementación

- `theme.css` combina reglas antiguas minificadas y overrides posteriores. La consolidación debe ser incremental y acompañada por capturas y pruebas en cada fase.
- Algunas pruebas delimitan contenido por textos y estructura HTML. Cada cambio de plantilla debe actualizar esas aserciones sin debilitar las verificaciones de alcance por rol.
- Los errores asociados a campos pueden requerir adaptar respuestas que hoy terminan en errores HTTP genéricos. La presentación puede mejorar, pero las reglas de validación y autorización no cambian.
- La barra sticky de formularios debe probarse a 200 % de zoom y con teclado para asegurar que no cubra errores, controles ni el foco actual.
- El menú móvil debe conservar navegación esencial con mejora progresiva y no introducir un punto único de fallo en JavaScript.
