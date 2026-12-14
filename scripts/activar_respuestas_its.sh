#!/usr/bin/env bash
# La configuración de recepción debe existir antes de activar las respuestas.
set +x
set -euo pipefail
[[ $EUID == 0 && -t 0 && -t 1 ]] || { echo "Usa una terminal privada como root."; exit 1; }
cd /opt/modulocotizaciones
unit=modulocotizaciones.service
conf=/etc/modulocotizaciones-whatsapp.env
[[ -f "$conf" && ! -L "$conf" ]] || { echo "Falta la configuración de recepción."; exit 1; }
for key in APP_SECRET VERIFY_TOKEN PHONE_NUMBER_ID; do
    grep -q "^WHATSAPP_${key}=." "$conf" || { echo "Falta $key"; exit 1; }
done
for f in cotizaciones/{__init__,admin,whatsapp,whatsapp_chat,whatsapp_delivery,whatsapp_webhook}.py templates/{base,user_edit,whatsapp}.html migrations_postgresql/026_whatsapp_chat.sql; do
    sudo -u cotizaciones test -r "$f" || { echo "No se puede leer $f"; exit 1; }
done
sudo -u cotizaciones .venv/bin/python -c 'from cryptography.fernet import Fernet; import cotizaciones.whatsapp_delivery'
read -rp 'Correo corporativo del superadministrador piloto: ' email
[[ $email =~ ^[a-zA-Z0-9_.+-]+@[a-zA-Z0-9.-]+$ ]] || { echo "Correo inválido."; exit 1; }
count=$(sudo -u postgres psql -XAt -v ON_ERROR_STOP=1 -d its_cotizaciones -v email="$email" <<'SQL'
SELECT COUNT(*) FROM users u JOIN effective_user_roles r ON r.user_id=u.id
WHERE lower(trim(u.email))=lower(:'email') AND u.is_active=1 AND r.code='superadmin';
SQL
)
[[ $count == 1 ]] || { echo "No se encontró un único superadministrador activo."; exit 1; }
read -rsp 'Access token de WhatsApp de Meta (oculto): ' token
echo
[[ $token =~ ^[a-zA-Z0-9_.~-]{20,4096}$ ]] || { echo "Formato de token inválido."; exit 1; }
status=$(printf 'Authorization: Bearer %s\n' "$token" | curl -sS -o /dev/null -w '%{http_code}' --max-time 12 -H @- 'https://graph.facebook.com/v27.0/me?fields=id')
[[ $status == 200 ]] || { echo "Meta respondió HTTP $status. Revisa la vigencia del token. No se cambió la configuración."; exit 1; }
umask 077
mkdir -p /root/backups
backup=$(mktemp /root/backups/its_chat_XXXXXXXX.dump)
sudo -u postgres pg_dump -Fc its_cotizaciones > "$backup"
pg_restore --list "$backup" >/dev/null
cp "$conf" "$backup.previous-env"
chmod 600 "$backup.previous-env"
echo "Respaldo de base y configuración en $backup y $backup.previous-env"
temp=$(mktemp /etc/.its-chat-XXXXXXXX)
trap 'rm -f -- "$temp"' EXIT
grep -vE '^WHATSAPP_(ACCESS_TOKEN|PILOT_EMAIL)=' "$conf" > "$temp"
printf '\nWHATSAPP_PILOT_EMAIL=%s\nWHATSAPP_ACCESS_TOKEN=%s\n' "$email" "$token" >> "$temp"
unset token
mv "$temp" "$conf"
systemctl restart "$unit"
for attempt in {1..15}; do
    sleep 2
    if curl -fsS --max-time 3 http://127.0.0.1:8100/login >/dev/null 2>&1 && systemctl is-active --quiet "$unit"; then
        sudo -u postgres psql -X -v ON_ERROR_STOP=1 -d its_cotizaciones -c 'SELECT count(*) AS pendientes FROM whatsapp_replies;'
        echo "Servicio activo. Habilita tu usuario en Mi WhatsApp y envía Hola."
        exit 0
    fi
done
echo "No se pudo comprobar el portal. Restaurando configuración anterior."
install -m 600 "$backup.previous-env" "$conf"
systemctl restart "$unit"
exit 1
