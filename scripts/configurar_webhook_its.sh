#!/usr/bin/env bash
# Ejecutar manualmente como root en el servidor ITS después de actualizar main.
set +x
set -euo pipefail
[[ $EUID == 0 && -t 0 && -t 1 ]] || { echo "Usa una terminal privada como root."; exit 1; }
cd /opt/modulocotizaciones
unit=modulocotizaciones.service
conf=/etc/modulocotizaciones-whatsapp.env
drop=/etc/systemd/system/$unit.d
for file in cotizaciones/{__init__,security,whatsapp_webhook}.py migrations_postgresql/025_whatsapp_receipts.sql; do
    sudo -u cotizaciones test -r "$file" || { echo "No se puede leer $file"; exit 1; }
done
read -rp 'Phone Number ID de Meta (solo dígitos): ' phone
[[ $phone =~ ^[0-9]{8,24}$ ]] || { echo "Revisa el identificador."; exit 1; }
read -rsp 'App Secret de la aplicación Meta (entrada oculta): ' secret
echo
[[ $secret =~ ^[a-zA-Z0-9_-]{16,128}$ ]] || { echo "Revisa el App Secret."; exit 1; }
umask 077
mkdir -p /root/backups
backup=$(mktemp /root/backups/its_cotizaciones_XXXXXXXX.dump)
sudo -u postgres pg_dump -Fc its_cotizaciones > "$backup"
pg_restore --list "$backup" >/dev/null
echo "Respaldo creado en $backup"
token=$(openssl rand -hex 32)
temp=$(mktemp /etc/.its-wa-XXXXXXXX)
trap 'rm -f -- "$temp"' EXIT
printf 'WHATSAPP_VERIFY_TOKEN=%s\nWHATSAPP_APP_SECRET=%s\nWHATSAPP_PHONE_NUMBER_ID=%s\n' "$token" "$secret" "$phone" > "$temp"
unset secret
if [[ -f $conf ]]; then
    cp "$conf" "$backup.previous-env"
fi
mv "$temp" "$conf"
umask 022
mkdir -p "$drop"
printf '[Service]\nEnvironmentFile=%s\n' "$conf" > "$drop/50-whatsapp.conf"
systemctl daemon-reload
systemctl restart "$unit"
for attempt in {1..15}; do
    sleep 2
    if curl -fsS --max-time 3 http://127.0.0.1:8100/login >/dev/null 2>&1; then
        break
    fi
done
systemctl is-active --quiet "$unit"
curl -fsS --max-time 5 http://127.0.0.1:8100/login >/dev/null
sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d its_cotizaciones -c 'SELECT count(*) FROM whatsapp_receipts;'
url=https://cotizaciones.its-dataforge.online/api/whatsapp/webhook
status=$(curl -sS --max-time 10 -o /dev/null -w '%{http_code}' "$url")
[[ $status == 403 ]] || { echo "HTTP público inesperado $status. No verifiques aún."; exit 1; }
echo "Ruta pública activa. Copia el nuevo Verify token en Meta. No compartas esta pantalla."
printf '%s\n' "$token"
