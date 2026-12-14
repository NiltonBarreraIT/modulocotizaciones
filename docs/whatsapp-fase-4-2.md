# WhatsApp ITS · Piloto 4.2

## Activación manual en Ubuntu

Tras publicar la versión, desde una terminal privada como root:

    cd /opt/modulocotizaciones &&
    umask 022 &&
    git pull --ff-only origin main &&
    bash scripts/activar_respuestas_its.sh

El script solicita el correo de un único superadministrador activo y el token de acceso de WhatsApp. Comprueba la identidad del token en Graph, sin enviar mensajes, y mantiene el App Secret, Verify token y número actuales. La comprobación de identidad por sí sola no garantiza permiso de envío. Para renovar el token vuelve a ejecutar el script. No compartas el archivo de entorno ni los parámetros de las solicitudes de verificación.

1. En el perfil del portal abre Mi WhatsApp y habilita tu cuenta piloto. Revisa el móvil completo y marca la consulta global. Deja la creación sin marcar para la primera prueba.
2. Escribe Hola desde el destinatario verificado en Meta. Recarga Mi WhatsApp y confirma el código de seis dígitos en diez minutos. Envía Hola de nuevo.
3. Prueba las opciones 2 a 6, un folio, «Cliente Banco Sur», «Vendedor Nombre» y «Siguiente». La consulta global incluye históricos y borradores. Se muestran folio, cliente, estado y actualización. El vendedor conserva el filtro de propietario y no accede a históricos ni borradores.
4. La opción 7 usa datos ficticios. Para una solicitud real hace falta permiso de creación y cartera activa incluso para el piloto. Sigue las opciones de cada turno y termina con CONFIRMAR, EDITAR y el número de campo o CANCELAR. El borrador dura 30 minutos. La simulación nunca genera un registro real.

## Operación

Solo se responde a texto firmado para el número configurado y usuarios vinculados o pendientes de verificar con móvil chileno único. El modo piloto restringe los envíos al administrador configurado. Para incorporar vendedores habilitados, después del piloto configura WHATSAPP_PILOT_ONLY=0 y reinicia el servicio. Para revocar una vinculación usa Mi WhatsApp o la administración de usuarios.

El webhook confirma la transacción antes del envío. Las respuestas pendientes se cifran con una clave derivada del secreto de la app. Los fallos transitorios devuelven 503 y dependen de la reentrega de Meta, con hasta cinco intentos durante diez minutos. El identificador entrante se deduplica durante 14 días. Ante un timeout externo puede repetirse la respuesta, sin volver a crear el pedido. Las respuestas aceptadas por Graph no confirman lectura. No hay un trabajador independiente. Los registros temporales vencidos se limpian con eventos posteriores.

Consulta de diagnóstico sin exponer teléfonos ni códigos:

    sudo -u postgres psql -d its_cotizaciones -c "SELECT occurred_at,action FROM whatsapp_events ORDER BY occurred_at DESC LIMIT 12"

Para pausar respuestas manteniendo la recepción:

    sudo sed -i '/^WHATSAPP_ACCESS_TOKEN=/d' /etc/modulocotizaciones-whatsapp.env
    sudo systemctl restart modulocotizaciones.service
