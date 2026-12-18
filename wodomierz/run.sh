#!/usr/bin/with-contenv bashio
# shellcheck shell=bash
# Dane brokera MQTT z Supervisora (dodatek Mosquitto); hasła nie trafiają do logu.
if bashio::services.available "mqtt"; then
    export MQTT_HOST="$(bashio::services mqtt 'host')"
    export MQTT_PORT="$(bashio::services mqtt 'port')"
    export MQTT_USER="$(bashio::services mqtt 'username')"
    export MQTT_PASSWORD="$(bashio::services mqtt 'password')"
    export MQTT_SSL="$(bashio::services mqtt 'ssl')"
    bashio::log.info "Broker MQTT: ${MQTT_HOST}:${MQTT_PORT}"
else
    bashio::log.fatal "Brak usługi MQTT - zainstaluj i uruchom dodatek Mosquitto broker oraz integrację MQTT."
    exit 1
fi
bashio::log.info "Odbiorniki RTL-SDR:"
timeout 5 rtl_test -t 2>&1 | grep -E "Found|^  [0-9]+:|No supported" | while read -r l; do bashio::log.info "  ${l}"; done || true
exec python3 -m wodomierz_ha
