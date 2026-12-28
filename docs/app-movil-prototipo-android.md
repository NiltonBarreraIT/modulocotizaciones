# Prototipo Android ITS

## Enfoque

Usar Trusted Web Activity (TWA) para abrir el portal HTTPS con un navegador compatible del teléfono. Esto conserva el origen web y permite aprovechar sus flujos de Microsoft, adjuntos y PDF. El navegador que elija Android puede ser distinto del usado en las capturas; las sesiones y esos flujos deben probarse de nuevo dentro de la APK. La aplicación Flask y la base de datos continúan en el servidor.

La base web incluye ahora `manifest.webmanifest`, su enlace en la plantilla principal e iconos PNG cuadrados de 192 y 512 píxeles derivados del logo existente. Antes de distribuir la APK, revisar el icono en un teléfono real para confirmar legibilidad. No se activa caché de páginas autenticadas ni servicio sin conexión.

## Para generar la primera APK

Estado actual: el manifiesto, los iconos y `/.well-known/assetlinks.json` están publicados y responden 200. Bubblewrap generó el proyecto de `android/`, la APK de prueba `android/app-release-signed.apk` y el AAB `android/app-release-bundle.aab`. El paquete es `cl.itsolutions.cotizaciones`, versión 2. La APK tiene firma v2/v3 válida. El usuario la instaló en Android y confirmó acceso con Microsoft, adjuntos, descarga de PDF, edición y envío de un borrador. Una captura de la APK muestra el portal sin barra de dirección, consistente con TWA verificada. Faltan las comprobaciones de navegación, conexión, sesión y permisos del vendedor.

La clave `android/android.keystore` es solo para el prototipo y está excluida de Git. Su alias es `itsprototype`. Para compilar en otro equipo hay que crear o recibir una clave apropiada y ajustar `signingKey` en `android/twa-manifest.json`. Las compilaciones de producción deben usar una clave de publicación resguardada y actualizar la huella publicada en `assetlinks.json`.

1. Revisar el aspecto del icono en la pantalla de inicio.
2. Completar las pruebas de navegación atrás, pérdida de conexión, sesión vencida y permisos del vendedor desde la APK.
3. Para otra compilación local, ejecutar `npx --yes @bubblewrap/cli build` desde `android/` con JDK 17 y Android SDK configurados.

La APK será para pruebas internas. Para publicar en Google Play se prepara el AAB y se revisa la firma usada por Play antes de actualizar `assetlinks.json`.

## Criterio para cerrar el prototipo

Existe una APK firmada e instalada en un Android real y una captura sin barra de dirección. El usuario confirma edición y envío de borrador. Para cerrar el piloto falta comprobar navegación atrás, pérdida de conexión, sesión vencida y el recorrido con una cuenta de vendedor.
