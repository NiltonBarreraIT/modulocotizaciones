# App móvil ITS — fase 2: auditoría inicial

## Evidencia recibida

Prueba del usuario en Android, navegador móvil, 28-12-2026. Tres capturas muestran la página de acceso, el inicio tras entrar y la lista de solicitudes. El usuario informa que inició sesión y creó una nueva solicitud. Dos capturas adicionales muestran una imagen JPG adjunta, la confirmación de descarga del navegador y su apertura en el visor de Android. Dos capturas posteriores muestran el diálogo de nueva descarga de un PDF de oferta y el PDF abierto en el visor del teléfono. El usuario confirma que el acceso con Microsoft funciona. No se recibieron capturas del formulario ni del resultado de la creación.

Prueba posterior en la APK Android de prototipo: el usuario confirma que instaló la app, ingresó con Microsoft, pudo adjuntar archivos y descargó un PDF. El servidor entrega `/.well-known/assetlinks.json` con HTTP 200, el paquete y la huella de la firma de prueba correctos. Esta respuesta del servidor no comprueba por sí sola que el dispositivo haya verificado la asociación TWA.

Captura posterior dentro de la APK: se ve la barra de estado del teléfono, la interfaz del portal y la navegación inferior de Android, sin barra de dirección del navegador. La pantalla de detalle muestra una solicitud en estado borrador y el botón para editarla. Esto respalda que la app abre como TWA verificada y que el detalle del borrador se presenta correctamente; todavía no demuestra la edición ni el envío del borrador.

El usuario confirma después que pudo editar y enviar el borrador desde la APK. No se recibió captura adicional del estado final, así que el resultado se registra como prueba informada por el usuario.

## Hallazgos confirmados

| Recorrido | Estado | Evidencia y límite |
| --- | --- | --- |
| Acceso local | Funciona en la prueba | Se ve la pantalla de acceso y después un inicio autenticado. No se comprobó cierre ni expiración de sesión. |
| Inicio | Visible y usable a primera vista | Cabecera, menú y acciones se ajustan al ancho del teléfono. La cuenta parece de administración por las acciones visibles. |
| Lista de solicitudes | Visible y usable a primera vista | Se ve búsqueda, filtros y acceso a nueva solicitud sin desbordamiento horizontal en la captura. No se ve el contenido de cada tarjeta más abajo. |
| Crear solicitud | Funciona según el usuario | Falta verificar borrador, validaciones, adjuntos, envío final y prevención de duplicados. |
| Adjuntar y descargar imagen JPG | Funciona en navegador móvil | El adjunto aparece con nombre y tamaño, Android confirma la descarga y abre la imagen. |
| Adjuntar archivo en la APK | Funciona según el usuario | Falta documentar tipos de archivo y comportamiento con límites de tamaño. |
| Descargar y abrir PDF de oferta | Funciona en navegador móvil | El navegador ofrece descargar el PDF de nuevo y el visor de Android muestra el documento. |
| Descargar PDF desde la APK | Funciona según el usuario | No se ha probado compartirlo ni su legibilidad con zoom. |
| Acceso con Microsoft en la APK | Funciona según el usuario | El inicio y retorno de autenticación se completaron. Falta comprobar cierre y sesión vencida. |
| Apertura sin barra de dirección | Confirmada en captura de la APK | La app muestra la interfaz del portal entre la barra de estado y la navegación de Android, sin barra de navegador. |
| Editar y enviar borrador en la APK | Funciona según el usuario | El detalle previo se ve en captura y el usuario confirma que completó la edición y el envío. |

## Observaciones de interfaz

- El acceso presenta campos y botón grandes, legibles en el teléfono mostrado.
- El inicio muestra botones grandes y un menú compacto. La información de trabajo continúa debajo del área visible; hay que comprobar el recorrido completo al desplazarse.
- En la lista, el bloque de búsqueda y filtros ocupa la mayor parte de la primera pantalla. Conviene medir cuántos desplazamientos hacen falta para llegar a la primera solicitud y decidir si se compacta.
- En adjuntos, el texto del selector de archivos se corta dentro del control nativo. Es un detalle de presentación de prioridad baja; la carga y descarga observadas funcionan.
- El PDF se ve a escala de página completa, con texto pequeño en la captura. El visor ofrece zoom; conviene confirmar si resulta cómodo leerlo en el teléfono. El botón de compartir es visible, pero no hay evidencia de que se haya usado.
- Las capturas iniciales son del navegador. La prueba posterior del usuario confirma Microsoft, adjuntos y PDF dentro de la APK; siguen pendientes navegación hacia atrás, teclado y pérdida de conexión.

## Próximas comprobaciones, por prioridad

1. Abrir una solicitud y revisar toda la pantalla hasta el final, incluidos botones y comentarios.
2. Repetir el recorrido completo de borrador y envío con una cuenta de vendedor, para verificar sus permisos; la prueba actual se hizo con acceso administrativo.
3. Probar cierre de sesión y sesión vencida dentro de la APK.
4. Comprobar si el PDF se puede leer con zoom y compartir desde el visor.
5. Probar navegación hacia atrás y pérdida de conexión en la APK.

Registrar cada fallo con pantalla, pasos para reproducirlo, resultado esperado y captura, evitando datos reales de clientes y credenciales.
