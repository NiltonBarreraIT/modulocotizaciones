# Prototipo Android ITS

## Enfoque

Usar Trusted Web Activity (TWA) para abrir el portal HTTPS con un navegador compatible del teléfono. Esto conserva el origen web y permite aprovechar sus flujos de Microsoft, adjuntos y PDF. El navegador que elija Android puede ser distinto del usado en las capturas; las sesiones y esos flujos deben probarse de nuevo dentro de la APK. La aplicación Flask y la base de datos continúan en el servidor.

La base web incluye ahora `manifest.webmanifest`, su enlace en la plantilla principal e iconos PNG cuadrados de 192 y 512 píxeles derivados del logo existente. Antes de distribuir la APK, revisar el icono en un teléfono real para confirmar legibilidad. No se activa caché de páginas autenticadas ni servicio sin conexión.

## Para generar la primera APK

Comprobación local posterior a preparar los iconos: la URL pública del manifiesto devuelve 404 y este equipo no tiene `java`, `adb`, `gradle` ni `bubblewrap` disponibles en el PATH. Por ello todavía no se puede iniciar Bubblewrap desde el dominio ni compilar una APK aquí.

1. Desplegar la versión que sirve `https://cotizaciones.its-dataforge.online/static/manifest.webmanifest` y comprobar que el navegador puede leerla con HTTPS.
2. Verificar la instalabilidad y el aspecto del icono en Chrome Android.
3. Instalar JDK y Android SDK; en este equipo no se detectaron `java`, `gradle` ni `adb` en el PATH.
4. Inicializar el proyecto con Bubblewrap desde el manifiesto público: `bubblewrap init --manifest=https://cotizaciones.its-dataforge.online/static/manifest.webmanifest`.
5. Elegir un identificador de paquete definitivo, por ejemplo `cl.itsolutions.cotizaciones`, y una clave de firma que se resguarde fuera del repositorio. Generar el APK con `bubblewrap build`.
6. Publicar `/.well-known/assetlinks.json` en el mismo dominio con el identificador y la huella SHA-256 de la clave de firma. La asociación debe verificarse para que la app abra como TWA sin barra de navegador; si falla, se abre como Custom Tab.
7. Instalar en un Android real y repetir las pruebas de acceso local y Microsoft, nueva solicitud, adjuntos, PDF, navegación atrás y pérdida de conexión.

La APK será para pruebas internas. Para publicar en Google Play se prepara el AAB y se revisa la firma usada por Play antes de actualizar `assetlinks.json`.

## Criterio para cerrar el prototipo

Existe una APK firmada e instalada en un Android real, el dominio está verificado y todos los recorridos de la fase 1 se completan desde la app. Hasta entonces el proyecto es una base web para el prototipo, no una APK validada.
