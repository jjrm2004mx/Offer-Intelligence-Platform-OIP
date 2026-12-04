# Runbook de operación de OIP

Runbook de DEC-183 (arquitectura §9.2): tabla maestra de los hosts, secretos, volúmenes que
nunca se borran, despliegue, migraciones y trampas conocidas. Hoy cubre **solo el servidor de
Jesús (Rocky Linux 10.2 + Podman rootless) con la parte B** del REQ-2026-0001 (T23 y T29 de
`req-2026-0001-b-evaluacion`). El VPS (`oip-worker`) tiene su propio runbook en su repo; el
servicio HTTP, Metabase y Telegram llegan con la parte C.

Reglas que valen para todos los comandos de este documento:

- **Ningún comando consulta comercios** (DEC-041, DEC-122, DEC-194). Los archivos de carga son
  sintéticos (`tests/fixtures/`).
- **Todos los puertos en `127.0.0.1`** (DEC-178).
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
| `oip-api`, `oip-dashboard`, `oip-backup` | — | — | — | — | — | **No desplegados** (parte C) |

| Dato | Valor |
|---|---|
| Red Podman | `oip-core` (`deploy/quadlet/oip-core.network`, sin subred fija) |
| Usuario de la base | `oip` (dueño y superusuario del contenedor) |
| Base de producción | `oip` |
| Bases desechables | `oip_poc_migraciones` (PoC de las migraciones, §1.6), `oip_poc` (cargas sintéticas, §1.7), `oip_test` (pruebas de integración, §1.8), `oip_restaurada`, `oip_respaldo` y `oip_config_poc` (pruebas de §1.10) |
| Secreto | `oip_db_password`, montado en `/run/secrets/oip_db_password` en `oip-db`, `oip-migraciones` y los contenedores efímeros |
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
   (debe decir `0005_tab12_por_observacion (head)` con las migraciones de hoy).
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
  $A current                                                      # 0005_tab12_por_observacion (head)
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

Las demás (T-05 a T-09, T-12, T-14, T-15) no aplican a la parte B; se revisan con la parte C y
con el VPS.
