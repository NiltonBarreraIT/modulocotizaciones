# Fase 3 · Solicitudes desde el simulador

## Práctica

Abrir Administración → Simulador de WhatsApp. Elegir Ana o Leo y pulsar Nueva solicitud. Seleccionar un cliente, una oportunidad o Sin oportunidad, un contacto y luego ingresar el requerimiento, tipo y fecha opcional. Editar un dato y confirmar. El resultado DEMO no crea registros comerciales. La práctica guarda un borrador temporal y eventos de uso.

## Registro real

Desde Mi WhatsApp, solo un vendedor activo y verificado con permiso de creación puede confirmar. La entrega del código por Meta sigue pendiente. No se habilita un mecanismo alternativo de verificación en producción. Solo se ofrecen contactos activos existentes con nombre, apellido y cargo. Si falta el contacto, registrarlo en el portal antes de iniciar.

El borrador vence a los 30 minutos. Se limpia en la siguiente operación de borradores. Cancelar lo elimina. Al cambiar de cliente se descartan oportunidad y contacto. Cada turno comprueba el permiso. Al confirmar se revalidan cartera, opciones y fecha. El folio ITS-SOL queda pendiente de asignación, con auditoría, versión inicial y origen en whatsapp_requests. Repetir la confirmación sobre el mismo borrador vigente devuelve el mismo folio. Dos borradores diferentes corresponden a solicitudes distintas.

## Sincronización pendiente del lado de Oportunidades

El receptor PUT /api/integration/v1/whatsapp/opportunities/{opportunityId} acepta el token de integración existente. El servidor de Oportunidades debe renovar cada oportunidad abierta con los identificadores locales de Cotizaciones y retirarla al cerrar o reasignar. Ejemplo de renovación para la oportunidad 101:

    {"active":true,"sellerId":81,"clientId":1}

Para retirarla:

    {"active":false}

La disponibilidad vence a los 15 minutos sin renovación. El vínculo queda en whatsapp_requests.opportunity_id y RFQ. No se fabrican correlaciones ni se envían eventos de una solicitud iniciada en el otro portal. El envío de vuelta del folio a Oportunidades requiere acordar el contrato con ese sistema.

## Redacción opcional

El asistente es guiado. Para ofrecer sugerencias de redacción configurar WHATSAPP_AI_KEY y WHATSAPP_AI_MODEL en el entorno del servidor con un modelo compatible con Responses. Sin ambas variables el flujo manual funciona igual. Al solicitar la sugerencia se envía el texto ingresado a OpenAI con store=false. La persona decide si lo incorpora, lo edita o lo descarta. La prueba utiliza una respuesta simulada.

## Despliegue

Respaldar PostgreSQL antes de actualizar. Al iniciar Flask se aplicará 024_whatsapp_requests en PostgreSQL o 042_whatsapp_requests en SQLite. Verificar las tablas whatsapp_requests, whatsapp_drafts y whatsapp_opportunities, y ensayar el perfil ficticio antes de activar la integración. La copia entre motores conserva los vínculos de solicitudes registradas y omite borradores y oportunidades temporales.
