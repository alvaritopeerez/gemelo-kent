#!/usr/bin/env bash
# Punto único de mando del gemelo en Linux o macOS. Mismas órdenes que gemelo.ps1.
set -euo pipefail
cd "$(dirname "$0")"
orden="${1:-ayuda}"; arg="${2:-}"
# En Linux las carpetas montadas son del usuario que lanza el script: las órdenes que escriben resultados
# o modelos corren con su uid para poder escribir en ellas (en Windows y Mac Docker Desktop no hace falta).
COMO_YO="--user $(id -u):$(id -g) -e MPLCONFIGDIR=/tmp"
DEV=(-p kent-dev -f docker-compose.yml -f docker-compose.dev.yml --env-file .env.dev)

preparar() {
  case "$PWD" in *OneDrive*|*Dropbox*|*"Google Drive"*|*iCloud*)
    echo "AVISO: el proyecto está en una carpeta sincronizada. Si la construcción falla con 'invalid file request', márcala para mantenerla siempre en el equipo o cópiala a una carpeta local." >&2 ;;
  esac
  [ -f .env ] || { cp .env.example .env; echo "Creado .env a partir de .env.example"; }
  [ -f .env.dev ] || cp .env.dev.example .env.dev
  mkdir -p copias datos_muestra
}
leer_env() { grep "^$1=" .env | cut -d= -f2-; }

case "$orden" in
  arrancar) preparar; docker compose up -d --build
            echo "Interfaz http://localhost:8000 · Grafana http://localhost:3000 · Modelos http://localhost:8001/docs" ;;
  parar)    docker compose stop grafana servicios
            docker compose stop modelos conector-ea conector-openmeteo historian
            docker compose stop influxdb mosquitto ;;
  estado)   docker compose ps ;;
  logs)     if [ -n "$arg" ]; then docker compose logs --tail 100 -f "$arg"; else docker compose logs --tail 50; fi ;;
  calibrar) docker compose run --rm --no-deps $COMO_YO modelos python modelos/calibrar.py --version "${arg:-1.2}"
            docker compose restart modelos ;;
  calibrar-historico) docker compose run --rm --no-deps $COMO_YO -v "$PWD/datos_historicos:/app/datos_historicos:ro" modelos python modelos/calibrar_historico.py --version "${arg:-2.1}"
            docker compose restart modelos ;;
  pruebas)  docker compose run --rm --no-deps --build modelos python -m pytest -q pruebas ;;
  validar)  docker compose run --rm --no-deps $COMO_YO modelos python modelos/validar_operacion.py --desde "${arg:-2026-12-05T21:00:00Z}" ;;
  copia)    preparar; f=$(date +%Y%m%d_%H%M%S); mkdir -p "copias/$f"
            docker compose exec -T influxdb influxd backup -portable "/copias/$f/influx"
            docker compose run --rm --no-deps --user root -v "$PWD/copias:/copias" --entrypoint tar conector-ea czf "/copias/$f/lago.tgz" -C /lago .
            docker compose run --rm --no-deps --user root -v "$PWD/copias:/copias" -v kent_registros:/registros --entrypoint tar conector-ea czf "/copias/$f/registros.tgz" -C /registros .
            cp -r modelos/repositorio "copias/$f/repositorio"; echo "Copia en copias/$f" ;;
  restaurar) [ -n "$arg" ] || { echo "uso: ./gemelo.sh restaurar copias/AAAAMMDD_HHMMSS"; exit 1; }
            f=$(basename "$arg")
            docker compose stop historian modelos conector-ea
            docker compose exec -T influxdb influx -username "$(leer_env INFLUX_ADMIN_USER)" -password "$(leer_env INFLUX_ADMIN_PASS)" -execute "DROP DATABASE kent"
            docker compose exec -T influxdb influxd restore -portable -db kent "/copias/$f/influx"
            docker compose run --rm --no-deps --user root -v "$PWD/copias:/copias" --entrypoint tar conector-ea xzf "/copias/$f/lago.tgz" -C /lago
            docker compose start conector-ea historian modelos ;;
  muestra)  docker compose run --rm --no-deps -v "$PWD/datos_muestra:/salida" --entrypoint sh conector-ea -c "cp -r /lago/raw/ea/readings /salida/" ;;
  ensayo-arrancar)
            preparar
            # "demo": las 9 h de calma pasan en unos 15 s; desde ahí, a 120x, se ve subir el río: VIGILANCIA a los ~25 s y AVISO a los ~60 s.
            if [ "$arg" = demo ]; then export RAPIDO_HASTA=2026-11-30T13:00:00Z; else export RAPIDO_HASTA=; fi
            export FACTOR_RAPIDO=2000
            docker compose "${DEV[@]}" down -v 2>/dev/null   # cada ensayo empieza limpio
            docker compose "${DEV[@]}" up -d --build; echo "Ensayo: http://localhost:8100" ;;
  ensayo-parar) docker compose "${DEV[@]}" down -v ;;
  *) sed -n '2,3p' "$0"; grep -E '^  [a-z-]+\)' "$0" | sed 's/).*//' ;;
esac
