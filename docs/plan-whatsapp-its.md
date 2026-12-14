# WhatsApp ITS | Plan de implementación para vendedores

## Resultado esperado

Un vendedor vinculado consulta sus solicitudes y registra una nueva desde un único WhatsApp corporativo. El portal conserva la autoridad sobre identidad, cartera, folio y estado. La primera versión admite texto en español. El vendedor confirma antes de guardar.

## Fase 0 · Acordar el flujo comercial (1–2 días)

- Comercial y Preventa definen qué solicitudes puede consultar el vendedor, qué estados se muestran y qué campos exige el formulario. Propuesta inicial para consulta por folio y listado de pendientes propios, incluidos los de otros canales cuando la titularidad sea comprobable.
- Confirmadas ambas modalidades. Permitir alta directa sin oportunidad y alta vinculada con validación de oportunidad, vendedor y cliente. La integración actual exige opportunityId y fija el origen opportunities-portal. Nunca inventar identificadores.
- TI revisa cobertura, formato, duplicados y números compartidos de users.phone sin publicar datos personales. Inicia en paralelo la preparación de la cuenta empresarial, número de prueba, credenciales y endpoint HTTPS.
- **Cierre** — Comercial aprueba ejemplos de consulta y alta, la regla de oportunidad y la lista de vendedores piloto.

## Fase 1 · Vincular teléfono y usuario (2–3 días)

- Reutilizar users.phone. Normalizar a formato internacional y pedir corrección ante números ambiguos. Mantener una vinculación única por número verificado y usuario, con fecha, estado y revocación. Preparar migraciones para SQLite y PostgreSQL.
- Habilitar por vendedor. Al primer contacto, confirmar la vinculación desde una sesión autenticada del portal mediante un código de uso único recibido en WhatsApp, con vencimiento y límite de intentos.
- Resolver el remitente a un ID interno. Comprobar usuario activo, número vigente y permisos en cada operación. Invalidar vinculación y borradores al cambiar el número o revocar el acceso.
- **Cierre** — Pruebas con dos vendedores demuestran que números desconocidos, duplicados, inactivos o sin verificar no reciben información comercial.

## Fase 2 · Consultas en simulador (2–3 días)

- Implementar un servicio interno de consulta por folio y pendientes propios. La ruta actual de estado en cotizaciones/integration.py filtra por origen de Oportunidades. Conservar su contrato y comprobar la titularidad en el nuevo servicio antes de devolver datos.
- Probar con datos ficticios. Mostrar folio, cliente, estado y fecha de actualización. Si hay varias coincidencias, ofrecer una lista breve. Usar la misma respuesta para folios ajenos e inexistentes.
- **Cierre** — Comparar resultados con el portal para dos carteras, incluyendo un cliente compartido, una solicitud sin titular verificable y un cambio reciente de estado.

## Fase 3 · Solicitud conversacional (3–5 días)

- Compartir las validaciones del portal para cartera, contacto, tipo, descripción, fecha y oportunidad según la decisión comercial. Tomar la identidad del usuario vinculado. El agente interpreta texto y pide datos faltantes. El servidor valida cada acción.
- Mantener un borrador con vencimiento. Aclarar clientes ambiguos y mostrar fechas absolutas en horario de Chile. Ofrecer confirmar, editar o cancelar.
- Al confirmar, volver a validar permisos y cartera. Guardar una sola vez por borrador confirmado, registrar origen WhatsApp y responder con el folio real. Recuperar el mismo folio si se pierde la respuesta. Evitar eventos de Oportunidades que no correspondan.
- **Cierre** — Cancelar no crea registros. Dos confirmaciones simultáneas crean una sola solicitud. El folio aparece en el portal y se puede consultar por chat. Las pruebas de Oportunidades siguen pasando.

## Fase 4 · Conectar WhatsApp y probar extremo a extremo (2–4 días)

- TI configura WhatsApp Business Cloud API en pruebas. Validar autenticidad de eventos, deduplicar por ID de mensaje, procesar en segundo plano y reintentar entregas fallidas sin repetir operaciones.
- Guardar credenciales fuera del código. Registrar ID de usuario, acción, resultado y folio. Acordar retención de borradores y registros. Evitar guardar mensajes completos en logs por defecto.
- **Cierre** — Desde dos teléfonos reales completar vinculación, consulta y alta. Simular mensaje repetido, caída del portal y fallo de envío después del registro. Confirmar recuperación sin duplicados.

## Fase 5 · Piloto y despliegue gradual (5 días hábiles)

- Habilitar a 3–5 vendedores. Comenzar con consultas y habilitar creación tras contrastar resultados con el portal. Preventa revisa diariamente solicitudes e incidencias.
- Medir consultas correctas contra el portal, altas confirmadas con folio, abandonos, duplicados y accesos indebidos. Propuesta de muestra mínima de 20 consultas y 10 altas autorizadas.
- **Cierre** — Todas las consultas de la muestra coinciden con el portal, cada alta confirmada tiene un único folio y no hay exposición de datos ajenos. Comercial y TI autorizan ampliar por grupos.
- **Reversión** — Ante duplicados, suspender altas y conciliar folios. Ante exposición de datos, desactivar el canal y revocar sesiones. Mantener el portal operativo y revisar eventos pendientes antes de reactivar.

## Estimación y alcance

10–17 días hábiles de preparación y desarrollo más 5 de piloto, suponiendo una persona desarrolladora con apoyo de TI y Comercial. No incluye esperas externas ni construir una integración nueva con Oportunidades si fuera necesaria. Revisar estimación al cerrar la fase 0.

Se dejan para una segunda versión audios, adjuntos, envío de PDF, avisos proactivos y atención a clientes externos. Precios, márgenes y aprobaciones se mantienen en el portal.
