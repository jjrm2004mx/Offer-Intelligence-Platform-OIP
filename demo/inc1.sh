#!/usr/bin/env bash
# Demo del Inc. 1 "Ver el motor" (issue #71; docs/incrementos/inc1-ver-el-motor.md).
#
#   demo/inc1.sh estado      git, imagen, migración, oip_demo y el puerto (no cambia nada)
#   demo/inc1.sh base        crea oip_demo si no existe, la migra y registra la configuración
#   demo/inc1.sh cargar      carga demo/datos/inc1-ver-el-motor.jsonl a un instante fijo
#   demo/inc1.sh verificar   compara lo cargado con lo esperado (demo/README.md)
#   demo/inc1.sh lector      vistas reporting.* y el rol de solo lectura oip_demo_lector
#   demo/inc1.sh metabase    levanta Metabase en 127.0.0.1:<MB_PUERTO>
#   demo/inc1.sh tablero     arma el tablero e imprime su enlace
#   demo/inc1.sh apagar      detiene Metabase (conserva todo)
#   demo/inc1.sh borrar      borra TODO lo de la demo (no toca oip)
#
# MB_PUERTO: puerto de Metabase, siempre en 127.0.0.1 (3100 si no se da). Si está ocupado, usa
# otro con el mismo valor en estado, metabase y tablero (o export MB_PUERTO=3200 una vez):
#   MB_PUERTO=3200 demo/inc1.sh metabase
#
# Reglas (CLAUDE.md §2): solo la base oip_demo; nunca la base oip, su volumen oip-db-datos, el
# secreto oip_db_password ni ~/oip/respaldos. Ninguna contraseña se imprime: viven en podman
# secrets y llegan a psql por la entrada estándar o a los contenedores montadas. Puertos solo
# en 127.0.0.1 (DEC-178). Ningún paso consulta comercios (DEC-194).
set -euo pipefail

raiz="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${raiz}"

BASE=oip_demo
LECTOR=oip_demo_lector
ARCHIVO=inc1-ver-el-motor.jsonl
# Instantes fijos (DEC-278): la configuración antes de las observaciones y la carga a la hora
# para la que se diseñaron los datos, para que el resultado no dependa del reloj.
INSTANTE_CONFIG="2026-11-01T00:00:00-08:00"
INSTANTE_CARGA="2026-11-30T09:00:00-08:00"

MB_CONTENEDOR=oip-demo-metabase
MB_VOLUMEN=oip-demo-metabase-datos
# Siempre en 127.0.0.1 (DEC-178); solo cambia el número.
MB_PUERTO="${MB_PUERTO:-3100}"
if [[ ! "${MB_PUERTO}" =~ ^[1-9][0-9]{3,4}$ ]] || (( MB_PUERTO < 1024 || MB_PUERTO > 65535 )); then
    echo "MB_PUERTO: un número de 1024 a 65535 (3100 si no se da)" >&2
    exit 2
fi
MB_IMAGEN="docker.io/metabase/metabase:v0.65.7.4@sha256:ded17382dc43fc267958010035f61b0e446cf715edc943ec3df49dd30a20e611"
SECRETOS=(oip_demo_lector_password oip_demo_mb_admin_password oip_demo_mb_cifrado)
ETIQUETA="oip.demo=inc1"

contenedor() { OIP_BASE="${BASE}" "${raiz}/deploy/oip-contenedor.sh" "$@"; }
psql_oip() { podman exec -i oip-db psql -X -q -v ON_ERROR_STOP=1 -U oip "$@"; }
consulta() { podman exec oip-db psql -X -At -v ON_ERROR_STOP=1 -U oip -d "${BASE}" -c "$1"; }
existe_base() {
    [[ "$(podman exec oip-db psql -X -At -U oip -d postgres \
        -c "SELECT 1 FROM pg_database WHERE datname = '${BASE}'")" == "1" ]]
}
existe_secreto() { podman secret inspect "$1" >/dev/null 2>&1; }
paso() { printf '\n== %s\n' "$*"; }
# Algo escucha en ese puerto (en 127.0.0.1 o en otra interfaz).
puerto_ocupado() { [[ -n "$(ss -Hltn "sport = :${MB_PUERTO}")" ]]; }
# "127.0.0.1:<puerto>" que publica el contenedor de Metabase, aunque esté detenido. La plantilla
# usa el campo de Go (HostIP): {{.HostIp}} solo existe en podman reciente (podman#29164).
puerto_publicado() {
    podman container inspect --format \
        '{{range $p, $b := .HostConfig.PortBindings}}{{range $b}}{{.HostIP}}:{{.HostPort}}{{end}}{{end}}' \
        "${MB_CONTENEDOR}" || true
}

estado() {
    paso "Repo"
    git --no-pager log -1 --oneline
    git status --short --branch
    paso "Imagen del Core"
    podman image inspect --format '{{.Created}}' localhost/oip-core:latest
    paso "Migración: head de la imagen"
    contenedor alembic -c /app/alembic.ini heads
    paso "Base ${BASE}"
    if existe_base; then
        echo "existe"
        contenedor alembic -c /app/alembic.ini current
        echo "cargas: $(consulta 'SELECT count(*) FROM load_run' 2>/dev/null || echo 'sin tablas')"
    else
        echo "no existe (la crea: demo/inc1.sh base)"
    fi
    paso "Puerto de Metabase: 127.0.0.1:${MB_PUERTO} (MB_PUERTO; 3100 si no se da)"
    local publicado=""
    if podman container exists "${MB_CONTENEDOR}"; then
        publicado="$(puerto_publicado)"
        echo "${MB_CONTENEDOR} ya existe, publicado en ${publicado:-ningún puerto}"
    fi
    if ! puerto_ocupado; then
        echo "libre"
    elif [[ "${publicado}" == "127.0.0.1:${MB_PUERTO}" && "$(podman container inspect \
            --format '{{.State.Running}}' "${MB_CONTENEDOR}")" == "true" ]]; then
        echo "en uso por ${MB_CONTENEDOR} (la demo)"
    else
        echo "OCUPADO por otro servicio: usa otro, por ejemplo MB_PUERTO=3200 demo/inc1.sh estado"
    fi
}

base() {
    if existe_base; then
        local cargas
        cargas="$(consulta 'SELECT count(*) FROM load_run' 2>/dev/null || echo 0)"
        if [[ "${cargas}" != "0" ]]; then
            echo "${BASE} ya tiene ${cargas} carga(s). Para empezar de cero: demo/inc1.sh borrar" >&2
            exit 1
        fi
        paso "${BASE} ya existe y está vacía"
    else
        paso "Creando ${BASE}"
        podman exec oip-db createdb -U oip "${BASE}"
    fi
    paso "Migrando ${BASE} a head"
    contenedor alembic -c /app/alembic.ini upgrade head
    contenedor alembic -c /app/alembic.ini current
    paso "Registrando la configuración (config/oip-config.yaml, sin cambios)"
    contenedor oip config cargar /app/config/oip-config.yaml --instante "${INSTANTE_CONFIG}"
}

cargar() {
    if [[ "$(consulta "SELECT count(*) FROM load_run WHERE file_name = '${ARCHIVO}'")" != "0" ]]; then
        echo "${ARCHIVO} ya está cargado en ${BASE}. Para repetir: borrar y volver a base." >&2
        exit 1
    fi
    paso "Cargando ${ARCHIVO} en ${BASE} al instante ${INSTANTE_CARGA}"
    OIP_DATOS_DIR="${raiz}/demo/datos" contenedor oip cargar "/datos/${ARCHIVO}" \
        --instante "${INSTANTE_CARGA}"
}

verificar() {
    local obtenido esperado
    paso "Carga"
    consulta "SELECT file_name || ': cargados=' || loaded || ' rechazados=' || rejected
              || ' duplicados=' || duplicates FROM load_run ORDER BY started_at"
    paso "Rechazos"
    consulta "SELECT line_number || ' | ' || reason FROM load_rejection ORDER BY line_number"
    paso "Evaluaciones (producto | resultado | nivel | canal | motivo principal)"
    obtenido="$(consulta "
        SELECT coalesce(o.title, '(rechazado r' || e.line_number || ')') || ' | ' || e.result
               || ' | ' || coalesce(e.alert_level, '-') || ' | ' || coalesce(e.chosen_channel, '-')
               || ' | ' || coalesce(e.main_reason, e.rejection_reason, '-')
        FROM evaluation AS e
        LEFT JOIN LATERAL (SELECT p.title FROM price_observation AS p
                           WHERE p.observation_id = e.offer_observation_id LIMIT 1) AS o ON true
        ORDER BY 1")"
    printf '%s\n' "${obtenido}"
    paso "Oportunidades abiertas"
    consulta "SELECT count(*) FROM open_opportunity"

    esperado="$(cat <<'FIN'
(rechazado r22) | RECHAZADA_VALIDACION | - | - | PRECIO INVÁLIDO
(rechazado r23) | RECHAZADA_VALIDACION | - | - | DOMINIO NO AUTORIZADO
Batidora de pedestal 5 qt (demo) | REVISION_MANUAL | - | - | SIN HISTORIAL SUFICIENTE
DemoGame Consola CX | REVISION_MANUAL | - | - | SIN REFERENCIA DE USADOS
Lampara de escritorio LED (demo) | DESCARTADA | - | - | MARGEN NEGATIVO
Perfume eau de parfum 100 ml (demo) | NIVEL_ASIGNADO | MUY_RECOMENDABLE | local | -
Sierra circular 7-1/4 pulg. (demo) | DESCARTADA | - | - | MERCADO YA BARATO
Sierra circular 7-1/4 pulg. (demo) | NIVEL_ASIGNADO | COMPRAR_YA | amazon | -
FIN
)"
    local carga oportunidades
    carga="$(consulta "SELECT loaded || '/' || rejected FROM load_run WHERE file_name = '${ARCHIVO}'")"
    oportunidades="$(consulta 'SELECT count(*) FROM open_opportunity')"
    paso "Comparación con lo esperado"
    if [[ "$(LC_ALL=C sort <<<"${obtenido}")" == "$(LC_ALL=C sort <<<"${esperado}")" \
          && "${carga}" == "21/4" && "${oportunidades}" == "2" ]]; then
        echo "COINCIDE: 21 cargados, 4 rechazados, 8 evaluaciones y 2 oportunidades."
    else
        echo "NO COINCIDE. Diferencias (< esperado, > obtenido):"
        diff <(LC_ALL=C sort <<<"${esperado}") <(LC_ALL=C sort <<<"${obtenido}") || true
        echo "carga=${carga} (esperado 21/4), oportunidades=${oportunidades} (esperado 2)"
        exit 1
    fi
}

crear_secreto() {
    if existe_secreto "$1"; then
        echo "secreto $1: ya existe"
    else
        openssl rand -hex 32 | tr -d '\n' | podman secret create --label "${ETIQUETA}" "$1" - >/dev/null
        echo "secreto $1: creado"
    fi
}

lector() {
    existe_base || { echo "${BASE} no existe: demo/inc1.sh base" >&2; exit 1; }
    paso "Secretos de la demo"
    for s in "${SECRETOS[@]}"; do crear_secreto "${s}"; done
    paso "Vistas reporting.* y rol ${LECTOR} (solo lectura)"
    psql_oip -d "${BASE}" < "${raiz}/demo/sql/reporting.sql"
    # La contraseña va por la entrada estándar (printf es interno de bash): no aparece en la
    # lista de procesos, en la pantalla ni en el historial.
    printf "ALTER ROLE %s WITH LOGIN PASSWORD '%s';\n" "${LECTOR}" \
        "$(podman secret inspect --showsecret --format '{{.SecretData}}' oip_demo_lector_password)" \
        | psql_oip -d "${BASE}"
    paso "Prueba del rol: entra como ${LECTOR}, lee reporting y nada más"
    # Por el socket local del contenedor (como pg_dump en el runbook §1.5): no pide contraseña.
    podman exec oip-db psql -X -At -U "${LECTOR}" -d "${BASE}" \
        -c "SELECT 'filas en reporting.embudo: ' || count(*) FROM reporting.embudo" \
        -c "SELECT 'puede leer evaluation: ' || has_table_privilege('public.evaluation', 'SELECT')" \
        -c "SELECT 'puede crear tablas temporales: ' || has_database_privilege('${BASE}', 'TEMP')" \
        -c "SELECT 'sesión de solo lectura: ' || current_setting('default_transaction_read_only')"
}

metabase() {
    for s in "${SECRETOS[@]}"; do
        existe_secreto "${s}" || { echo "falta el secreto ${s}: demo/inc1.sh lector" >&2; exit 1; }
    done
    if podman container exists "${MB_CONTENEDOR}" \
            && [[ "$(puerto_publicado)" != "127.0.0.1:${MB_PUERTO}" ]]; then
        # Su configuración vive en el volumen ${MB_VOLUMEN}: recrear el contenedor no la toca.
        paso "${MB_CONTENEDOR} estaba en '$(puerto_publicado)': se vuelve a crear en 127.0.0.1:${MB_PUERTO}"
        podman rm -f "${MB_CONTENEDOR}" >/dev/null
    fi
    if podman container exists "${MB_CONTENEDOR}"; then
        paso "Arrancando ${MB_CONTENEDOR} (ya existía)"
        podman start "${MB_CONTENEDOR}" >/dev/null
    else
        if puerto_ocupado; then
            echo "127.0.0.1:${MB_PUERTO} está ocupado por otro servicio. Usa otro puerto, por ejemplo:" >&2
            echo "  MB_PUERTO=3200 demo/inc1.sh metabase" >&2
            exit 1
        fi
        paso "Imagen de Metabase (fijada por digest)"
        podman image exists "${MB_IMAGEN}" || podman pull "${MB_IMAGEN}"
        podman volume exists "${MB_VOLUMEN}" \
            || podman volume create --label "${ETIQUETA}" "${MB_VOLUMEN}" >/dev/null
        paso "Creando ${MB_CONTENEDOR} en 127.0.0.1:${MB_PUERTO}"
        podman run -d --name "${MB_CONTENEDOR}" --label "${ETIQUETA}" \
            --network oip-core \
            --publish "127.0.0.1:${MB_PUERTO}:3000" \
            --volume "${MB_VOLUMEN}:/metabase-data:U,Z" \
            --env MB_DB_TYPE=h2 \
            --env MB_DB_FILE=/metabase-data/metabase.db \
            --env MB_SITE_LOCALE=es \
            --env MB_ENABLE_PUBLIC_SHARING=true \
            --env MB_ANON_TRACKING_ENABLED=false \
            --env MB_CHECK_FOR_UPDATES=false \
            --env JAVA_TIMEZONE=America/Tijuana \
            --secret oip_demo_mb_cifrado,type=env,target=MB_ENCRYPTION_SECRET_KEY \
            --security-opt no-new-privileges \
            "${MB_IMAGEN}" >/dev/null
    fi
    paso "Esperando a Metabase (la primera vez tarda 1 a 3 minutos)"
    for _ in $(seq 1 90); do
        if curl -fsS "http://127.0.0.1:${MB_PUERTO}/api/health" 2>/dev/null | grep -q '"ok"'; then
            echo "Metabase listo en http://127.0.0.1:${MB_PUERTO} (solo en este equipo)"
            return 0
        fi
        sleep 5
    done
    echo "Metabase no respondió; revisa: podman logs --tail 50 ${MB_CONTENEDOR}" >&2
    exit 1
}

tablero() {
    podman container exists "${MB_CONTENEDOR}" || { echo "primero: demo/inc1.sh metabase" >&2; exit 1; }
    local publicado
    publicado="$(puerto_publicado)"
    if [[ "${publicado}" != "127.0.0.1:${MB_PUERTO}" ]]; then
        echo "Metabase está publicado en ${publicado:-ningún puerto}, no en 127.0.0.1:${MB_PUERTO}." >&2
        echo "Usa el mismo puerto que en metabase: MB_PUERTO=${publicado##*:} demo/inc1.sh tablero" >&2
        exit 1
    fi
    # MB_PUERTO solo sirve para que el enlace impreso apunte al puerto correcto.
    podman run --rm --network oip-core --read-only --security-opt no-new-privileges \
        --env "MB_PUERTO=${MB_PUERTO}" \
        --secret oip_demo_lector_password,type=mount,target=/run/secrets/oip_demo_lector_password \
        --secret oip_demo_mb_admin_password,type=mount,target=/run/secrets/oip_demo_mb_admin_password \
        --volume "${raiz}/demo/metabase:/tablero:ro,Z" \
        localhost/oip-core:latest python /tablero/tablero.py
    echo "Túnel desde Windows: ssh -N -L ${MB_PUERTO}:127.0.0.1:${MB_PUERTO} ${USER:-$(id -un)}@<servidor>"
}

apagar() {
    podman container exists "${MB_CONTENEDOR}" && podman stop "${MB_CONTENEDOR}" >/dev/null
    echo "Metabase detenido (sus datos siguen en el volumen ${MB_VOLUMEN})."
}

borrar() {
    paso "Metabase"
    if podman container exists "${MB_CONTENEDOR}"; then
        podman rm -f "${MB_CONTENEDOR}" >/dev/null && echo "contenedor ${MB_CONTENEDOR}: borrado"
    fi
    # Solo este volumen, por su nombre (nunca oip-db-datos ni un prune de volúmenes).
    if podman volume exists "${MB_VOLUMEN}"; then
        podman volume rm "${MB_VOLUMEN}" >/dev/null && echo "volumen ${MB_VOLUMEN}: borrado"
    fi
    paso "Secretos de la demo (oip_db_password no se toca)"
    for s in "${SECRETOS[@]}"; do
        if existe_secreto "${s}"; then podman secret rm "${s}" >/dev/null && echo "${s}: borrado"; fi
    done
    paso "Base ${BASE} y rol ${LECTOR}"
    if existe_base; then
        podman exec oip-db dropdb -U oip "${BASE}" && echo "${BASE}: borrada"
    fi
    psql_oip -d postgres -c "DROP ROLE IF EXISTS ${LECTOR}" && echo "${LECTOR}: borrado"
    paso "Listo. La imagen de Metabase se queda; para quitarla: podman rmi ${MB_IMAGEN%@*}"
}

case "${1:-}" in
    estado|base|cargar|verificar|lector|metabase|tablero|apagar|borrar) "$1" ;;
    *)
        sed -n '2,16p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'
        exit 2
        ;;
esac
