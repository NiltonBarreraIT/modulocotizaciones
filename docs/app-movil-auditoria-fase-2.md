# App móvil ITS — fase 2: auditoría inicial

## Evidencia recibida

Prueba del usuario en Android, navegador móvil, 28-12-2026. Tres capturas muestran la página de acceso, el inicio tras entrar y la lista de solicitudes. El usuario informa que inició sesión y creó una nueva solicitud. Dos capturas adicionales muestran una imagen JPG adjunta, la confirmación de descarga del navegador y su apertura en el visor de Android. Dos capturas posteriores muestran el diálogo de nueva descarga de un PDF de oferta y el PDF abierto en el visor del teléfono. El usuario confirma que el acceso con Microsoft funciona. No se recibieron capturas del formulario ni del resultado de la creación.

## Hallazgos confirmados

| Recorrido | Estado | Evidencia y límite |
| --- | --- | --- |
| Acceso local | Funciona en la prueba | Se ve la pantalla de acceso y después un inicio autenticado. No se comprobó cierre ni expiración de sesión. |
| Inicio | Visible y usable a primera vista | Cabecera, menú y acciones se ajustan al ancho del teléfono. La cuenta parece de administración por las acciones visibles. |
| Lista de solicitudes | Visible y usable a primera vista | Se ve búsqueda, filtros y acceso a nueva solicitud sin desbordamiento horizontal en la captura. No se ve el contenido de cada tarjeta más abajo. |
| Crear solicitud | Funciona según el usuario | Falta verificar borrador, validaciones, adjuntos, envío final y prevención de duplicados. |
| Adjuntar y descargar imagen JPG | Funciona en navegador móvil | El adjunto aparece con nombre y tamaño, Android confirma la descarga y abre la imagen. No demuestra todavía su funcionamiento dentro de una APK. |
| Descargar y abrir PDF de oferta | Funciona en navegador móvil | El navegador ofrece descargar el PDF de nuevo y el visor de Android muestra el documento. No se ha probado compartirlo ni abrirlo desde una APK. |
| Acceso con Microsoft | Funciona según el usuario en navegador móvil | Falta repetir el retorno de autenticación dentro del prototipo de APK. |

## Observaciones de interfaz

- El acceso presenta campos y botón grandes, legibles en el teléfono mostrado.
- El inicio muestra botones grandes y un menú compacto. La información de trabajo continúa debajo del área visible; hay que comprobar el recorrido completo al desplazarse.
- En la lista, el bloque de búsqueda y filtros ocupa la mayor parte de la primera pantalla. Conviene medir cuántos desplazamientos hacen falta para llegar a la primera solicitud y decidir si se compacta.
- En adjuntos, el texto del selector de archivos se corta dentro del control nativo. Es un detalle de presentación de prioridad baja; la carga y descarga observadas funcionan.
- El PDF se ve a escala de página completa, con texto pequeño en la captura. El visor ofrece zoom; conviene confirmar si resulta cómodo leerlo en el teléfono. El botón de compartir es visible, pero no hay evidencia de que se haya usado.
- Las capturas son del navegador. Aún no prueban comportamiento dentro de una APK: retorno de Microsoft, selección de archivos, descargas, navegación hacia atrás y teclado.

## Próximas comprobaciones, por prioridad

1. Abrir una solicitud y revisar toda la pantalla hasta el final, incluidos botones y comentarios.
2. Guardar un borrador, retomarlo y enviar la solicitud con la cuenta de vendedor.
3. Probar cierre de sesión y sesión vencida; repetir el acceso con Microsoft dentro del prototipo de APK.
4. Comprobar si el PDF se puede leer con zoom y compartir desde el visor.
5. Repetir carga y descarga de adjuntos y PDF, y los demás recorridos, dentro del primer prototipo de APK.

Registrar cada fallo con pantalla, pasos para reproducirlo, resultado esperado y captura, evitando datos reales de clientes y credenciales.
