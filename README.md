# ITS — Portal Gestión de Cotización

Aplicación web Flask compatible con PostgreSQL y SQLite, basada en los campos comerciales A–S del libro de Excel entregado. Permite crear, versionar, aprobar y emitir cotizaciones con líneas de productos y servicios, PDF, adjuntos, comentarios, importación histórica, exportación, tablero y auditoría. Las solicitudes nuevas usan folios correlativos `ITS-SOL-005000`, `ITS-SOL-005001`, etc., siempre que la secuencia existente no sea mayor. PostgreSQL es el motor recomendado para producción; SQLite se conserva para desarrollo local y migración de instalaciones existentes.

## Instalación

```bash
cd its_cotizaciones
python -m venv .venv
source .venv/bin/activate # Windows: .venv\\Scripts\\activate
pip install -r requirements.txt
export ADMIN_PASSWORD='CAMBIAR_POR_CLAVE_FUERTE_12_CARACTERES'
export SECRET_KEY='GENERAR_SECRETO_LARGO_ALEATORIO'
python app.py
```

Abrir http://127.0.0.1:5000 — usuario inicial: `admin`. En Windows, sustituya `export` por `set` (CMD) o `$env:VARIABLE='valor'` (PowerShell).

## PostgreSQL y migración desde SQLite

La aplicación utiliza PostgreSQL cuando existe `DATABASE_URL`. Si la variable no está definida continúa usando `DATABASE_PATH` y SQLite.

Para permitir que otros portales internos consulten y registren contactos de clientes, configure `INTEGRATION_API_TOKEN` con un secreto largo y distinto de `SECRET_KEY`. La API interna exige `Authorization: Bearer <token>` y expone `GET` y `POST /api/integration/clients/<id>/contacts`. No publique este token en el repositorio ni lo entregue al navegador.

### Sincronización de estados con Oportunidades

Configure `QUOTES_PUBLIC_BASE_URL`, `QUOTE_STATUS_WEBHOOK_URL` y `QUOTE_STATUS_WEBHOOK_SECRET` según `.env.example`. El secreto del webhook debe ser independiente de `SECRET_KEY` y `INTEGRATION_API_TOKEN`, y debe coincidir con `QuoteStatusWebhook__Secret` en Oportunidades.

Cada transición genera un evento durable. Programe su entrega al menos una vez por minuto (systemd timer o cron) ejecutando desde el entorno de la aplicación:

```bash
flask --app app deliver-status-webhooks
```

### Avisos de avances por WhatsApp

El despachador usa una plantilla utility aprobada en Meta con variables de cuerpo para folio y estado, más un botón URL configurado como `https://<host-del-portal>/quote/{{1}}`. Configure `WHATSAPP_ADVANCE_TEMPLATE`, `WHATSAPP_ADVANCE_TEMPLATE_LANGUAGE`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID` y el host `QUOTES_PUBLIC_BASE_URL` después de validar la plantilla y el número en WhatsApp Manager. Mantenga `WHATSAPP_ADVANCE_NOTIFICATIONS_ENABLED=0` hasta completar la aprobación de Meta y la prueba piloto.

Programe `flask --app app deliver-whatsapp-advances` al menos una vez por minuto desde el entorno de la aplicación. El despachador vuelve a validar el móvil verificado y la preferencia, reintenta errores temporales con espera incremental y registra como enviado el mensaje aceptado por Cloud API. Los rechazos permanentes quedan en estado fallido. La aceptación de Cloud API no confirma que WhatsApp haya entregado o leído el mensaje.

Para un despliegue gradual, mantenga `WHATSAPP_ADVANCE_NOTIFICATIONS_ENABLED=0` hasta el piloto real. Luego use `WHATSAPP_ADVANCE_ALLOWED_USER_IDS` con los IDs internos de los vendedores habilitados, separados por comas, y active el interruptor global. La lista vacía bloquea el despacho. Los vendedores fuera de la lista conservan los avisos pendientes para una futura ampliación. Meta actualiza los acuses recibidos por el webhook firmado existente. Consulte el agregado sin teléfonos ni datos de solicitudes con `flask --app app whatsapp-advance-report`.

El comando es seguro para reintentos: solo procesa eventos pendientes y aplica espera incremental ante errores. Después del despliegue, cambie una solicitud integrada y compruebe que la cola no mantiene eventos vencidos:

```bash
flask --app app deliver-status-webhooks
```

Ejemplo de creación de una base vacía, ejecutado con una cuenta administradora de PostgreSQL:

```sql
CREATE ROLE its_cotizaciones LOGIN PASSWORD 'CAMBIAR_ESTA_CLAVE';
CREATE DATABASE its_cotizaciones OWNER its_cotizaciones;
```

Antes del primer arranque contra PostgreSQL, detener las escrituras y respaldar tanto `cotizaciones.db` como `data/attachments`. Luego instalar las dependencias, definir la conexión y ejecutar el migrador:

```powershell
$env:DATABASE_URL='postgresql://its_cotizaciones:CLAVE@127.0.0.1:5432/its_cotizaciones'
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe scripts\migrate_sqlite_to_postgres.py
```

En Linux:

```bash
export DATABASE_URL='postgresql://its_cotizaciones:CLAVE@127.0.0.1:5432/its_cotizaciones'
python -m pip install -r requirements.txt
python scripts/migrate_sqlite_to_postgres.py
```

El destino debe estar vacío. El migrador comprueba primero la integridad de SQLite, actualiza una copia temporal en memoria hasta la última migración disponible, crea el esquema PostgreSQL completo, preserva todos los identificadores, ajusta las secuencias y compara cantidad y huella SHA-256 del contenido de cada tabla. Si algo falla, la transacción PostgreSQL se revierte completa. No elimina ni modifica la base SQLite de origen.

Una vez terminada la copia, mantener `DATABASE_URL` en el servicio que ejecuta Gunicorn y arrancar la aplicación normalmente. Los adjuntos no están dentro de la base: `UPLOAD_FOLDER` debe apuntar a la copia persistente de `data/attachments`.

Para una instalación nueva sin datos SQLite, basta con definir `DATABASE_URL`, `ADMIN_PASSWORD` y `SECRET_KEY` antes del primer arranque. La aplicación crea el esquema y el administrador inicial bajo un bloqueo de migración PostgreSQL.

### Configuración de seguridad y límites

Los siguientes valores se pueden ajustar mediante variables de entorno:

- `LOGIN_MAX_ATTEMPTS=5`: intentos fallidos antes del bloqueo.
- `LOGIN_WINDOW_MINUTES=15`: ventana en la que se cuentan los intentos.
- `LOGIN_LOCK_MINUTES=15`: duración del bloqueo temporal.
- `MICROSOFT_CLIENT_ID`, `MICROSOFT_CLIENT_SECRET` y `MICROSOFT_TENANT_ID`: credenciales de Microsoft Entra ID y tenant autorizado.
- `OAUTH_ALLOWED_DOMAINS`: dominios corporativos permitidos, separados por coma (opcional).
- `MAIL_MICROSOFT_CLIENT_ID`, `MAIL_MICROSOFT_CLIENT_SECRET` y `MAIL_MICROSOFT_TENANT_ID`: credenciales de la aplicación Entra usada exclusivamente para enviar recuperaciones mediante Microsoft Graph.
- `MAIL_SENDER_ADDRESS=no-reply@its-dataforge.online`: buzón autorizado para enviar recuperaciones.
- `PASSWORD_RESET_BASE_URL=https://cotizaciones.its-dataforge.online`: origen HTTPS usado en los enlaces.
- `PASSWORD_RESET_EXPIRY_MINUTES=15`: vigencia de cada enlace de un solo uso.
- `IMPORT_MAX_ROWS=5000`: filas máximas aceptadas por importación.
- `IMPORT_PREVIEW_ROWS=100`: filas mostradas en la previsualización.
- `IMPORT_BATCH_HOURS=24`: vigencia de una importación pendiente de confirmar.
- `QUOTE_PAGE_SIZE=25`: cotizaciones mostradas por página.
- `QUOTE_NUMBER_START=5000`: primer correlativo mínimo para nuevas solicitudes `ITS-SOL-`. Si la secuencia existente ya es mayor, continúa desde el siguiente número sin renumerar registros anteriores.
- `ASSIGNMENT_TARGET_HOURS=24`: plazo objetivo para que un cotizador tome una solicitud; al vencer se marca visualmente como atrasada.
- `DISPLAY_TIMEZONE=America/Santiago`: zona horaria usada para fechas, horas y vencimientos visibles.
- `PLATFORM_VERSION`: etiqueta opcional de la versión visible en el portal y la app Android. Si no se define, se usa el hash corto del commit Git activo al arrancar el servicio.
- `UPLOAD_FOLDER=data/attachments`: almacenamiento privado de adjuntos.
- `ATTACHMENT_MAX_BYTES=10485760`: tamaño máximo de cada adjunto.
- `MAX_XLSX_UNCOMPRESSED=104857600`: tamaño descomprimido máximo del Excel, en bytes.

Las cotizaciones aceptan montos no negativos, margen entre 0 y 100, fechas ISO válidas y únicamente los estados definidos por la aplicación. Las importaciones deben usar `.xlsx`, contener 19 columnas A–S y ubicar cliente y descripción en las columnas L y M.

Para habilitar el acceso corporativo, registre en Microsoft Entra ID la URL de retorno `https://SU-DOMINIO/login/microsoft/callback`. El portal no crea usuarios desde Microsoft: sólo permite el acceso cuando el correo de la cuenta coincide con el correo o nombre de usuario de una cuenta ya registrada. En producción use HTTPS, `COOKIE_SECURE=1` y un `SECRET_KEY` persistente.

La recuperación de la contraseña local envía un enlace de un solo uso mediante Microsoft Graph. Use una aplicación Entra separada con permiso de aplicación `Mail.Send`, consentimiento administrativo y acceso restringido al buzón definido en `MAIL_SENDER_ADDRESS`. No reutilice la aplicación de inicio de sesión para otorgarle permisos de correo. Los tokens expiran, se almacenan únicamente como hash y al restablecer la contraseña se invalidan las sesiones anteriores del usuario.

La fábrica de aplicación aplica automáticamente las migraciones SQL pendientes y crea el administrador únicamente cuando la base está vacía. En Ubuntu, configure HTTPS con Nginx, `COOKIE_SECURE=1`, una clave `SECRET_KEY` persistente y respaldos de la base de datos y de `UPLOAD_FOLDER`. Ejecute la aplicación con Gunicorn.

```bash
gunicorn -w 2 --timeout 150 -b 127.0.0.1:5000 app:app
```

La conversión de una oferta a PDF permite hasta 120 segundos. El límite de 150 segundos de Gunicorn deja margen para preparar la oferta y responder si falla la conversión. Configure también `proxy_read_timeout 160s;` en el bloque de Nginx que reenvía las solicitudes a Gunicorn. Si existe otro proxy delante de Nginx, compruebe su límite para la misma solicitud.

Nunca exponga el servidor de desarrollo Flask directamente a Internet. Para despliegues de mayor escala, incorpore PostgreSQL, almacenamiento de objetos, respaldos automáticos y autenticación empresarial.

## Validación del portal desplegado

El 8 de diciembre de 2026 se comprobó que el portal redirige de HTTP a HTTPS,
sirve el inicio de sesión, la recuperación y sus recursos estáticos, y redirige
a Microsoft Entra al iniciar el acceso corporativo. Sin sesión, la página de
aprobaciones redirige al inicio de sesión. Las cookies de sesión incluyen
`Secure`, `HttpOnly` y `SameSite=Lax`.

**Pendiente de autorización de Microsoft Graph.** Cuando se autorice el permiso
`Mail.Send` de la aplicación de correo, iniciar una nueva recuperación con una
cuenta de prueba, confirmar la recepción y comprobar que el enlace permite
restablecer la contraseña una sola vez. La pantalla «Revisa tu correo» confirma
que el formulario respondió y aparece independientemente del resultado del envío.

Quedan por verificar de forma independiente en el servidor el regreso desde
Microsoft Entra con una sesión iniciada, la descarga de un PDF generado por
LibreOffice y los tiempos efectivos de Gunicorn y Nginx.

### Ensayo de restauración

El 8 de diciembre de 2026 se restauró en un entorno temporal el respaldo local
SQLite del 3 de diciembre junto con los archivos de `data/attachments`. Se
aplicaron las migraciones hasta `029_user_active` y se verificaron la integridad
de SQLite y sus claves foráneas. Se conservaron 2.640 cotizaciones, 2.665
versiones y 5.335 registros de auditoría. Los cuatro adjuntos se descargaron
con una sesión autorizada y su contenido coincidió con los archivos originales.

En el portal desplegado se confirmó HTTPS y el atributo `Secure` en la cookie
de sesión. El 8 de diciembre de 2026 se dio por cerrado el punto 3 con el
ensayo local sobre SQLite y las comprobaciones públicas. La restauración de un
respaldo del servidor y la persistencia de `SECRET_KEY` entre reinicios quedaron
sin verificar.

## Calidad y pruebas

```bash
pip install -r requirements-dev.txt
python -m ruff check .
python -m ruff format --check .
python -m unittest discover -s tests -v
python -m pip_audit -r requirements.txt
```

Para una validación aislada que no utiliza la base ni los adjuntos reales:

```bash
python scripts/run_validation_server.py --smoke-test
python scripts/run_validation_server.py
```

El segundo comando mantiene el servidor disponible en `http://127.0.0.1:5055`
hasta presionar `Ctrl+C`. En ambos modos la base y los adjuntos se crean en un
directorio temporal y se eliminan al cerrar el proceso.

### Sistema visual y revisión de interfaz

La interfaz usa los tokens, componentes y estados definidos en
`cotizaciones/static/theme.css`. La tipografía principal es `Segoe UI` con
`system-ui` y `sans-serif` como alternativas locales; no depende de fuentes
remotas. Los controles mantienen foco visible para teclado, objetivos táctiles
de al menos 44 px en navegación móvil y una variante sin animaciones cuando el
sistema solicita movimiento reducido.

Antes de entregar cambios visuales, revisar como mínimo:

- escritorio a 1440 × 900 px;
- móvil a 390 × 844 px;
- zoom del navegador al 200 %;
- navegación completa usando solo teclado;
- preferencia `prefers-reduced-motion: reduce`;
- tablas y formularios sin desbordamiento horizontal fuera de sus contenedores.

Para esta revisión se recomienda levantar una instancia aislada en el puerto
5055. El comando imprime las credenciales temporales y no toca los datos reales:

```bash
python scripts/run_validation_server.py --port 5055
```

El modo rápido valida además que login, estilos, JavaScript y favicon respondan
correctamente:

```bash
python scripts/run_validation_server.py --smoke-test
```

En servidores Ubuntu, la conversión de la plantilla corporativa a PDF requiere
LibreOffice Writer instalado en el sistema:

```bash
sudo apt-get update
sudo apt-get install -y libreoffice-writer
```

En Windows se utiliza Microsoft Word mediante PowerShell. La aplicación no
sustituye la plantilla corporativa por un diseño PDF alternativo.

Las pruebas verifican CSRF y bloqueo de login, validaciones, cabeceras HTTP, neutralización de fórmulas, importaciones, auditoría, roles, aislamiento entre usuarios, ventana de edición, migraciones, concurrencia, filtros, paginación, duplicados, cálculos comerciales, versiones, aprobación, PDF, adjuntos, comentarios y tablero. El flujo `.github/workflows/ci.yml` ejecuta estos controles en cada cambio cuando el proyecto está alojado en GitHub.

## Arquitectura

- `app.py`: punto de entrada compatible con Flask y Gunicorn.
- `cotizaciones/__init__.py`: fábrica y configuración de la aplicación.
- `cotizaciones/auth.py`: sesiones, roles y protección del login.
- `cotizaciones/quotes.py`: creación, consulta, edición y exportación.
- `cotizaciones/admin.py`: usuarios e importaciones históricas.
- `cotizaciones/commercial.py`: líneas, aprobación, versiones, comentarios, adjuntos y PDF.
- `cotizaciones/commercial_service.py`: cálculos y snapshots comerciales.
- `cotizaciones/dashboard.py`: indicadores y actividad reciente.
- `cotizaciones/pdf_builder.py`: composición del PDF corporativo.
- `cotizaciones/db.py`: conexiones compatibles con PostgreSQL y SQLite.
- `migrations/`: cambios de esquema SQLite versionados.
- `migrations_postgresql/`: esquema y cambios PostgreSQL versionados.
- `scripts/migrate_sqlite_to_postgres.py`: copia y verifica los datos existentes.
- `tests/`: pruebas de regresión y flujos críticos.

## Reglas de acceso

- Los usuarios creados desde la administración reciben una contraseña temporal y deben reemplazarla por otra de al menos 12 caracteres en su primer ingreso. Un administrador puede restablecerla y volver a exigir ese cambio.
- **Cartera de clientes:** el administrador registra, activa o desactiva clientes y asigna uno o varios vendedores. Al crear una solicitud, cada vendedor solo puede seleccionar clientes activos de su cartera; la autorización vuelve a validarse en el servidor al guardar.
- El nombre del cliente queda guardado como parte del histórico de la solicitud. Desactivar o renombrar el registro maestro no modifica cotizaciones anteriores.
- **Vendedor (usuario):** consulta las solicitudes de su cartera, edita sus borradores antes de enviarlos y gestiona el estado comercial de las ofertas aprobadas o enviadas.
- **Cotizador:** edita las solicitudes que tiene asignadas mientras están en borrador de oferta; puede pedir información a gerencia y descargar el formato oficial DOCX desde la ficha.
- **Administrador:** consulta todas las solicitudes, asigna cotizadores, responde solicitudes de información y edita las cotizaciones habilitadas.
- Tras la entrega de la oferta, el vendedor o administrador puede pedir una corrección durante 24 horas desde la última entrega o envío. Este plazo se valida en el servidor.
- Cada cotización tiene una versión. Si dos personas editan simultáneamente, el segundo guardado recibe una comparación y no sobrescribe los cambios anteriores.
- El historial muestra fecha, autor y diferencias campo por campo entre las versiones.
- Las importadas son cotizaciones históricas bloqueadas para usuarios normales, asignadas al administrador que importó.
- La importación presenta una previsualización, marca duplicados y solo guarda las filas nuevas después de una confirmación explícita.

## Flujo de estados

Los estados comerciales vigentes son **Referencial**, **Activa**, **Ganada**, **Perdida** y **Anulada**. El vendedor puede cambiarlos en una oferta aprobada o enviada y debe justificar el cambio; para marcarla como Ganada debe ingresar la orden de compra. El estado de la solicitud (por ejemplo, En cotización o Requiere información) y el de aprobación de la oferta son flujos distintos.

## Reglas financieras

Los montos CLP, USD, EUR y utilidad USD se ingresan manualmente y deben ser no negativos. El margen es un porcentaje entre 0 y 100. La plataforma no convierte monedas ni recalcula automáticamente utilidad o margen.

Cada cotización comercial utiliza una única moneda (`CLP`, `USD` o `EUR`). Por línea se calcula cantidad × precio unitario menos descuento y después se aplica el descuento global. La oferta muestra exclusivamente valores netos, sin agregar impuestos. Todos los cálculos monetarios se redondean a dos decimales en el servidor.

## Aprobación y emisión

El flujo documental es `borrador → en revisión → aprobada → enviada`. Un administrador puede aprobar o rechazar; el rechazo puede incluir un comentario. Cualquier modificación de datos o líneas crea una versión nueva, invalida la aprobación anterior y devuelve la cotización a borrador. Solo puede marcarse como enviada la misma versión que fue aprobada.

El PDF incluye cliente, versión, vigencia, moneda, descripción, productos y servicios, totales, condiciones de pago, notas, encabezado y numeración de páginas. Los borradores muestran una marca de agua. Los adjuntos admitidos son PDF, XLSX, DOCX, PNG y JPEG y requieren autorización sobre la cotización para descargarse.

## Notas de alcance

El sistema ya cubre creación, líneas comerciales, aprobación, versiones, adjuntos y PDF, pero todavía no envía correos ni se conecta con OneDrive, SharePoint, Power Automate, CRM o ERP. Para importar históricos con fórmulas, abrir/guardar primero el Excel original en Excel para garantizar que sus valores almacenados estén calculados.

Mejoras necesarias antes de producción corporativa: autenticación con Microsoft Entra ID y MFA, recuperación autoservicio y una política corporativa completa de contraseñas, limitación de acceso distribuida para despliegues con múltiples servidores, auditoría central inmutable, control de revisiones concurrentes, inspección antivirus de archivos y eliminación de cuentas controlada. Los controles actuales constituyen un prototipo funcional, no un sistema de seguridad empresarial completo.

## Fase 10 · Validación con colaboradores

Abrí la [ficha de observación](docs/validacion.html) desde el disco en Chrome. Usá el mismo equipo, navegador y ruta para toda la ronda. La descarga JSON sirve para análisis externo. La ficha no importa archivos ni sincroniza equipos.

1. Invitá a vendedores y cotizadores, dando prioridad a quienes tienen menos experiencia digital. Pedí su consentimiento. Usá códigos ficticios y evitá registrar información personal.
2. Ejecutá `python scripts/run_validation_server.py` en un entorno local de prueba. Con el administrador prepará perfiles de prueba, clientes asignados y solicitudes en distintos estados. Usá cada perfil por separado. Los datos del servidor temporal se eliminan al detenerlo. La ficha conserva sus registros aparte.
3. Leé las consignas de la ficha. Mantené equivalentes la dificultad, los perfiles y los dispositivos entre rondas. Usá «Inicial» para una referencia medida y «Actual» para la versión que se evalúa. Si no hay datos anteriores, medí la versión de hoy como referencia para el siguiente cambio. No atribuyas mejoras a las fases anteriores sin evidencia.
4. Para soporte, dividí las consultas relacionadas con el flujo por las solicitudes del mismo período y multiplicá por 100. Dejá el campo vacío si falta información o no hubo solicitudes. Con referencia cero no se calcula reducción porcentual.
5. Revisá los abandonos y las tareas con ayuda por perfil en el archivo descargado. Anotá qué paso generó la dificultad, acordá un cambio y repetí la prueba con casos equivalentes. Interpretá siempre los tiempos junto con los abandonos. Eliminá los registros locales cuando ya no sean necesarios.
