# App móvil ITS — fase 1: alcance del piloto

Estado: alcance inicial para validar con usuarios internos. El 28-12-2026 se recibieron pruebas Android en navegador móvil de acceso, inicio, lista de solicitudes, creación de solicitud, adjunto JPG y apertura de PDF. El usuario confirma que el acceso con Microsoft funciona en el navegador móvil. Los recorridos deben repetirse dentro de la APK.

## Objetivo

Permitir que un vendedor gestione una solicitud de cotización desde un teléfono Android conectado a Internet, desde el ingreso hasta la consulta del resultado, usando el servidor Flask y los permisos existentes. Preparar la misma experiencia para iOS después del piloto Android.

## Usuarios y plataforma

- Usuario principal para el alcance funcional: vendedor (`usuario` en el código). Debe poder trabajar con sus propias solicitudes según las reglas actuales.
- Primera cuenta de prueba observada: administrador. La captura muestra acciones de aprobación y administración, así que su prueba no valida los permisos ni la experiencia del vendedor.
- Usuarios adicionales de validación: vendedor y cotizador, para comprobar permisos y consulta de solicitudes. Sus flujos completos de trabajo no forman parte del primer piloto.
- Distribución inicial: APK firmada para pruebas internas en Android. Publicación en tienda e iOS quedan para una fase posterior.
- El piloto requiere conexión al portal HTTPS. No incluye trabajo sin conexión ni almacenamiento de cotizaciones en el dispositivo.

## Recorridos incluidos

1. **Acceso:** abrir la app, entrar con cuenta local, recuperar una sesión existente, cerrar sesión y volver a entrar cuando la sesión expire. Probar también Microsoft si está habilitado en el entorno del piloto.
2. **Consulta:** ver la lista de solicitudes, abrir una propia, reconocer su estado y navegar de vuelta sin perder el contexto.
3. **Creación:** completar los campos obligatorios, guardar un borrador, retomarlo y enviar la solicitud. Los errores de validación deben indicar qué corregir.
4. **Adjuntos:** seleccionar un archivo admitido por el portal, cargarlo en una solicitud, ver su nombre y descargarlo cuando el perfil tenga permiso. Respetar los límites existentes de tamaño y cantidad.
5. **Resultado:** abrir una solicitud entregada y descargar o compartir su PDF cuando el servidor autorice esa acción.
6. **Conexión:** mostrar un estado comprensible cuando no haya Internet o falle el servidor, y permitir reintentar sin enviar dos veces una solicitud.

## Criterios de aceptación del piloto

- Los recorridos 1–5 se completan en al menos un teléfono Android real sin recurrir al navegador externo, salvo el paso de autenticación corporativa si el proveedor requiere el navegador del sistema.
- La navegación, los formularios y los botones se pueden usar con una mano en pantalla pequeña, sin desplazamiento horizontal de la página completa ni controles tapados por el teclado.
- La cuenta local y la cuenta Microsoft habilitada vuelven a la app con una sesión válida. Si Microsoft requiere un ajuste de integración, se registra como bloqueo antes de distribuir el piloto.
- Un vendedor puede crear una solicitud y verla en la lista; una segunda pulsación o un reintento por mala conexión no crea un duplicado.
- Los adjuntos y PDF se abren, descargan o comparten mediante opciones comprensibles del teléfono. Se respetan los permisos del servidor: otro usuario sin autorización no puede acceder a ellos.
- La app no guarda credenciales ni archivos privados de forma permanente fuera de lo necesario para la acción solicitada. Todo tráfico con el servidor usa HTTPS.
- El equipo puede instalar una compilación firmada, identificar su versión y repetir estos recorridos antes de cada entrega interna.

## Fuera del primer piloto

- Uso sin conexión y sincronización posterior.
- Notificaciones push, cámara integrada y biometría.
- Administración completa, importación masiva de Excel y edición comercial extensa en el teléfono.
- Publicación en Google Play o App Store.

## Dependencias y decisiones abiertas

- Confirmar qué usuarios y teléfonos Android participarán en la prueba interna.
- Confirmar si el acceso con Microsoft es obligatorio desde la primera APK. El portal usa redirección OIDC; hay que validar el retorno desde el navegador del sistema a la app.
- Elegir el enfoque móvil tras la auditoría de la fase 2: contenedor híbrido para reutilizar el portal o interfaz móvil separada si los flujos clave no quedan cómodos con las plantillas actuales.
- Confirmar el entorno HTTPS de pruebas, cuentas de cada rol y datos de ejemplo sin información sensible real.

## Entrega de la fase 1

Este alcance sirve como lista de verificación para la auditoría móvil de la fase 2. La fase 2 debe medir cada recorrido en Android e iPhone, registrar fallos con pantalla y pasos de reproducción, y priorizar las correcciones antes de crear la APK.
