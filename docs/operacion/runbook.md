# Runbook de operación de OIP

Runbook de DEC-183 (arquitectura §9.2): tabla maestra de los hosts, secretos, volúmenes que
nunca se borran, despliegue, migraciones y trampas conocidas. Hoy cubre **solo el servidor de
Jesús (Rocky Linux 10.2 + Podman rootless) con la parte B** del REQ-2026-0001 (T23 y T29 de
`req-2026-0001-b-evaluacion`). El VPS (`oip-worker`) tiene su propio runbook en su repo; el
servicio HTTP de la parte C (`oip-web`) se despliega en §1.12; Metabase y Telegram llegan después.

Reglas que valen para todos los comandos de este documento:

- **Ningún comando consulta comercios** (DEC-041, DEC-122, DEC-194). Los archivos de carga son
  sintéticos (`tests/fixtures/`).
- **Todos los puertos en `127.0.0.1`** (DEC-178). Única excepción: `oip-web` también en la IP de
  la VPN, con su *drop-in* (§1.12, DEC-339); nunca en todas las interfaces.
- **La contraseña de la base nunca se escribe** en un comando, un archivo del repo, un log ni el
  historial del shell: vive solo en el `podman secret` `oip_db_password` (RNF-8).
- Los comandos se corren como el usuario de Jesús (rootless), **desde la raíz del clon** del
  repo del Core. Cada bloque empieza con `cd ~/oip-pruebas` (el clon del servidor); si el clon
  está en otra ruta, se cambia ese `cd`.
- **Un bloque que falla a la mitad no sigue.** Los bloques de varios pasos van dentro de
  `( set -euo pipefail ... )`: el subshell se detiene en el primer comando que falla y la sesión
  queda abierta. §1.8 va en un subshell sin `set -e`, a propósito (ahí se explica por
  qué). El `echo "...: $?"` de después dice cómo terminó (0 = completo). Dentro de esos
  bloques ningún paso va en una lista con `&&` o `||` (con `set -e`, un fallo ahí no detiene
  nada); la función `restaurar` (§1.10) no depende de `set -e`: cada paso lleva su `|| return 1`.

## 1. Parte B en el servidor de Jesús (T23)

### 1.1 Tabla maestra

| Contenedor | Unidad (Quadlet) | Imagen | Puerto | Red | Volumen | Habla con |
|---|---|---|---|---|---|---|
| `oip-db` | `oip-db.service` (`deploy/quadlet/oip-db.container`) | `docker.io/timescale/timescaledb@sha256:2f190aac…e413843` (`latest-pg16`, fijada por digest) | `127.0.0.1:5432` → `5432` | `oip-core` | `oip-db-datos` → `/var/lib/postgresql/data` | Recibe de `oip-migraciones`, de los comandos de `deploy/oip-contenedor.sh` y de `pytest` en el host (por `127.0.0.1`) |
| `oip-migraciones` | `oip-migraciones.service` (`deploy/quadlet/oip-migraciones.container`), una sola ejecución | `localhost/oip-core:latest` | ninguno | `oip-core` | ninguno | `oip-db:5432` |
| efímero (`podman run --rm`) | ninguna: `deploy/oip-contenedor.sh` | `localhost/oip-core:latest` | ninguno | `oip-core` | `config/` del clon → `/app/config` (solo lectura); `OIP_DATOS_DIR` → `/datos` (solo lectura) | `oip-db:5432` |
| `oip-api`, `oip-dashboard`, `oip-backup` | — | — | — | — | — | **No desplegados** (parte C: el tablero y la API son `oip-web`, §1.12) |
| `oip-web` | `oip-web.service` (`deploy/quadlet/oip-web.container`) | `localhost/oip-core:latest` | `127.0.0.1:8480` → `8000` (con la VPN, además la IP de `wg0`, §1.12) | `oip-core` | ninguno; `~/oip/config` → `/app/config` (solo lectura) | `oip-db:5432` como `oip_lector` (§1.12) |

| Dato | Valor |
|---|---|
| Red Podman | `oip-core` (`deploy/quadlet/oip-core.network`, sin subred fija) |
| Usuario de la base | `oip` (dueño y superusuario del contenedor) |
| Base de producción | `oip` |
| Bases desechables | `oip_poc_migraciones` (PoC de las migraciones, §1.6), `oip_poc` (cargas sintéticas, §1.7), `oip_test` (pruebas de integración, §1.8), `oip_restaurada`, `oip_respaldo` y `oip_config_poc` (pruebas de §1.10) |
| Secreto | `oip_db_password`, montado en `/run/secrets/oip_db_password` en `oip-db`, `oip-migraciones` y los contenedores efímeros |
| Secretos de la parte C (§1.12) | `oip_lector_password`, `oip_web_usuarios` y `oip_api_tokens`, montados en `/run/secrets/` en `oip-web` (el primero también en el contenedor efímero que pone la contraseña de `oip_lector`) |
| URL dentro de la red | `postgresql://oip@oip-db:5432/<base>` (sin contraseña: `OIP_DATABASE_URL`) |
| URL desde el host | `postgresql+psycopg://oip@127.0.0.1:5432/<base>` (sin contraseña) |
| Usuario de la imagen del Core | `oip` (uid 10001), sin privilegios |
| Respaldos | `~/oip/respaldos/` (permisos 700) |
| Python del host | `python3` de Rocky 10.2 (3.12.14), solo para las pruebas de §1.8 (RNF-10: 3.12 o más) |

### 1.2 Volúmenes que nunca se borran (DEC-179, DEC-123)

| Volumen o directorio | Por qué |
|---|---|
| `oip-db-datos` | El historial de precios es un activo de OIP |
| `~/oip/respaldos/` | Respaldo previo a cada migración (vuelta atrás) |

Para liberar disco se usa `podman image prune -f` (trampa T-03), **nunca** `podman volume rm`
ni `podman system prune --volumes`. No hay volúmenes regenerables en la parte B.

### 1.3 Secreto de la contraseña (una sola vez)

La contraseña se genera aleatoria y va directo al secreto por una tubería: no aparece en la
pantalla, en un archivo ni en el historial.

```bash
cd ~/oip-pruebas
openssl rand -hex 32 | tr -d '\n' | podman secret create oip_db_password -
podman secret ls --filter name=oip_db_password   # solo muestra nombre y fechas
```

- La imagen de TimescaleDB solo usa `POSTGRES_PASSWORD_FILE` al **inicializar un volumen vacío**.
  Si el volumen `oip-db-datos` ya tiene datos, cambiar el secreto no cambia la contraseña de la
  base: hay que cambiarla también con `ALTER ROLE` dentro de la base.
- Para usarla desde el host (solo en §1.8) se lee con
  `podman secret inspect --showsecret --format '{{.SecretData}}' oip_db_password` dentro de
  `<(...)` y va a un `PGPASSFILE` temporal con permisos 0600 en `$XDG_RUNTIME_DIR`, que se borra
  al terminar (DEC-301). Nunca se escribe a mano ni va en `PGPASSWORD`.

### 1.4 Instalación (primera vez)

1. Linger para que `systemd --user` siga sin sesión abierta:
   `loginctl enable-linger "$USER"`.
2. Comprobar la imagen de TimescaleDB (no se hace pull en Rocky: `Pull=never`):

   ```bash
   cd ~/oip-pruebas
   podman image inspect --format '{{json .RepoDigests}}' timescale/timescaledb:latest-pg16
   ```

   La lista debe traer
   `docker.io/timescale/timescaledb@sha256:2f190aac33a7ee3913e104082e7ec953d3183b3e228331a11de359b00e413843`,
   el mismo de `Image=` en `deploy/quadlet/oip-db.container`. Ojo: `podman images --digests`
   muestra **otro** digest de la misma imagen (el del manifiesto de la plataforma); el que vale
   para `Image=` es el de `RepoDigests`. Si la imagen cambia, se actualiza el digest en el
   Quadlet en un PR, nunca en la copia instalada.
3. Comprobar que el puerto está libre: `ss -ltn 'sport = :5432'` no debe mostrar nada.
4. Construir la imagen del Core (§1.5, paso 2).
5. Crear el secreto (§1.3) y el directorio de respaldos:
   `mkdir -p ~/oip/respaldos && chmod 700 ~/oip/respaldos`.
6. Instalar los Quadlets y arrancar la base. Los Quadlets se copian con LF: `.gitattributes`
   fuerza `eol=lf` en `*.container`, `*.network`, `*.volume`, `*.sh` y `.githooks/*` (DEC-312,
   DEC-315; trampa T-11), y `file` lo confirma:

   ```bash
   cd ~/oip-pruebas
   file deploy/quadlet/* deploy/*.sh .githooks/*   # ninguno dice "with CRLF line terminators"
   mkdir -p ~/.config/containers/systemd
   cp deploy/quadlet/oip-core.network deploy/quadlet/oip-db-datos.volume \
      deploy/quadlet/oip-db.container deploy/quadlet/oip-migraciones.container \
      ~/.config/containers/systemd/
   systemctl --user daemon-reload
   systemctl --user start oip-db
   ```

7. Esperar a la base **por TCP en `127.0.0.1`** (no por el socket, §1.9):

   ```bash
   cd ~/oip-pruebas
   until podman exec oip-db pg_isready -h 127.0.0.1 -U oip -d oip; do sleep 2; done
   ```

8. PoC de las migraciones en una base vacía (§1.6), **antes** de la primera migración de `oip`.
9. Migrar `oip` (§1.5, pasos 3 a 5).

### 1.5 Despliegue y migración (cada vez)

1. Etiqueta de vuelta atrás de la imagen vigente (DEC-179), si ya existe una. Lleva fecha y
   hora, y nunca sobrescribe una etiqueta que ya existe (dos despliegues el mismo día no pierden
   la imagen anterior):

   ```bash
   cd ~/oip-pruebas
   t="localhost/oip-core:rollback-$(date +%Y%m%d-%H%M)"
   if podman image exists "$t"; then
     echo "ya existe $t: no se sobrescribe; repetir en un minuto" >&2
   elif podman image exists localhost/oip-core:latest; then
     podman tag localhost/oip-core:latest "$t"
   fi
   podman images localhost/oip-core   # la etiqueta rollback-<fecha>-<hora> nueva, si había imagen
   ```

2. Construir:

   ```bash
   cd ~/oip-pruebas
   podman build -f deploy/Containerfile -t localhost/oip-core:latest .
   ```

3. **Respaldo antes de migrar** (I-06), con la fecha y la revisión actual en el nombre. Va por el
   socket local dentro del contenedor, así que no pide contraseña. Si `pg_dump` falla o el
   archivo queda vacío, se borra y **no se migra**:

   ```bash
   cd ~/oip-pruebas
   rev="$(deploy/oip-contenedor.sh alembic -c /app/alembic.ini current 2>/dev/null | awk 'NR==1{print $1}')"
   f=~/oip/respaldos/"oip-$(date +%Y%m%d-%H%M)-antes-${rev:-vacia}.dump"
   if podman exec oip-db pg_dump -Fc -U oip -d oip > "$f" && test -s "$f"; then
     ls -l "$f"
   else
     echo "el respaldo falló: no migrar" >&2
     rm -f "$f"
   fi
   ```

   Antes de migrar, el respaldo se prueba restaurándolo en una base desechable (§1.10, "Prueba
   del respaldo de §1.5").

4. Migrar con el contenedor de una sola ejecución (espera solo a `oip-db` con
   `pg_isready -h 127.0.0.1`). Como queda activo después de terminar (`RemainAfterExit`), para
   volver a correrlo se usa `restart`:

   ```bash
   cd ~/oip-pruebas
   systemctl --user restart oip-migraciones
   systemctl --user status oip-migraciones --no-pager
   journalctl --user -u oip-migraciones --no-pager -n 50
   ```

   `oip-migraciones` depende de `oip-db` con `Wants=` + `After=`, no con `Requires=` (T23-1,
   #34). Por eso:

   - Reiniciar `oip-db` (`systemctl --user restart oip-db`) **ya no vuelve a migrar**.
   - El `status` de `oip-migraciones` puede seguir en `active (exited)` aunque `oip-db` se haya
     reiniciado o caído después; solo dice que la última migración terminó bien.
   - Tras reiniciar el host, `oip-migraciones` no corre sola (no tiene `[Install]`): las
     migraciones se lanzan a mano, **después del respaldo** del paso 3.

5. Comprobar la revisión: `deploy/oip-contenedor.sh alembic -c /app/alembic.ini current`
   (debe decir `0007_avisos_y_viajes (head)` con las migraciones de hoy).
6. `podman image prune -f` (trampa T-03).

Ninguna migración se edita ni se reemplaza por un `ALTER` manual (DEC-179). Desde el primer
despliegue en `oip`, `0003` queda congelada (DEC-272).

### 1.6 PoC de las migraciones (DEC-179; T23, casilla 23.2)

En una base **vacía** creada para la PoC (`oip_poc_migraciones`), antes de la primera migración
de `oip` (DEC-301). Así la subida `0001` → `0002` se ve paso por paso: en una base que ya está en
`head`, `upgrade 0001_esquema` y `upgrade 0002_hypertables` no hacen nada. `createdb` falla si
la base ya existe, y entonces la PoC no corre:

```bash
cd ~/oip-pruebas
( set -euo pipefail
  export OIP_BASE=oip_poc_migraciones
  A="deploy/oip-contenedor.sh alembic -c /app/alembic.ini"
  Q() { podman exec oip-db psql -U oip -d oip_poc_migraciones -v ON_ERROR_STOP=1 -At -c "$1"; }

  podman exec oip-db createdb -U oip oip_poc_migraciones
  $A current                                                      # vacía: sin revisión
  $A upgrade 0001_esquema
  $A current                                                      # 0001_esquema
  $A upgrade 0002_hypertables
  $A current                                                      # 0002_hypertables
  Q "SELECT hypertable_name FROM timescaledb_information.hypertables ORDER BY 1"
  #   amazon_listing_observation, availability_observation, price_observation
  Q "SELECT hypertable_name, column_name, time_interval FROM timescaledb_information.dimensions ORDER BY 1"
  #   las tres en observed_at, 7 days
  $A downgrade 0001_esquema
  $A current                                                      # 0001_esquema
  Q "SELECT count(*) FROM timescaledb_information.hypertables"     # 0
  $A upgrade head
  $A current                                                      # 0007_avisos_y_viajes (head)
  Q "SELECT count(*) FROM timescaledb_information.hypertables"     # 3
  podman exec oip-db dropdb -U oip oip_poc_migraciones
)
echo "PoC: $?"   # 0; si no, se detuvo en el paso que falló y la base queda para revisarla
```

Toda la corrida de `alembic` va en una sola transacción: si una reversión se niega, no queda
nada a medias. `0002` se niega a bajar si TAB-05 a TAB-07 tienen datos y `0003` se niega con
rechazos guardados (§1.9); en ese caso la vuelta atrás es restaurar el respaldo (§1.10).

### 1.7 Carga sintética en el contenedor (`oip config cargar` y `oip cargar`)

Se hace en la base desechable `oip_poc`, para no dejar datos sintéticos en el historial de
`oip` (con datos, `0002` ya no se puede bajar). Va dentro de `( set -euo pipefail ... )`
(DEC-316): si `oip_poc` ya existe (por ejemplo, de una prueba que falló), `createdb` falla y no
se repiten las cargas en esa base:

```bash
cd ~/oip-pruebas
( set -euo pipefail
  podman exec oip-db createdb -U oip oip_poc
  OIP_BASE=oip_poc deploy/oip-contenedor.sh alembic -c /app/alembic.ini upgrade head
  OIP_BASE=oip_poc deploy/oip-contenedor.sh oip config cargar /app/config/oip-config.yaml
  OIP_BASE=oip_poc OIP_DATOS_DIR="$PWD/tests/fixtures/archivos" \
    deploy/oip-contenedor.sh oip cargar /datos/b34a.jsonl
  OIP_BASE=oip_poc OIP_DATOS_DIR="$PWD/tests/fixtures/archivos" \
    deploy/oip-contenedor.sh oip cargar /datos/local_comparable__b34b.csv
)
echo "carga sintética: $?"   # 0; si no, se detuvo en el paso que falló y oip_poc queda para revisarla
```

Esperado (lo mismo que da `RepositorioMemoria`): `config cargar` imprime `"created": true` la
primera vez (y `false` si se repite, mismo `sha256`); `b34a.jsonl` da `loaded: 2`, `rejected: 2`
(`CAMPO OBLIGATORIO FALTANTE (exchangeRate)` en el renglón 2 y `TIPO DE REGISTRO DESCONOCIDO`
en el 4); `local_comparable__b34b.csv` da `loaded: 3`, `rejected: 1`
(`CAMPO OBLIGATORIO FALTANTE (condition)` en el renglón 5). `oip_poc` se conserva para la
prueba de restauración de §1.10 y se borra al final de esa prueba.

### 1.8 Pruebas de integración contra la base de Rocky

Las pruebas **borran las tablas de OIP** de la base a la que apuntan: solo contra `oip_test`,
nunca contra `oip`.

Python: el `python3` de Rocky 10.2 ya es 3.12 (3.12.14), así que no se instala otro (DEC-301);
el proyecto pide 3.12 o más (RNF-10). El entorno se crea una vez por clon:

```bash
cd ~/oip-pruebas
python3 --version   # Python 3.12.14 (3.12 o más)
python3 -c 'import sys; sys.exit(sys.version_info < (3, 12))' \
  && python3 -m venv .venv \
  && .venv/bin/pip install -e ".[dev]"
```

La contraseña va en un `PGPASSFILE` temporal (lo lee libpq), no en `PGPASSWORD` (DEC-301):
`mktemp` lo crea con permisos 0600 en `$XDG_RUNTIME_DIR` (tmpfs del usuario), el secreto llega
por `<(...)` sin pasar por la pantalla ni por el entorno de los procesos, y el archivo se borra
al terminar. La URL va sin contraseña. Con linger (§1.4 paso 1), `$XDG_RUNTIME_DIR` **no se
vacía al cerrar la sesión**: sigue mientras siga el `systemd --user` del usuario y solo se
vacía al reiniciar. Por eso el borrado no depende de la sesión (DEC-316): el bloque va en un
subshell y el `trap 'rm -f "$pgpass"' EXIT` borra el archivo al salir de él, también si
`pytest` falla o se interrumpe con Ctrl-C.

```bash
cd ~/oip-pruebas
( pgpass="$(mktemp -p "${XDG_RUNTIME_DIR:?}" oip-pgpass.XXXXXX)"
  trap 'rm -f "$pgpass"' EXIT
  sed 's/^/127.0.0.1:5432:oip_test:oip:/' \
    <(podman secret inspect --showsecret --format '{{.SecretData}}' oip_db_password) > "$pgpass"
  stat -c '%a' "$pgpass"   # 600
  podman exec oip-db createdb -U oip oip_test
  OIP_TEST_DATABASE_URL='postgresql+psycopg://oip@127.0.0.1:5432/oip_test' \
  PGPASSFILE="$pgpass" \
    .venv/bin/pytest -m integracion -rxX
  estado=$?
  podman exec oip-db dropdb -U oip oip_test
  exit "$estado"
)
echo "pruebas de integración: $?"   # el código de pytest: 0
```

Este subshell va sin `set -e` a propósito: `oip_test` se tira aunque `pytest` falle, y el
código que se imprime es el de `pytest`. El `trap` se pone antes de escribir el secreto, así
que el archivo no queda en disco aunque el bloque se corte después. Si `mktemp` falla,
`pgpass` queda vacío y el `sed` no escribe nada.

Se espera `0 failed` y ningún `XPASS`. Con TimescaleDB se salta, por diseño,
`test_sin_timescaledb_la_0002_falla_y_no_deja_nada_a_medias` (es para PostgreSQL sin la
extensión); cualquier otra saltada se anota en la evidencia con su motivo. Incluye `test_0003_no_baja_con_un_rechazo_guardado_y_no_deja_nada_a_medias` y
`test_0003_se_niega_a_bajar_con_un_rechazo_guardado` (DEC-272).

### 1.9 Notas de operación (decisión 32 del issue #34)

1. **No subir `psycopg` a DEBUG en producción.** En DEBUG su logger registra el host de cada
   intento de conexión. `oip` y las migraciones lo fijan en WARNING al arrancar; no se cambia.
2. **No bajar `0003` con rechazos guardados.** Bajar borraría el `line_number` de los
   rechazos y la subida siguiente fallaría; desde T23 `0003` se niega (como `0002` con datos).
   Para volver atrás con datos, se restaura el respaldo (§1.10).
3. **Esperar a la base con `pg_isready -h 127.0.0.1`**, no por el socket: el servidor temporal
   de inicialización de la imagen responde por socket antes de estar listo. Así lo hacen
   `oip-db` (`HealthCmd`) y `oip-migraciones` (`ExecStartPre`).

### 1.10 Vuelta atrás

- **Imagen:** `podman images localhost/oip-core` lista las etiquetas `rollback-<fecha>-<hora>`;
  se vuelve con `podman tag localhost/oip-core:rollback-<fecha>-<hora> localhost/oip-core:latest`.
- **Esquema sin datos:** `deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade <revisión>`.
- **Con datos:** restaurar el respaldo en una base limpia con el procedimiento de TimescaleDB
  para respaldos lógicos (`pg_dump -Fc`). La base destino tiene que tener la extensión
  `timescaledb` creada **antes** de restaurar y en la **misma versión** que la base de origen
  (con la misma imagen de `oip-db`, lo es). Después se llama `timescaledb_pre_restore()`, se
  restaura y se llama `timescaledb_post_restore()`. Sin esos dos pasos la restauración puede
  fallar o dejar las hypertables (TAB-05 a TAB-07) incompletas.

  `restaurar` se detiene al primer fallo (DEC-300): si el archivo no existe o está vacío, si
  `createdb` falla (por ejemplo, porque la base destino ya existe) o si falla el `psql` previo,
  sale con 1 **sin tocar nada más**. El código de `pg_restore` se imprime siempre
  (`pg_restore: N`, DEC-301); `timescaledb_post_restore()` se llama aunque `pg_restore` dé un
  código distinto de 0, para no dejar la base en modo de restauración, y `restaurar` devuelve
  ese código. `V` es la comparación de las pruebas de abajo: la revisión, las hypertables con
  sus chunks y **un conteo por cada tabla** de `oip.persistencia.tablas.metadata` (DEC-301),
  un renglón `nombre|valor` por dato. Se definen una vez por sesión:

  ```bash
  cd ~/oip-pruebas
  restaurar() {  # restaurar <base destino> <archivo .dump>
    local estado=0
    test -s "$2" || { echo "restaurar: no existe o está vacío: $2" >&2; return 1; }
    podman exec oip-db createdb -U oip "$1" || return 1
    podman exec oip-db psql -U oip -d "$1" -v ON_ERROR_STOP=1 \
      -c "CREATE EXTENSION IF NOT EXISTS timescaledb" \
      -c "SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'" \
      -c "SELECT timescaledb_pre_restore()" || return 1
    podman exec -i oip-db pg_restore -U oip -d "$1" < "$2" || estado=$?
    echo "pg_restore: $estado"
    podman exec oip-db psql -U oip -d "$1" -v ON_ERROR_STOP=1 \
      -c "SELECT timescaledb_post_restore()" || return 1
    return "$estado"
  }

  V="SELECT (SELECT version_num FROM alembic_version) AS alembic_version,
            (SELECT string_agg(hypertable_name || ':' || num_chunks, ',' ORDER BY hypertable_name)
               FROM timescaledb_information.hypertables) AS hypertables,
            (SELECT count(*) FROM amazon_listing_observation) AS amazon_listing_observation,
            (SELECT count(*) FROM availability_observation) AS availability_observation,
            (SELECT count(*) FROM client_request) AS client_request,
            (SELECT count(*) FROM config_version) AS config_version,
            (SELECT count(*) FROM evaluation) AS evaluation,
            (SELECT count(*) FROM evaluation_channel) AS evaluation_channel,
            (SELECT count(*) FROM ingest_receipt) AS ingest_receipt,
            (SELECT count(*) FROM listing) AS listing,
            (SELECT count(*) FROM load_rejection) AS load_rejection,
            (SELECT count(*) FROM load_run) AS load_run,
            (SELECT count(*) FROM local_comparable) AS local_comparable,
            (SELECT count(*) FROM local_demand) AS local_demand,
            (SELECT count(*) FROM local_estimate) AS local_estimate,
            (SELECT count(*) FROM msrp_capture) AS msrp_capture,
            (SELECT count(*) FROM opportunity_outcome) AS opportunity_outcome,
            (SELECT count(*) FROM price_observation) AS price_observation,
            (SELECT count(*) FROM product) AS product,
            (SELECT count(*) FROM product_identifier) AS product_identifier,
            (SELECT count(*) FROM store_visit) AS store_visit"
  ```

  Vuelta atrás real, solo si se decidió volver atrás. Antes de borrar `oip` se comprueba que el
  respaldo se puede leer y que `dropdb` terminó bien; si `dropdb` falla (por ejemplo, por una
  conexión abierta), `oip` queda como estaba y **no se llama a `restaurar`** (DEC-300).
  `ARCHIVO` se cambia por el nombre del respaldo antes de correr el bloque (un marcador entre
  `<` y `>` sería una redirección de bash, DEC-316); si se queda sin cambiar, el archivo no
  existe, `pg_restore --list` falla y `oip` no se toca:

  ```bash
  cd ~/oip-pruebas
  f=~/oip/respaldos/ARCHIVO.dump   # ARCHIVO: el nombre del respaldo que se restaura
  # Versión de la extensión en el origen: debe ser la misma que imprime restaurar.
  podman exec oip-db psql -U oip -d oip -At \
    -c "SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'"
  if ! podman exec -i oip-db pg_restore --list < "$f" > /dev/null; then
    echo "el respaldo no se puede leer: oip no se toca" >&2
  elif ! podman exec oip-db dropdb -U oip oip; then
    echo "dropdb falló: oip queda como estaba y no se restaura" >&2
  else
    restaurar oip "$f"
    echo "restaurar: $?"   # 0; si no, ver abajo
  fi
  ```

  Si `pg_restore:` no es 0 o se lee `errors ignored on restore: N`, la salida completa va a la
  evidencia y se revisa cada error antes de dar la base por buena; la comparación de abajo
  decide. Si `restaurar` ya imprimió `pg_restore:`, la base destino la creó ella: una
  restauración a medias se borra con `dropdb` de **esa** base y se repite. Si `restaurar` se
  detuvo antes (archivo, `createdb` o `psql` previo), no creó ni tocó nada y no se borra nada.

- **Prueba de la restauración (23.2, DEC-179).** Un respaldo que nunca se restauró no está
  probado. En la PoC se restaura el respaldo de `oip_poc` (que ya tiene las cargas de §1.7) en
  la base desechable `oip_restaurada` y se compara con el origen, tabla por tabla. El volcado
  de prueba va al directorio temporal `c`, no a `~/oip/respaldos/`, y se borra con él al final
  (DEC-316):

  ```bash
  cd ~/oip-pruebas
  ( set -euo pipefail
    c="$(mktemp -d -p "${XDG_RUNTIME_DIR:?}" oip-comparar.XXXXXX)"
    d="$c/oip_poc-prueba.dump"
    podman exec oip-db pg_dump -Fc -U oip -d oip_poc > "$d"
    restaurar oip_restaurada "$d"
    for b in oip_poc oip_restaurada; do
      podman exec oip-db psql -U oip -d "$b" -v ON_ERROR_STOP=1 -Atx -c "$V" > "$c/$b.txt"
    done
    wc -l "$c/oip_poc.txt" "$c/oip_restaurada.txt"   # 21 renglones cada uno (no 0)
    cat "$c/oip_poc.txt"
    diff "$c/oip_poc.txt" "$c/oip_restaurada.txt"     # sin salida: idénticas
    rm -r "$c"
    podman exec oip-db dropdb -U oip oip_restaurada
    podman exec oip-db dropdb -U oip oip_poc
  )
  echo "prueba de restauración: $?"   # 0; si no, se detuvo y las bases quedan para revisarlas
  ```

  Las dos salidas deben ser idénticas: misma revisión, las tres hypertables con los mismos
  chunks y los mismos conteos en las 19 tablas.

- **Prueba del respaldo de §1.5 (DEC-301).** El respaldo real de `oip` también se restaura en
  una base desechable (`oip_respaldo`). Hecho justo después del paso 3 de §1.5 y **antes de
  migrar**, nadie escribió en `oip` entre el respaldo y la prueba, así que las dos deben ser
  idénticas:

  ```bash
  cd ~/oip-pruebas
  ( set -euo pipefail
    f=~/oip/respaldos/ARCHIVO.dump   # ARCHIVO: el respaldo del paso 3 de §1.5 (su "$f")
    c="$(mktemp -d -p "${XDG_RUNTIME_DIR:?}" oip-comparar.XXXXXX)"
    restaurar oip_respaldo "$f"
    for b in oip oip_respaldo; do
      podman exec oip-db psql -U oip -d "$b" -v ON_ERROR_STOP=1 -Atx -c "$V" > "$c/$b.txt"
    done
    wc -l "$c/oip.txt" "$c/oip_respaldo.txt"   # 21 renglones cada uno (no 0)
    cat "$c/oip_respaldo.txt"                  # alembic_version|<la revisión del nombre del archivo>
    diff "$c/oip.txt" "$c/oip_respaldo.txt"    # sin salida: idénticas
    rm -r "$c"
    podman exec oip-db dropdb -U oip oip_respaldo
  )
  echo "prueba del respaldo: $?"   # 0
  ```

- **Configuración (DEC-299).** `oip config cargar` es idempotente por `sha256` (DEC-288,
  CTR-07): volver a cargar el YAML de una versión anterior devuelve la versión que ya estaba
  (`"created": false`, con su `loadedAt` de entonces) y **no la reactiva**, porque la activa es
  la de `loaded_at` más reciente (TAB-01) y `loaded_at` nunca se mueve. Para volver a una
  configuración anterior se carga **su contenido con un `version` nuevo**: en un PR, como
  cualquier cambio de configuración, `config/oip-config.yaml` vuelve al contenido de la versión
  anterior (`git show <commit>:config/oip-config.yaml`) con un `version` que no se haya usado
  nunca (formato `AAAA-MM-DD.n`; `version` es único en TAB-01). Con el PR fusionado:

  ```bash
  cd ~/oip-pruebas
  git pull --ff-only
  deploy/oip-contenedor.sh oip config cargar /app/config/oip-config.yaml   # "created": true y el version nuevo
  podman exec oip-db psql -U oip -d oip -At \
    -c "SELECT version, loaded_at FROM config_version ORDER BY loaded_at DESC, id DESC LIMIT 1"
  ```

  Prueba en una base desechable (`oip_config_poc`): la configuración del repo (`v1`), una
  versión nueva (`2000-01-01.2`), el YAML de `v1` otra vez (no la reactiva) y el contenido de
  `v1` con un `version` nuevo (`2000-01-01.3`, que sí queda activa). Las tres copias van a un
  directorio temporal que se monta en `/app/config` (`OIP_CONFIG_DIR`), legible por el usuario
  de la imagen:

  ```bash
  cd ~/oip-pruebas
  ( set -euo pipefail
    export OIP_BASE=oip_config_poc
    c="$(mktemp -d ~/oip/config-prueba.XXXXXX)"
    trap 'rm -rf "$c"' EXIT
    cp config/oip-config.yaml "$c/v1.yaml"
    sed 's/^version: "[^"]*"/version: "2000-01-01.2"/' config/oip-config.yaml > "$c/v2.yaml"
    sed 's/^version: "[^"]*"/version: "2000-01-01.3"/' config/oip-config.yaml > "$c/v1-de-nuevo.yaml"
    chmod 755 "$c"
    chmod 644 "$c"/*.yaml
    activa="SELECT version FROM config_version ORDER BY loaded_at DESC, id DESC LIMIT 1"
    C() { OIP_CONFIG_DIR="$c" deploy/oip-contenedor.sh oip config cargar "/app/config/$1"; }
    Q() { podman exec oip-db psql -U oip -d oip_config_poc -v ON_ERROR_STOP=1 -At -c "$1"; }

    podman exec oip-db createdb -U oip oip_config_poc
    deploy/oip-contenedor.sh alembic -c /app/alembic.ini upgrade head
    C v1.yaml            # "created": true, el version del repo
    C v2.yaml            # "created": true, "version": "2000-01-01.2"
    C v1.yaml            # "created": false, el loadedAt de la primera carga
    Q "$activa"          # 2000-01-01.2: recargar v1 no la reactivó
    C v1-de-nuevo.yaml   # "created": true, "version": "2000-01-01.3"
    Q "$activa"          # 2000-01-01.3: el contenido de v1, activo
    Q "SELECT count(DISTINCT content - 'version') FROM config_version
         WHERE version IN ('2000-01-01.3', (SELECT version FROM config_version ORDER BY id LIMIT 1))"
    #   1: la activa tiene el mismo contenido que v1, salvo el version
    podman exec oip-db dropdb -U oip oip_config_poc
  )
  echo "prueba de la configuración: $?"   # 0
  ```

### 1.11 Evidencia de que no hay secretos en la imagen ni en los logs

Cada `0` va con el número de líneas que se revisaron, que tiene que ser mayor que 0: un `0`
sobre una salida vacía (por ejemplo, un journal de usuario sin entradas) no prueba nada
(DEC-301). `journalctl -q` no imprime `-- No entries --`, así que un journal vacío da 0 líneas.

```bash
cd ~/oip-pruebas
podman image inspect --format '{{json .Config.Env}}' localhost/oip-core:latest
podman history --no-trunc --format '{{.CreatedBy}}' localhost/oip-core:latest | wc -l   # > 0
podman history --no-trunc --format '{{.CreatedBy}}' localhost/oip-core:latest \
  | grep -icE 'pass|secret|token'                                       # 0
podman run --rm localhost/oip-core:latest sh -c 'ls /app; ls /run/secrets 2>&1'  # sin config/ ni secretos
journalctl --user -q -u oip-db -u oip-migraciones --no-pager | wc -l     # > 0
grep -cF -f <(podman secret inspect --showsecret --format '{{.SecretData}}' oip_db_password) \
  <(journalctl --user -q -u oip-db -u oip-migraciones --no-pager)       # 0
```

Si el conteo de `journalctl` da 0, el journal del usuario no guarda nada (rootless sin journal
persistente) y la evidencia de los logs queda pendiente: se anota así, no como `0`.

### 1.12 Tablero y API (parte C; T45)

`oip-web` sirve el tablero y la API de solo lectura (`oip web`, CMP-34). Se conecta a la base
como `oip_lector` (MIG-0006, `0006_rol_lector`), un rol que solo lee las 16 tablas de CTR-15 y
no puede escribir, crear tablas temporales ni leer `client_request`, `store_visit`,
`opportunity_outcome` ni `ingest_receipt`. `0006` también quita `CONNECT` y `TEMPORARY` de la
base a `PUBLIC` (cierra el pendiente de seguridad del Inc. 1). Reglas de esta sección:

- **Ningún comando consulta comercios** (DEC-041, DEC-122, DEC-194).
- **Nunca en todas las interfaces del host.** El Quadlet publica en `127.0.0.1:8480` (puerto del host; dentro del contenedor es el 8000); la VPN
  agrega solo la IP de `wg0` con un *drop-in* (DEC-339). `OIP_WEB_HOST` vale "todas las
  interfaces" solo **dentro del contenedor** (es su propia interfaz): lo que sale al host lo
  decide `PublishPort`.
- **Los secretos nunca pasan por la línea de comandos, el historial ni un archivo del repo**
  (RNF-8). Los hashes de usuarios y tokens se generan **dentro del contenedor** (paso 3).
- WireGuard lo instala Jesús con su guía, fuera de este runbook (DEC-339).

**1. Migrar a `0006` y copiar `config/`.** Se sigue §1.5 tal cual (etiqueta de vuelta atrás,
construir, respaldo y su prueba, `systemctl --user restart oip-migraciones`). Después:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0007_avisos_y_viajes (head)
mkdir -p ~/oip/config
cp config/*.yaml ~/oip/config/
ls -l ~/oip/config
```

`~/oip/config` lo monta `oip-web` en solo lectura: el Quadlet no depende de dónde esté el clon.
Es un directorio junto a `~/oip/respaldos/`; cada despliegue que cambie `config/` lo vuelve a
copiar.

**2. `LOGIN` y contraseña de `oip_lector`**, sin que la contraseña pase por la línea de
comandos ni por el historial. Primero el secreto, aleatorio y por una tubería:

```bash
cd ~/oip-pruebas
openssl rand -base64 32 | tr -d '\n' | podman secret create oip_lector_password -
podman secret ls --filter name=oip_lector_password   # solo nombre y fechas
```

Si `podman secret create` no acepta `-`, se usa un archivo temporal 0600 en
`$XDG_RUNTIME_DIR` que se borra al final, como en §1.8 (`mktemp`, `trap 'rm -f ...' EXIT` y
`podman secret create oip_lector_password "$archivo"`).

Para ponerla **sin reiniciar `oip-db`**, un contenedor de una sola ejecución con la imagen del
Core, en la red `oip-core` y con los dos secretos montados, lee los archivos y ejecuta
`ALTER ROLE` con la contraseña como **parámetro** (`ClientCursor` la escapa; nunca se interpola
a mano). No imprime nada salvo `listo` o el tipo de error:

```bash
cd ~/oip-pruebas
podman run --rm --network oip-core \
  --secret oip_db_password,type=mount,target=/run/secrets/oip_db_password \
  --secret oip_lector_password,type=mount,target=/run/secrets/oip_lector_password \
  localhost/oip-core:latest python -c '
import psycopg
def leer(n):
    with open("/run/secrets/" + n) as f:
        return f.read().strip()
try:
    with psycopg.connect(host="oip-db", dbname="oip", user="oip", connect_timeout=10,
                         password=leer("oip_db_password")) as c:
        psycopg.ClientCursor(c).execute(
            "ALTER ROLE oip_lector LOGIN PASSWORD %s", (leer("oip_lector_password"),))
    print("listo")
except Exception as e:
    print(type(e).__name__)
'
```

Verificación con el mismo método: conectarse como `oip_lector`, contar `evaluation` e intentar
un `INSERT`, que tiene que fallar:

```bash
cd ~/oip-pruebas
podman run --rm --network oip-core \
  --secret oip_lector_password,type=mount,target=/run/secrets/oip_lector_password \
  localhost/oip-core:latest python -c '
import psycopg
with open("/run/secrets/oip_lector_password") as f:
    p = f.read().strip()
try:
    with psycopg.connect(host="oip-db", dbname="oip", user="oip_lector", password=p,
                         connect_timeout=10) as c:
        print("evaluation:", c.execute("SELECT count(*) FROM evaluation").fetchone()[0])
        try:
            c.execute("INSERT INTO evaluation DEFAULT VALUES")
            print("ERROR: pudo escribir")
        except psycopg.Error as e:
            print("INSERT negado:", type(e).__name__)
except Exception as e:
    print(type(e).__name__)
'
```

Se espera `evaluation: <número>` e `INSERT negado: ...`. Cualquier otra salida detiene el
despliegue.

**3. Usuarios y tokens de la API**, generados **dentro del contenedor**. Con el Python del host
(FIPS) `hashlib.scrypt` falla; por eso los hashes se generan en la imagen del Core:

> **Aviso:** no se generan con el Python del host. Rocky corre en modo FIPS y ahí scrypt no
> funciona; la línea saldría mal o no saldría.

```bash
cd ~/oip-pruebas
podman run --rm -it localhost/oip-core:latest oip acceso contrasena jesus
```

Pide la contraseña dos veces (sin eco) y muestra la línea `jesus:scrypt$...`. Se copia esa
línea y se crea el secreto leyendo de la entrada estándar: se pega la línea, Enter y Ctrl+D (no
queda en el historial ni en un archivo):

```bash
cd ~/oip-pruebas
podman secret create oip_web_usuarios -
```

Igual para la API (el nombre es el del token):

```bash
cd ~/oip-pruebas
podman run --rm -it localhost/oip-core:latest oip acceso token jesus-api
podman secret create oip_api_tokens -
```

El primer renglón es el token en claro y se muestra **una sola vez**: va al gestor de
contraseñas de Jesús y no se escribe en ningún archivo del servidor. Se pega solo la línea
`jesus-api:sha256$...` en el secreto.

**4. Instalar y arrancar `oip-web`:**

```bash
cd ~/oip-pruebas
file deploy/quadlet/oip-web.container   # sin "with CRLF line terminators"
cp deploy/quadlet/oip-web.container ~/.config/containers/systemd/
systemctl --user daemon-reload
systemctl --user start oip-web
systemctl --user is-active oip-web                # active
podman healthcheck run oip-web && echo sano       # sano
ss -ltnp | grep 8480                              # solo 127.0.0.1:8480
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8480/api/v1/resumen   # 401
```

Si `ss` muestra el puerto en todas las interfaces (`*:8480`), se detiene el servicio y no se sigue. Si el servicio
no arranca, `journalctl --user -u oip-web --no-pager -n 50` dice qué variable o archivo falta
(solo nombres, nunca valores).

**Mientras no hay VPN: túnel SSH (DEC-346).** Sin WireGuard, los pasos 5 y 6 se cambian por el
túnel desde la PC de Jesús y `oip-web` se queda solo en `127.0.0.1:8480`. En la PC (PowerShell),
con el mismo usuario y servidor con los que entra por SSH a Rocky, se deja abierta esta ventana:
`ssh -N -L 8480:127.0.0.1:8480 USUARIO@SERVIDOR`, y el tablero se abre en
`http://127.0.0.1:8480` del navegador de la PC. C13 con el túnel: (a) desde el teléfono con
datos móviles y desde otro equipo de la casa, `http://IP_PUBLICA:8480/` y
`http://IP_LAN_DEL_SERVIDOR:8480/` no responden; (b) por el túnel, sin credenciales,
`curl.exe -si http://127.0.0.1:8480/api/v1/resumen` da `401` con `WWW-Authenticate: Bearer` y
`curl.exe -s -o NUL -w "%{http_code} %{redirect_url}" http://127.0.0.1:8480/` da `303` hacia
`/entrar`, y en el servidor sale `acceso_negado` en `journalctl`; (c) por el túnel, el navegador
entra con usuario y contraseña, y la API con el token (el bloque del token de abajo, en el
servidor, con `http://127.0.0.1:8480`) da `200`.

**5. VPN (DEC-339).** WireGuard lo instala Jesús con su guía. Para este runbook tiene que
existir: la interfaz `wg0` con **dirección fija**, el puerto UDP de WireGuard abierto en
firewalld y la interfaz `wg0` en su zona de firewalld. Después se publica además en la IP de
`wg0` con un *drop-in* (se **suma** al `127.0.0.1` del Quadlet):

```bash
cd ~/oip-pruebas
ip -4 -br addr show wg0                    # la IP fija de la VPN
mkdir -p ~/.config/containers/systemd/oip-web.container.d
cat > ~/.config/containers/systemd/oip-web.container.d/vpn.conf <<'EOF'
[Container]
PublishPort=IP_DE_WG0:8480:8000
EOF
```

`IP_DE_WG0` se cambia por la dirección que mostró `ip` (en el archivo, antes de seguir). Después:

```bash
cd ~/oip-pruebas
systemctl --user daemon-reload
systemctl --user restart oip-web
ss -ltnp | grep 8480        # 127.0.0.1:8480 y la IP de wg0:8480, nada más
```

La regla de firewalld permite `8480/tcp` **solo en la zona de `wg0`**, nunca en `public`:

```bash
cd ~/oip-pruebas
z="$(sudo firewall-cmd --get-zone-of-interface=wg0)"; echo "zona de wg0: $z"
test -n "$z" && test "$z" != public \
  || echo "wg0 no tiene zona propia (o es public): crear una zona para la VPN antes de seguir" >&2
sudo firewall-cmd --permanent --zone="$z" --add-port=8480/tcp
sudo firewall-cmd --reload
sudo firewall-cmd --zone=public --query-port=8480/tcp   # no
```

Si `wg0` no estaba arriba cuando arrancó `oip-web`, la publicación falla: se levanta la VPN y
se corre `systemctl --user restart oip-web`.

**6. C13 con evidencia.** Cada prueba deja su salida en el PR de T45, sin tokens ni
contraseñas (`IP_DE_WG0` e `IP_PUBLICA` se cambian por las direcciones reales):

| Escenario | Dónde | Comando | Resultado esperado |
|---|---|---|---|
| C13 (a) | Desde internet, fuera de la VPN (datos del teléfono, sin VPN) | `curl -m 10 http://IP_PUBLICA:8480/` | No responde: tiempo agotado o conexión rechazada |
| C13 (b) | Desde la VPN, sin credenciales | `curl -si http://IP_DE_WG0:8480/api/v1/resumen` | `401` con `WWW-Authenticate: Bearer` |
| C13 (b) | Desde la VPN, sin credenciales | `curl -s -o /dev/null -w '%{http_code} %{redirect_url}\n' http://IP_DE_WG0:8480/` | `303` hacia `/entrar` |
| C13 (b) | En el servidor | `journalctl --user -u oip-web --since "-5 min" \| grep acceso_negado` | La línea `acceso_negado` (sin token ni contraseña) |
| C13 (c) | Desde la VPN, con credenciales | `/api/v1/resumen` con el token (abajo) | `200` |
| C13 (c) | Desde la VPN, con credenciales | La pantalla en el navegador: `http://IP_DE_WG0:8480/` | Entra con usuario y contraseña |

El token se lee sin eco y viaja en un archivo de cabeceras que no pasa por la línea de
comandos (`printf` es interno del shell):

```bash
cd ~/oip-pruebas
read -rsp 'Token: ' T; echo
curl -s -o /dev/null -w '%{http_code}\n' \
  -H @<(printf 'Authorization: Bearer %s' "$T") http://IP_DE_WG0:8480/api/v1/resumen   # 200
unset T
```

**7. Apagar el puente de Metabase (DEC-336)**, después de C13: `demo/inc1.sh apagar` detiene
Metabase y conserva todo; `demo/inc1.sh borrar` solo si Jesús lo decide. La nota del Inc. 1
(`docs/incrementos/inc1-ver-el-motor.md`) ya dice que el puente se apaga tras C13.

```bash
cd ~/oip-pruebas
demo/inc1.sh apagar
```

**8. Vuelta atrás:**

```bash
cd ~/oip-pruebas
systemctl --user stop oip-web
rm -f ~/.config/containers/systemd/oip-web.container.d/vpn.conf
systemctl --user daemon-reload
```

Solo si hace falta bajar el esquema (con respaldo probado, §1.10): como el contenedor de
migraciones corre `upgrade head`, se baja con el contenedor efímero:
`deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade 0005_tab12_por_observacion`
(quita lo de `oip_lector` y devuelve `CONNECT, TEMPORARY` a `PUBLIC`; el rol **no** se borra).
Después se restaura la imagen: `podman tag localhost/oip-core:rollback-<fecha>-<hora>
localhost/oip-core:latest` (§1.10). La evidencia de que no hay secretos en `oip-web` está en
el paso 9.

**9. Evidencia de que no hay secretos de `oip-web` en la imagen ni en los logs** (como §1.11, para sus tres secretos): `podman inspect` solo muestra
sus nombres y el journal no trae contraseñas ni tokens. Cada `grep` usa como patrones las
líneas de los secretos (sin mostrarlas) y tiene que dar `0` sobre un conteo mayor que 0:

```bash
cd ~/oip-pruebas
podman inspect --format '{{json .Config.Env}} {{json .Mounts}}' oip-web | wc -c   # > 0
journalctl --user -q -u oip-web --no-pager | wc -l                                # > 0
for s in oip_lector_password oip_web_usuarios oip_api_tokens; do
  grep -cF -f <(podman secret inspect --showsecret --format '{{.SecretData}}' "$s") \
    <(podman inspect oip-web)                                           # 0 (tres veces)
  grep -cF -f <(podman secret inspect --showsecret --format '{{.SecretData}}' "$s") \
    <(journalctl --user -q -u oip-web --no-pager)                       # 0 (tres veces)
done
```

## 2. Trampas conocidas

Tomadas del insumo `docs/arquitectura/insumos/referencia-stack-tickets.md` (T-01 a T-15). Las
que tocan la parte B:

| ID | Trampa | En OIP |
|---|---|---|
| T-01 | Bind mount sin `:Z` bajo SELinux | `deploy/oip-contenedor.sh` monta `config/` y `/datos` con `:ro,Z` |
| T-02 | `podman-compose up -d` no recrea | En Rocky se usan Quadlets; `systemctl --user restart` |
| T-03 | Imágenes colgadas llenan `/home` | `podman image prune -f` en cada despliegue; nunca borrar volúmenes |
| T-04 | Subred fija en una red | `oip-core.network` sin subred |
| T-10 | Healthcheck con `curl` en imágenes sin él | `pg_isready` en `oip-db` |
| T-11 | Scripts con CRLF | `.gitattributes` fuerza LF en `*.sh`, `*.container`, `*.network`, `*.volume` y `.githooks/*` (DEC-312, DEC-315), aunque el clon sea de Windows con `autocrlf` |
| T-13 | Reiniciar en vez de migrar | Solo en `oip_poc` y `oip_test`; `oip` se migra con respaldo |
| T-16 | Puerto del host ya ocupado por otro servicio (no de OIP) | `oip-web` publica en `8480` del host porque el `8000` lo usa otro servicio del servidor (T45); antes de cambiar un `PublishPort`, `ss -ltnp` y `podman ps --format '{{.Names}} {{.Ports}}'`; nunca se detiene ni se cambia un servicio que no es de OIP |

Las demás (T-05 a T-09, T-12, T-14, T-15) no aplican a la parte B; se revisan con la parte C y
con el VPS.
