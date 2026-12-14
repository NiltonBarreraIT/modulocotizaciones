# Fase 0 de WhatsApp ITS · 14 de diciembre de 2026

**En curso.** Diagnóstico local realizado. Falta contrastar con el entorno operativo y confirmar el flujo comercial.

## Auditoría de vendedores

La sesión no tiene DATABASE_URL ni DATABASE_PATH configuradas. La base SQLite local tiene 4 cuentas, 3 con perfil usuario. Entre estas 3 hay 2 sin teléfono y 1 con formato móvil chileno único. No hay asignaciones en client_sellers. Faltan users.access_role, users.is_active e integration_quote_requests. No se pueden inferir cifras de producción, actividad ni posesión del teléfono.

Ejecutar desde la raíz en el entorno operativo con sus variables existentes:

    python scripts/audit_whatsapp.py

El script usa DATABASE_URL para PostgreSQL, o DATABASE_PATH para SQLite con cotizaciones.db como valor por defecto. Solo lee y entrega totales. En el esquema actual considera vendedores activos con rol explícito vendedor. Revisa duplicados contra todas las cuentas, incluso inactivas. Los números fuera del patrón móvil chileno requieren revisión manual. Validar para cada participante teléfono único, cuenta activa y cartera activa antes del piloto. El formato por sí solo no autoriza acceso.

## Flujo propuesto para aprobación comercial

- Consulta por folio o listado de pendientes. Comprobar titularidad por quotes.owner_id y permisos vigentes. El portal también admite coincidencias de nombre para históricos en cotizaciones/quotes.py. Dejar esos casos fuera del piloto hasta verificar la asignación. Excluir borradores. Responder igual ante folio ajeno o inexistente.
- Mostrar el estado del portal en español. Distinguir registrada, pendiente de asignación, en cotización, en corrección, requiere información, entregada y cancelada. Respetar la prioridad de rechazo, cancelación y emisión de normalize_quote_status. Una entrega al vendedor no equivale a emisión. Propuesta de pendientes desde registrada hasta requiere información, incluyendo corrección y excluyendo entregadas y estados finales.
- Alta directa recomendada para el piloto siguiendo /new de cotizaciones/quotes.py. Derivar vendedor y fecha del sistema. Seleccionar cliente activo de la cartera, tipo activo y descripción. El portal permite Comercial por defecto. Pedir contacto con nombre, apellido y cargo, correo obligatorio al crear contacto y teléfono opcional. Fecha límite opcional, válida y no anterior a la solicitud. Confirmar el resumen antes de guardar. Responder con el folio real.
- La integración de cotizaciones/integration.py requiere además opportunityId positivo, correo del vendedor y del contacto, y tipo explícito. Fija el origen opportunities-portal, también usado por cotizaciones/status_webhooks.py. No usar una oportunidad ficticia. Para el alta vinculada, definir cómo obtener y validar las oportunidades del vendedor antes de desarrollar el alta.

## Pruebas y cierre pendiente

- Ejecutadas 9 pruebas de integración y webhooks con bases temporales mediante unittest discover -s tests -p "test_phase10*.py". Todas pasaron. Se comprobó el auditor con datos sintéticos de duplicados, inactividad y formatos. No se probó PostgreSQL ni mensajería real.
- Comercial y Preventa deben confirmar estados visibles y 3–5 participantes. Validar con dos vendedores de un cliente compartido que cada uno solo reciba sus folios. Probar una solicitud sin fecha límite y otra con contacto nuevo.
- TI debe contrastar la auditoría en la base operativa y confirmar cuenta empresarial, número corporativo de prueba, responsable de credenciales y URL HTTPS de pruebas. No hay configuración de WhatsApp visible en esta sesión. No se creó infraestructura externa ni se modificaron datos.

## Decisiones comerciales confirmadas

- Se admiten ambas modalidades. Para el alta directa seguir el flujo del portal sin inventar una oportunidad. Para el alta vinculada validar oportunidad, vendedor y cliente antes de confirmar. Queda pendiente identificar la fuente de consulta de oportunidades y probar ambas rutas.
- El usuario confirmó que PostgreSQL está en el mismo servidor que el aplicativo. La auditoría productiva sigue pendiente de acceso al entorno de ejecución. Las cifras locales no describen producción.
- Se propone usar el simulador y después el número de prueba de Meta. La elección del número empresarial para producción queda pendiente.
