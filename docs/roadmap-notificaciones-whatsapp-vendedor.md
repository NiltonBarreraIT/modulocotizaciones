# Notificaciones de avance al vendedor por WhatsApp

## Objetivo

Enviar desde el bot ITS un mensaje al vendedor propietario cuando cambie un hito relevante de una solicitud. Usar el teléfono asociado al usuario, siempre que su número esté verificado para WhatsApp y tenga habilitados los avisos.

## Fase 1. Definir eventos y mensajes

Esta fase define qué cuenta como avance y el contenido funcional del aviso. Los eventos deben originarse en transiciones de estado confirmadas y notificarse una sola vez. Las ediciones de campos, comentarios internos y reintentos no son avances por sí mismos.

| Hito | Cuándo avisar | Texto base |
|---|---|---|
| Solicitud recibida | El vendedor envía el borrador y queda registrada para asignación. | «Recibimos tu solicitud {folio}. Te avisaremos cuando comience la cotización.» |
| Cotizador asignado | La solicitud pasa de pendiente a en cotización, con responsable asignado. | «Tu solicitud {folio} fue asignada y está en cotización.» |
| Falta información | Administración solicita información para continuar el proceso. | «Necesitamos información para continuar tu solicitud {folio}. Revisa los comentarios en el portal.» |
| Oferta en preparación o revisión | Se alcanza un hito visible para el vendedor, como propuesta enviada a revisión o aprobada y lista para envío. No avisar por cada edición del cotizador. | «La oferta de tu solicitud {folio} está en revisión.» / «La oferta de {folio} fue aprobada y está pendiente de envío.» |
| Oferta entregada | El cotizador envía la oferta al vendedor. | «La oferta de tu solicitud {folio} está lista. Revísala en el portal.» |
| Corrección solicitada | El flujo vuelve a corrección y el vendedor debe conocer el retraso o cambio. | «La oferta de {folio} requiere ajustes antes de continuar. Revisa el estado en el portal.» |
| Resultado comercial | La oportunidad se marca ganada, perdida o anulada. | «El seguimiento de {folio} quedó como {resultado}.» |

Todos los mensajes incluyen un enlace profundo a la solicitud. No incluir datos técnicos, valores comerciales ni comentarios internos en el texto de WhatsApp. Si el evento implica una acción, el portal muestra el detalle autorizado al abrir el enlace.

### Reglas funcionales acordadas para el piloto

- Avisar solo al vendedor propietario de la solicitud.
- Excluir borradores, cambios de campos, notas internas y estados sin transición real.
- Mantener un aviso por hito y folio. No duplicar un mensaje por reintentos técnicos.
- Usar el teléfono verificado y vigente asociado al usuario.
- Registrar qué aviso se intentó enviar, su resultado y el identificador de Meta disponible.
- Si el usuario desactiva los avisos, conservar los cambios en el portal y no enviar WhatsApp.

### Pendientes de validación al cerrar fase 1

Ventas y cotizaciones deben validar si la revisión y aprobación de la oferta son hitos que interesan al vendedor o si basta con avisar cuando la oferta se entrega. También confirmar el texto y las acciones esperadas en «Falta información», «Corrección solicitada» y «Resultado comercial».

## Fase 2. Preparar mensajería saliente en Meta

### Hallazgos del proyecto

- El servidor configura `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ACCESS_TOKEN` y el App Secret para el mismo número del bot.
- El envío actual solo responde a mensajes recibidos y la cola `whatsapp_replies` expira. No sirve como cola de notificaciones de avances.
- No hay configuración, código de envío ni plantillas de notificación registradas en el repositorio.
- El modo piloto limita el uso de WhatsApp al superadministrador piloto.
- La configuración del servidor y el acceso a Meta no forman parte del repositorio. Por tanto, desde esta fase no se puede confirmar el estado actual de la cuenta, las plantillas aprobadas ni la elegibilidad del número para nuevas modalidades.

### Preparación funcional

Proponer una única plantilla utilitaria en español para todos los hitos:

**Nombre propuesto:** `its_avance_solicitud`

**Categoría propuesta:** Utility, sujeta a clasificación y aprobación de Meta.

**Cuerpo:** «Actualización de tu solicitud {{1}}: {{2}}. Consulta el detalle en el portal ITS.»

**Botón:** URL «Abrir solicitud», configurada como `https://cotizaciones.its-dataforge.online/quote/{{1}}`; el parámetro dinámico es el ID interno de solicitud. Usar el host público de producción configurado para el portal.

Variables propuestas: `{{1}}` folio, `{{2}}` estado o hito. No insertar comentarios internos ni datos técnicos o comerciales.

### Revisión de capacidades actuales

La integración documentada usa WhatsApp Cloud API y `type=text` para contestar conversaciones entrantes. Para mensajes iniciados por ITS, la API de Meta documenta mensajes tipo plantilla creados en WhatsApp Manager o mediante Business Management API, enviados al endpoint `/messages`. Meta también publicó Direct Send para mensajes utility en 2026. Antes de elegirlo para producción, hay que confirmar en la versión de API, WABA y número ITS si está disponible, qué autorización requiere y si cubre estos avisos. Si no está disponible para la cuenta, usar la plantilla utility aprobada.

### Pendiente externo para completar esta fase

Una persona con permisos de WhatsApp Manager debe revisar la WABA y el número ITS, comprobar la disponibilidad de Direct Send y, si corresponde, crear la plantilla propuesta y revisar su estado. No se encontró en el proyecto un token operativo ni credenciales Meta con que consultar estos activos. Guardar el nombre, idioma, categoría, estado de aprobación, componentes y versión de API elegida en este documento cuando esa revisión ocurra. No guardar tokens ni secretos.

**Salida de fase 2:** modalidad de envío elegida según capacidades reales de Meta, plantilla utility aprobada cuando se requiera, y parámetros no secretos documentados para habilitar el trabajo de integración.

## Fases siguientes

3. **Preferencia y teléfono.** Implementado localmente. Mi WhatsApp permite a cualquier perfil vincular el móvil chileno único de su cuenta, recibir y confirmar un código desde el bot, y activar o pausar los avisos. La vinculación no concede permisos de consulta ni creación. En modo piloto, los usuarios no piloto solo pueden usar el canal entrante para verificar su número, el resto de las funciones del bot siguen restringidas.
4. **Cola persistente de avisos.** Implementada localmente. Se creó una cola transaccional para hitos de solicitud, asignación, cambios del flujo de oferta y resultado comercial. Cada registro tiene clave de deduplicación, teléfono destino verificado, carga útil mínima, estado, contador de intentos, próxima ejecución e identificador de mensaje. El evento se inserta en la misma transacción que el cambio de estado. Solo se encola cuando el vendedor está activo, el número del perfil coincide con el verificado y los avisos están habilitados. El despacho y los reintentos de envío pertenecen a la fase 5.
5. **Envío con el bot ITS.** Implementado localmente. El despachador envía la plantilla utility configurada, valida nuevamente teléfono y preferencia, persiste el identificador aceptado por Cloud API, y reintenta errores transitorios mediante cola con lease y backoff. Su ejecución periódica se configura con `flask --app app deliver-whatsapp-advances`.
6. **Piloto.** Piloto automatizado simulado completado localmente. Se cubren aceptación de plantilla, acceso al enlace, baja de avisos después del encolado, error temporal 503, reintento y deduplicación después de la aceptación. El piloto real con un vendedor queda pendiente de aprobación de plantilla, configuración del entorno y coordinación con un vendedor que haya verificado y habilitado sus avisos.
7. **Habilitación gradual.** Control de expansión y monitoreo implementados localmente. El despacho requiere una lista explícita de IDs autorizados además del interruptor global y la preferencia de cada vendedor. El webhook firmado registra los acuses `sent`, `delivered`, `read` y `failed`, y `flask --app app whatsapp-advance-report` entrega conteos agregados sin datos personales. La habilitación real por etapas permanece pendiente del piloto aprobado y de configuración del entorno.

### Preparación de fase 7

- Mantener `WHATSAPP_ADVANCE_NOTIFICATIONS_ENABLED=0` hasta completar el piloto real de fase 6.
- Para comenzar, configurar `WHATSAPP_ADVANCE_ALLOWED_USER_IDS` con un único vendedor piloto. El despachador deja pendientes las notificaciones de vendedores fuera de la lista.
- Revisar `flask --app app whatsapp-advance-report` antes y después de cada ampliación. El reporte separa el estado de la cola del último acuse conocido por mensaje, sin mostrar teléfonos, folios ni clientes.
- Aumentar la lista solo cuando se confirme recepción, contenido y enlace en la etapa vigente. Mantener el consentimiento individual y el teléfono verificado como requisitos.
- Para detener envíos nuevos, apagar el interruptor global. Para retirar un vendedor, quitar su ID de la lista y pausar sus avisos en «Mi WhatsApp» si corresponde.

Los acuses se almacenan por `message_id` y avanzan en orden `sent`, `delivered`, `read` o `failed`, ignorando eventos atrasados que harían retroceder el estado. Los fallos guardan solo el código devuelto por Meta. La columna `state=sent` continúa indicando aceptación de Cloud API, mientras `meta_status` refleja el último acuse de entrega.

### Registro de fase 6

La ejecución local simula la respuesta aceptada de Cloud API y el error temporal, por lo que no envía mensajes ni confirma entregas reales. Las pruebas validan que el enlace `/quote/{id}` abre la solicitud con la sesión autorizada, que solo se incluyen folio y hito en el cuerpo, y que el trabajador que desactiva avisos antes del despacho queda excluido.

Para cerrar el piloto real, después de completar la fase 2 en WhatsApp Manager:

1. Configurar la plantilla utility aprobada, el número y el token en el entorno de pruebas. Mantener la habilitación global apagada hasta verificar esos valores.
2. Elegir un vendedor participante que haya vinculado y verificado el número, y activado los avisos en «Mi WhatsApp».
3. Habilitar el despachador en ese entorno y generar una solicitud de prueba para comprobar recepción, idioma, folio, hito y botón.
4. Abrir el botón autenticado y comprobar que el vendedor ve únicamente solicitudes permitidas por su perfil.
5. Repetir con avisos pausados y verificar el estado `skipped`. Simular un error temporal y comprobar que vuelve a `pending`, y luego que termina en `sent` tras aceptar Meta.
6. Revisar la fila de la cola y los estados de entrega que notifique Meta. `sent` significa que Cloud API aceptó el mensaje, no que el teléfono lo recibió o leyó.
7. Si hay mensajes incorrectos, desactivar `WHATSAPP_ADVANCE_NOTIFICATIONS_ENABLED` para detener nuevos envíos mientras se investiga.

No hay resultados de WhatsApp Manager ni de teléfono piloto registrados todavía. No marcar este piloto real como aprobado hasta documentar fecha, entorno, plantilla, número de prueba enmascarado, transiciones y resultado de entrega.

## Criterio de aceptación

Para cada transición aprobada, el vendedor recibe como máximo un aviso con el folio, el hito correcto y un enlace funcional. Un fallo temporal queda registrado y puede reintentarse sin perder el evento ni duplicar mensajes aceptados.
