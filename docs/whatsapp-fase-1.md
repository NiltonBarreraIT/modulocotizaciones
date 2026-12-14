# Fase 1 · Vinculación de vendedores

Implementación local. La migración 041 de SQLite o 023 de PostgreSQL crea whatsapp_links y whatsapp_events sin habilitar cuentas. Mantener SECRET_KEY estable entre procesos. Validar la migración en PostgreSQL de pruebas antes de desplegar.

1. En Usuarios → Editar usuario, guardar el teléfono primero. El superadministrador asigna consulta, creación o ambas a un vendedor activo. Se acepta un móvil chileno con o sin prefijo 56. Un duplicado en cualquier cuenta bloquea el acceso.
2. El futuro adaptador validará el evento de Meta y llamará a issue_code con el remitente autenticado. Solo debe devolver el código al mismo chat. No hay endpoint público para emitir códigos. El simulador deberá emplear datos aislados.
3. En el perfil del vendedor, abrir Mi WhatsApp y confirmar el código. Caduca en 10 minutos y permite 5 intentos. No se guarda en claro. El vendedor o el superadministrador pueden desvincular la cuenta.
4. En cada operación futura, usar resolve_sender con read o create y exigir el ID resultante. Si devuelve None, denegar. Validar por separado la titularidad de la solicitud y la cartera. No guardar permisos en la conversación. Al añadir borradores, vincularlos al ciclo de vida de whatsapp_links y eliminarlos al revocar.

El portal revoca al cambiar el móvil, quitar el rol vendedor o desactivar la cuenta. El registro de eventos guarda fecha, acción e identificadores internos. No contiene teléfonos ni códigos.

Pruebas locales ejecutadas desde la raíz:

    python -m unittest tests.test_whatsapp tests.test_postgresql tests.test_phase1 tests.test_role_scopes tests.test_phase10_integration tests.test_phase10_webhooks

39 pruebas correctas, incluidas 7 de WhatsApp. No se conectó PostgreSQL real ni Meta. El envío de códigos, consultas y altas por chat pertenecen a fases posteriores.
