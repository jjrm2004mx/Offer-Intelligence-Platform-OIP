#!/usr/bin/env bash
# Corre un comando de la imagen del Core contra oip-db (CMP-23; docs/operacion/runbook.md).
#
#   deploy/oip-contenedor.sh oip config cargar /app/config/oip-config.yaml
#   OIP_DATOS_DIR="$PWD/tests/fixtures/archivos" OIP_BASE=oip_poc \
#       deploy/oip-contenedor.sh oip cargar /datos/b34a.jsonl
#   OIP_BASE=oip_poc deploy/oip-contenedor.sh alembic -c /app/alembic.ini current
#
# - config/ del repo se monta en /app/config en solo lectura (no está en la imagen), con :z
#   (etiqueta SELinux compartida, como los Quadlets): con :Z, montar ~/oip/config
#   (OIP_CONFIG_DIR) le quitaba la lectura a oip-web, oip-ingesta y oip-avisos.
# - OIP_CONFIG apunta a /app/config/oip-config.yaml. `oip adquisicion ...` no va por aquí:
#   entra como oip_ingesta (podman exec oip-ingesta oip adquisicion estado).
# - OIP_DATOS_DIR (opcional) se monta en /datos en solo lectura, para `oip cargar`.
# - La contraseña llega como podman secret (oip_db_password); la URL va sin ella (RNF-8).
#   Este script no lee, no imprime y no recibe la contraseña.
# - Solo habla con oip-db por la red interna oip-core; no publica puertos (DEC-178).
#
# Variables: OIP_BASE (oip), OIP_IMAGEN (localhost/oip-core:latest), OIP_CONFIG_DIR
# (<repo>/config), OIP_DATOS_DIR (sin valor: no se monta).
set -euo pipefail

if [[ $# -eq 0 ]]; then
    echo "uso: $0 <comando> [argumentos...]   (por ejemplo: oip config cargar ...)" >&2
    exit 2
fi

raiz="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
base="${OIP_BASE:-oip}"
imagen="${OIP_IMAGEN:-localhost/oip-core:latest}"
config="${OIP_CONFIG_DIR:-${raiz}/config}"
datos="${OIP_DATOS_DIR:-}"

if [[ ! "${base}" =~ ^[a-z_][a-z0-9_]{0,62}$ ]]; then
    echo "OIP_BASE: nombre de base no válido (minúsculas, dígitos y _)" >&2
    exit 2
fi
if [[ ! -d "${config}" ]]; then
    echo "OIP_CONFIG_DIR: no existe el directorio de configuración" >&2
    exit 2
fi

argumentos=(
    --rm
    --network oip-core
    --secret oip_db_password,type=mount,target=/run/secrets/oip_db_password
    --env "OIP_DATABASE_URL=postgresql://oip@oip-db:5432/${base}"
    --env "OIP_CONFIG=/app/config/oip-config.yaml"
    --volume "${config}:/app/config:ro,z"
    --read-only
    --security-opt no-new-privileges
)
if [[ -n "${datos}" ]]; then
    if [[ ! -d "${datos}" ]]; then
        echo "OIP_DATOS_DIR: no existe el directorio de datos" >&2
        exit 2
    fi
    argumentos+=(--volume "${datos}:/datos:ro,Z")
fi

exec podman run "${argumentos[@]}" "${imagen}" "$@"
