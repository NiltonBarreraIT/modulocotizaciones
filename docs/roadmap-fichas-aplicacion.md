# Fichas de aplicación en solicitudes de cotización

La biblioteca de formularios reemplaza el piloto del modal ABB. Los administradores publican archivos desde Biblioteca y los usuarios autenticados pueden descargarlos. El plan siguiente documenta el diseño anterior.

## Roadmap propuesto

1. Usar el mapa ABB completo para el piloto. Incluir todos los campos aplicables a las opciones elegidas por el vendedor. Revisar posibles simplificaciones después de probar el flujo con ventas y cotizaciones. El borrador admite datos parciales desde el primer cambio.
2. Probar el modal ABB bajo «Requerimiento o comentarios». Al elegir la ficha, abrir directamente sus preguntas. Mostrar las opciones del Excel, unidades junto al valor y detalles al seleccionar «Otro».
3. Integrar la ficha con el borrador de la solicitud y la vista del cotizador. Admitir más de una ficha por solicitud, incluso del mismo tipo para instalaciones diferentes. Separar las acciones de guardar, completar ficha y enviar solicitud.
4. Probar el recorrido con pedidos reales. Medir tiempo de llenado y aclaraciones posteriores. Verificar recuperación tras interrupciones antes de liberar el piloto.
5. Extender el modal a canal abierto, gabinete inteligente, monitoreo de correa, nivel magnetostrictivo, flujómetro Pulsar y densidad. Validar los campos y dependencias de cada formulario con cotizaciones.

## Guardado automático

Conservar los cambios de la solicitud y de cada ficha desde la primera edición, incluso antes de elegir cliente. Mantener una copia temporal de los campos pendientes por usuario y borrador en el mismo navegador. Sincronizar tras una pausa breve y al cerrar el modal. Mostrar «Guardando…», «Cambios guardados» tras la confirmación del servidor, o «Pendiente de sincronización» si se interrumpe la conexión. Retomar el borrador sin duplicarlo ni sobrescribir cambios más recientes. El autoguardado nunca completa una ficha ni envía la solicitud.

Aceptar el piloto cuando se recupere también el último dato al cerrar el modal, recargar o cerrar la pestaña antes de la sincronización, y cuando una reconexión guarde las respuestas una sola vez. Probar también la apertura en dos pestañas y la recuperación antes del primer guardado manual.

## Mapa del piloto ABB

El [catálogo de campos ABB](../resources/fichas_aplicacion/abb_electromagnetico.json) implementa la fase 1. Cada campo tiene un identificador estable para sus respuestas. `visibleWhen` indica qué respuesta activa un detalle y `otherText` habilita texto al elegir «Otro». Los grupos de mínimo, normal y máximo comparten una unidad por magnitud. El catálogo define las preguntas del vendedor y deja la validación de envío al flujo de la solicitud.

Fuente: formulario FORM-CEM, revisión 0. La agrupación siguiente es una propuesta de interfaz. Para el piloto, todos los campos técnicos del mapa se consideran relevantes cuando aplican. Los detalles de reemplazo, montaje remoto y área clasificada aparecen según la respuesta correspondiente. Se conserva el presupuesto referencial como opcional. La relevancia de un campo no implica por sí sola que deba bloquear el envío.

| Grupo | Campos del modal | Presentación propuesta |
|---|---|---|
| Aplicación | Faena o ubicación, instalación nueva o reemplazo, TAG, cantidad, línea o equipo, área o proceso, servicio, uso de la medición y sentido del flujo | Mantener faena aunque en el Excel aparezca bajo datos del cliente. Mostrar marca, modelo, diámetro actual y distancia entre bridas en mm solo en reemplazos. |
| Proceso | Confirmación de fluido conductivo y tubería siempre llena, fluido, conductividad en µS/cm, caudal, temperatura de proceso y presión de operación | Mantener «Sí» y «No / No sé» en la pregunta conjunta. Agrupar mínimo, normal y máximo por magnitud con unidad explícita. Conservar un valor desconocido como pendiente. |
| Condiciones del fluido | Presión y temperatura de diseño, densidad o gravedad específica, porcentaje de sólidos y condiciones del fluido | Permitir varias condiciones, por ejemplo abrasivo y con sólidos en suspensión. Distinguir condiciones de diseño y operación. |
| Tubería y conexión | Diámetro con DN o pulgadas, espesor o cédula, material, orientación, tramos rectos aguas arriba y abajo, norma de brida y clase de presión | Conservar las opciones originales y sus alternativas «Otro». Vincular el croquis o isométrico desde los adjuntos de la solicitud. |
| Transmisor | Montaje compacto o remoto, alimentación, salidas y comunicaciones, pantalla y entrada de cables | En montaje remoto mostrar distancia en metros y soporte de montaje. Separar pantalla y entrada de cables en dos controles. |
| Sitio | Temperaturas ambiente mínima y máxima, altitud, ubicación y condiciones ambientales, área clasificada | Si el área es clasificada, mostrar protección requerida, zona o división y grupo de gas y clase T. |
| Alcance | Servicios requeridos, plazo requerido, presupuesto referencial opcional y notas | Permitir seleccionar varios servicios. Reutilizar la fecha límite solo si expresa el mismo compromiso que el plazo requerido. Reservar notas para información técnica adicional. |

Reutilizar empresa, contacto, correo y teléfono de la solicitud. Proponer la fecha de solicitud como referencia del formulario. Mantener cantidad y TAG por ficha aunque el vendedor pueda mencionarlos en texto libre. Omitir «Completado por» y «Control de revisiones». La sección de uso interno (modelo ABB, diámetro seleccionado, código de pedido, velocidad a caudal normal y revisado por) corresponde al trabajo posterior de cotizaciones.
