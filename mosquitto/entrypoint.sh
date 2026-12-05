#!/bin/sh
# Genera el fichero de contraseñas del broker a partir del entorno y arranca.
set -e
F=/mosquitto/config/passwd
: > "$F"
for par in "conector:$MQTT_PASS_CONECTOR" "historian:$MQTT_PASS_HISTORIAN" "modelos:$MQTT_PASS_MODELOS" \
           "servicios:$MQTT_PASS_SERVICIOS" "admin:$MQTT_PASS_ADMIN"; do
  u="${par%%:*}"; p="${par#*:}"
  [ -n "$p" ] && mosquitto_passwd -b "$F" "$u" "$p"
done
chmod 0700 "$F"
chown mosquitto:mosquitto "$F" 2>/dev/null || true
exec mosquitto -c /mosquitto/config/mosquitto.conf
