# Runbook de operación de OIP

Runbook de DEC-183 (arquitectura §9.2): tabla maestra de los hosts, secretos, volúmenes que
nunca se borran, despliegue, migraciones y trampas conocidas. Hoy cubre **solo el servidor de
Jesús (Rocky Linux 10.2 + Podman rootless) con la parte B** del REQ-2026-0001 (T23 y T29 de
`req-2026-0001-b-evaluacion`). El VPS (`oip-worker`) tiene su propio runbook en su repo; el
servicio HTTP de la parte C (`oip-web`) se despliega en §1.12, el servicio de avisos por Telegram
(`oip-avisos`) en §1.13, el bot (`oip-bot`) en §1.14 y la ingesta del Worker de la parte A
(`oip-ingesta`) en §1.16. La búsqueda por artículo de la parte D (T76) no agrega servicios: §1.17. La ficha de Amazon por
Keepa (T70), tampoco: §1.18. Los valores que se cambian en el tablero (T79) están en §1.19 y
las búsquedas de clientes que se piden ahí (T80), en §1.20.

Reglas que valen para todos los comandos de este documento:

- **Ningún comando consulta comercios** (DEC-041, DEC-122, DEC-194). Los archivos de carga son
  sintéticos (`tests/fixtures/`).
- **Todos los puertos en `127.0.0.1`** (DEC-178). Única excepción: `oip-web` también en la IP de
  la VPN, con su *drop-in* (§1.12, DEC-339); nunca en todas las interfaces. `oip-avisos` y
  `oip-bot` no publican ninguno (§1.13 y §1.14); `oip-ingesta` publica solo `127.0.0.1:8481`
  (§1.16).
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
| `oip-web` | `oip-web.service` (`deploy/quadlet/oip-web.container`) | `localhost/oip-core:latest` | `127.0.0.1:8480` → `8000` (con la VPN, además la IP de `wg0`, §1.12) | `oip-core` | ninguno; `~/oip/config` → `/app/config` (solo lectura) | `oip-db:5432` como `oip_lector` (§1.12) y, solo para guardar la configuración, como `oip_config` (§1.19) |
| `oip-avisos` | `oip-avisos.service` (`deploy/quadlet/oip-avisos.container`) | `localhost/oip-core:latest` | ninguno | `oip-core` | ninguno; `~/oip/config` → `/app/config` (solo lectura, `:z`) | `oip-db:5432` como `oip_avisos`; fuera de la red, solo Telegram por TCP 443 (`deploy/oip-salida.sh`, §1.13) |
| `oip-bot` | `oip-bot.service` (`deploy/quadlet/oip-bot.container`) | `localhost/oip-core:latest` | ninguno (sondeo largo, sin webhook) | `oip-core` | ninguno; `~/oip/config` → `/app/config` (solo lectura, `:z`) | `oip-db:5432` como `oip_avisos`; fuera de la red, solo Telegram por TCP 443 (`deploy/oip-salida.sh`, §1.14) |

| Dato | Valor |
|---|---|
| Red Podman | `oip-core` (`deploy/quadlet/oip-core.network`, sin subred fija) |
| Usuario de la base | `oip` (dueño y superusuario del contenedor) |
| Base de producción | `oip` |
| Bases desechables | `oip_poc_migraciones` (PoC de las migraciones, §1.6), `oip_poc` (cargas sintéticas, §1.7), `oip_test` (pruebas de integración, §1.8), `oip_restaurada`, `oip_respaldo` y `oip_config_poc` (pruebas de §1.10) |
| Secreto | `oip_db_password`, montado en `/run/secrets/oip_db_password` en `oip-db`, `oip-migraciones` y los contenedores efímeros |
| Secretos de la parte C (§1.12) | `oip_lector_password`, `oip_web_usuarios` y `oip_api_tokens`, montados en `/run/secrets/` en `oip-web` (el primero también en el contenedor efímero que pone la contraseña de `oip_lector`) |
| Secreto de Configuración (§1.19) | `oip_config_password`, montado en `/run/secrets/` en `oip-web` y en los contenedores efímeros de §1.19 |
| Secretos de los avisos (§1.13) | `oip_avisos_password` y `oip_telegram_token`, montados en `/run/secrets/` en `oip-avisos`, en `oip-bot` (§1.14) y en los contenedores efímeros de §1.13 |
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
   (debe decir `0021_consultas_extra (head)` con las migraciones de hoy).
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
  $A current                                                      # 0021_consultas_extra (head)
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
  sus chunks y **un conteo por cada tabla** de `oip.persistencia.tablas.metadata` (DEC-301) y de
  `oip.persistencia.avisos.tablas.metadata` (TAB-13 a TAB-19, MIG-0007; T61; y TAB-20,
  MIG-0008; T62; en una base que todavía no llega a `0007` o a `0008` esas valen `-1` en vez
  de fallar),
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
            (SELECT count(*) FROM store_visit) AS store_visit,
            (SELECT CASE WHEN to_regclass('alert') IS NULL THEN -1 ELSE (xpath('/row/n/text()', query_to_xml('SELECT count(*) AS n FROM alert', false, true, '')))[1]::text::bigint END) AS alert,
            (SELECT CASE WHEN to_regclass('alert_attempt') IS NULL THEN -1 ELSE (xpath('/row/n/text()', query_to_xml('SELECT count(*) AS n FROM alert_attempt', false, true, '')))[1]::text::bigint END) AS alert_attempt,
            (SELECT CASE WHEN to_regclass('alert_decision') IS NULL THEN -1 ELSE (xpath('/row/n/text()', query_to_xml('SELECT count(*) AS n FROM alert_decision', false, true, '')))[1]::text::bigint END) AS alert_decision,
            (SELECT CASE WHEN to_regclass('availability_check') IS NULL THEN -1 ELSE (xpath('/row/n/text()', query_to_xml('SELECT count(*) AS n FROM availability_check', false, true, '')))[1]::text::bigint END) AS availability_check,
            (SELECT CASE WHEN to_regclass('bot_event') IS NULL THEN -1 ELSE (xpath('/row/n/text()', query_to_xml('SELECT count(*) AS n FROM bot_event', false, true, '')))[1]::text::bigint END) AS bot_event,
            (SELECT CASE WHEN to_regclass('store_notice') IS NULL THEN -1 ELSE (xpath('/row/n/text()', query_to_xml('SELECT count(*) AS n FROM store_notice', false, true, '')))[1]::text::bigint END) AS store_notice,
            (SELECT CASE WHEN to_regclass('trip') IS NULL THEN -1 ELSE (xpath('/row/n/text()', query_to_xml('SELECT count(*) AS n FROM trip', false, true, '')))[1]::text::bigint END) AS trip,
            (SELECT CASE WHEN to_regclass('trip_state') IS NULL THEN -1 ELSE (xpath('/row/n/text()', query_to_xml('SELECT count(*) AS n FROM trip_state', false, true, '')))[1]::text::bigint END) AS trip_state"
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
    wc -l "$c/oip_poc.txt" "$c/oip_restaurada.txt"   # 28 renglones cada uno (no 0)
    cat "$c/oip_poc.txt"
    diff "$c/oip_poc.txt" "$c/oip_restaurada.txt"     # sin salida: idénticas
    rm -r "$c"
    podman exec oip-db dropdb -U oip oip_restaurada
    podman exec oip-db dropdb -U oip oip_poc
  )
  echo "prueba de restauración: $?"   # 0; si no, se detuvo y las bases quedan para revisarlas
  ```

  Las dos salidas deben ser idénticas: misma revisión, las tres hypertables con los mismos
  chunks y los mismos conteos en las 26 tablas (19 de la parte B y 7 de los avisos).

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
    wc -l "$c/oip.txt" "$c/oip_respaldo.txt"   # 28 renglones cada uno (no 0)
    cat "$c/oip_respaldo.txt"                  # alembic_version|<la revisión del nombre del archivo>
    diff "$c/oip.txt" "$c/oip_respaldo.txt"    # sin salida: idénticas
    rm -r "$c"
    podman exec oip-db dropdb -U oip oip_respaldo
  )
  echo "prueba del respaldo: $?"   # 0
  ```

- **Configuración (DEC-299).** Lo normal es volver desde el tablero: Configuración › Historial ›
  "Volver a estos valores" (§1.19). Con un archivo: `oip config cargar` es idempotente por `sha256` (DEC-288,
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
- Desde T79, `oip-web` abre otra conexión, como `oip_config`, solo para guardar lo que se
  escribe en el tablero: la configuración y, desde T80, las búsquedas de clientes. Su secreto se crea **antes** del paso 4 (§1.19, paso 2).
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
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0021_consultas_extra (head)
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

### 1.13 Avisos por Telegram (parte C; T61)

`oip-avisos` corre `oip avisos correr` (CMP-54): una vuelta cada 30 s que decide, manda y
reintenta los avisos (CTR-20). Se conecta a la base como `oip_avisos` (MIG-0007,
`0007_avisos_y_viajes`), que lee lo que lee el tablero más `store_visit` y
`opportunity_outcome` y solo escribe en TAB-13 a TAB-19, con `CONNECTION LIMIT 3` (MIG-0008,
`0008_bitacora_bot`, lo sube a 5 y le da la bitácora del bot, §1.14). Reglas de esta sección:

- **Ningún comando consulta comercios** (DEC-041, DEC-122, DEC-194). Los únicos destinos de
  fuera son `api.telegram.org` y, para probar que la regla de salida rechaza, `1.1.1.1` (un
  resolvedor de DNS público, no un comercio).
- **Sin puertos publicados.** `oip-avisos` solo sale, y solo a Telegram por TCP 443.
- **Los secretos nunca pasan por la línea de comandos, el historial ni un archivo del repo**
  (RNF-8): la contraseña de `oip_avisos` es aleatoria y va por tubería; el token se lee sin eco.
- **Una sola vuelta a la vez.** El servicio toma un candado de la base (`pg_try_advisory_lock`)
  antes de su primera vuelta. Con el servicio activo, `oip avisos tick` a mano sale con 1 sin
  tocar nada; para correrlo, primero `systemctl --user stop oip-avisos`. `oip viaje
  reconsultar` no lo toma (solo agrega una re-consulta que la siguiente vuelta lee).
  El candado ocupa una de las conexiones de `oip_avisos` y la vuelta otra; un `podman exec
  oip-avisos oip avisos tick` es la tercera y `oip-bot` (§1.14) la cuarta (límite 5 desde
  MIG-0008). Se comprueba antes de cada vuelta, no durante: si
  se perdiera a mitad de una (la conexión se corta), el servicio sale al terminarla y systemd lo
  reinicia.
- **Regla de salida (ADR-024).** Con Podman rootless, lo que sale de un contenedor llega al
  host como conexiones del propio usuario: firewalld no distingue `oip-avisos` de otro
  contenedor ni de las demás aplicaciones del servidor. Por eso la regla va en el espacio de red
  **del propio contenedor** (cadena `output`): deja salir solo a `oip-db` (TCP 5432), al DNS de
  la red (puerto 53 de la puerta de enlace) y a TCP 443 hacia los rangos que publica Telegram;
  todo lo demás se rechaza y se cuenta. La pone `deploy/oip-salida.sh` (copiado a `~/oip/bin/`),
  que `oip-avisos` corre en cada arranque (`ExecStartPost`): si no la puede poner, systemd lo
  detiene. Dura lo mismo que el contenedor, el contenedor no la puede quitar (corre sin
  capacidades) y no toca las redes de las otras aplicaciones. Entre que el contenedor arranca y
  la regla queda puesta (menos de un segundo) el proceso solo abre la base y Telegram: el gate de
  egress no deja otro cliente de red en el Core. El DNS de la red resuelve cualquier nombre (no
  conecta a nada; se acepta así).

**1. Imagen y esquema.** La imagen tiene que traer T61 (el candado) y la base `oip` estar en
`0007_avisos_y_viajes` o después (`0008_bitacora_bot` con T62). Se sigue §1.5 tal cual (etiqueta de vuelta atrás, construir, respaldo y
su prueba, migración si hace falta) y se copia `config/` como en §1.12, paso 1:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0021_consultas_extra (head)
cp config/*.yaml ~/oip/config/
```

**2. `LOGIN` y contraseña de `oip_avisos`**, como `oip_lector` en §1.12, paso 2. El secreto,
aleatorio y por una tubería:

```bash
cd ~/oip-pruebas
openssl rand -base64 32 | tr -d '\n' | podman secret create oip_avisos_password -
podman secret ls --filter name=oip_avisos_password   # solo nombre y fechas
```

Un contenedor de una sola ejecución calcula en el cliente el verificador SCRAM de la contraseña
(`encrypt_password`) y lo pone con `ALTER ROLE`: a la base, y por lo tanto a su log si la
sentencia fallara, solo llega el verificador, nunca la contraseña. La sesión además apaga el
registro de sentencias. No imprime nada salvo `listo` o el tipo de error:

```bash
cd ~/oip-pruebas
podman run --rm --network oip-core \
  --secret oip_db_password,type=mount,target=/run/secrets/oip_db_password \
  --secret oip_avisos_password,type=mount,target=/run/secrets/oip_avisos_password \
  localhost/oip-core:latest python -c '
import psycopg
def leer(n):
    with open("/run/secrets/" + n) as f:
        return f.read().strip()
try:
    with psycopg.connect(host="oip-db", dbname="oip", user="oip", connect_timeout=10,
                         password=leer("oip_db_password")) as c:
        c.execute("SET log_statement = 'none'")
        c.execute("SET log_min_error_statement = 'panic'")
        v = c.pgconn.encrypt_password(leer("oip_avisos_password").encode(), b"oip_avisos",
                                      b"scram-sha-256").decode()
        psycopg.ClientCursor(c).execute("ALTER ROLE oip_avisos LOGIN PASSWORD %s", (v,))
    print("listo")
except Exception as e:
    print(type(e).__name__)
'
```

Verificación: conectarse como `oip_avisos`, ver su límite de conexiones, contar `alert` e
intentar escribir en `evaluation`, que tiene que fallar:

```bash
cd ~/oip-pruebas
podman run --rm --network oip-core \
  --secret oip_avisos_password,type=mount,target=/run/secrets/oip_avisos_password \
  localhost/oip-core:latest python -c '
import psycopg
with open("/run/secrets/oip_avisos_password") as f:
    p = f.read().strip()
try:
    with psycopg.connect(host="oip-db", dbname="oip", user="oip_avisos", password=p,
                         connect_timeout=10) as c:
        print("limite:", c.execute("SELECT rolconnlimit FROM pg_roles"
                                   " WHERE rolname = current_user").fetchone()[0])
        print("alert:", c.execute("SELECT count(*) FROM alert").fetchone()[0])
        try:
            c.execute("INSERT INTO evaluation DEFAULT VALUES")
            print("ERROR: pudo escribir")
        except psycopg.Error as e:
            print("INSERT negado:", type(e).__name__)
except Exception as e:
    print(type(e).__name__)
'
```

Se espera `limite: 5` (`3` si la base sigue en `0007_avisos_y_viajes`), `alert: <número>` e
`INSERT negado: ...`. Cualquier otra salida detiene
la instalación.

**3. Token del bot.** El bot lo crea Jesús con BotFather (fuera de este runbook). El token se
pega sin eco y va al secreto por una tubería (`printf` es interno del shell: no aparece en la
lista de procesos ni en el historial):

```bash
cd ~/oip-pruebas
read -rsp 'Token de Telegram: ' T; echo
printf '%s' "$T" | podman secret create oip_telegram_token -
unset T
podman secret ls --filter name=oip_telegram_token   # solo nombre y fechas
```

**4. Script de la regla de salida.** Se copia a `~/oip/bin/` (el Quadlet no depende de dónde
está el clon); `oip-avisos` lo corre al arrancar (paso 7), y ahí se prueba:

```bash
cd ~/oip-pruebas
file deploy/oip-salida.sh deploy/quadlet/oip-avisos.container   # sin "with CRLF line terminators"
command -v nsenter nft                                          # /usr/bin/nsenter y /usr/sbin/nft
mkdir -p ~/oip/bin
install -m 755 deploy/oip-salida.sh ~/oip/bin/oip-salida.sh
```

**5. `chat_id` y sucursales.** Si Jesús no conoce su `chat_id`, le escribe cualquier mensaje al
bot desde su Telegram y lo lee así (imprime solo el número y el tipo de cada chat; nunca el
token). Con `oip-bot` activo (§1.14) Telegram responde 409: primero `systemctl --user stop
oip-bot`.

```bash
cd ~/oip-pruebas
podman run --rm --network oip-core \
  --secret oip_telegram_token,type=mount,target=/run/secrets/oip_telegram_token \
  localhost/oip-core:latest python -c '
import json, urllib.request
with open("/run/secrets/oip_telegram_token") as f:
    t = f.read().strip()
try:
    with urllib.request.urlopen("https://api.telegram.org/bot" + t + "/getUpdates",
                                timeout=20) as r:
        datos = json.load(r)
    for u in datos.get("result", []):
        chat = (u.get("message") or {}).get("chat") or {}
        print(chat.get("id"), chat.get("type"))
except Exception as e:
    print(type(e).__name__)
'
```

El `chat_id` (`alerts.telegram.chat_id`) y las sucursales (`stores`, PAR-03, con `garita_km`,
`trip_km` y `trip_drive_hours`) van en `config/oip-config.yaml` **en un PR**, con un `version`
nuevo, como cualquier cambio de configuración. Las sucursales también se agregan en el tablero, en
Configuración › Tiendas (§1.19). Con `chat_id: 0`, `oip-avisos` no arranca
(sale con 2 y lo dice en el journal). Con el PR fusionado se copia y se registra la versión (si se
niega porque el tablero tiene otros valores, §1.19, paso 6):

```bash
cd ~/oip-pruebas
git pull --ff-only
cp config/*.yaml ~/oip/config/
deploy/oip-contenedor.sh oip config cargar /app/config/oip-config.yaml   # "created": true y el version nuevo
```

**6. Mensaje de prueba.** `oip avisos prueba` manda un mensaje con 🧪 (no usa la base) desde un
contenedor efímero:

```bash
cd ~/oip-pruebas
podman run --rm --network oip-core \
  --secret oip_telegram_token,type=mount,target=/run/secrets/oip_telegram_token \
  --volume ~/oip/config:/app/config:ro,z \
  --env OIP_CONFIG=/app/config/oip-config.yaml \
  localhost/oip-core:latest oip avisos prueba
```

Se espera `{"delivered": true, "errorCode": null}` y Jesús recibe en Telegram "🧪 MODO
DESARROLLO … Mensaje de prueba de OIP". La salida y una captura del mensaje van al PR de T61
(sin el token ni el `chat_id`).

**7. Instalar y arrancar.** `OIP_AVISOS_DESDE` es el momento de la instalación: las
evaluaciones anteriores no se avisan (si no, el primer arranque mandaría todo el historial de la
parte B). Se escribe **una sola vez**, en un *drop-in*; si ya existe, no se toca:

```bash
cd ~/oip-pruebas
d=~/.config/containers/systemd/oip-avisos.container.d
mkdir -p "$d"
if [ ! -e "$d/desde.conf" ]; then
  printf '[Container]\nEnvironment=OIP_AVISOS_DESDE=%s\n' \
    "$(date -u +%Y-%m-%dT%H:%M:%S+00:00)" > "$d/desde.conf"
fi
cat "$d/desde.conf"
cp deploy/quadlet/oip-avisos.container ~/.config/containers/systemd/
systemctl --user daemon-reload
systemctl --user start oip-avisos
systemctl --user is-active oip-avisos                         # active
journalctl --user -u oip-avisos --no-pager -n 20              # regla puesta y sin errores
podman port oip-avisos                                        # sin salida: ningún puerto
podman exec oip-avisos oip avisos tick; echo "tick: $?"       # "ya está corriendo" y tick: 1
~/oip/bin/oip-salida.sh mostrar oip-avisos                    # la tabla inet oip_salida
```

Prueba de la regla desde **dentro** de `oip-avisos`: Telegram conecta y cualquier otro destino
se rechaza:

```bash
cd ~/oip-pruebas
podman exec oip-avisos python -c '
import socket
for destino in (("api.telegram.org", 443), ("1.1.1.1", 443), ("api.telegram.org", 80)):
    try:
        socket.create_connection(destino, 5).close()
        print(destino, "conecta")
    except OSError as e:
        print(destino, "negada:", type(e).__name__)
'
~/oip/bin/oip-salida.sh mostrar oip-avisos | grep -E 'accept|reject'   # los contadores subieron
```

Se espera `('api.telegram.org', 443) conecta` y las otras dos `negada`. Si `1.1.1.1` conecta,
la regla no está puesta: `systemctl --user stop oip-avisos` y no se sigue. Si el servicio no
arranca porque falló `oip-salida.sh` (por ejemplo, `nsenter` o `nft` no existen), el journal
lo dice; se anota el error y no se sigue.

Si el servicio no arranca, `journalctl --user -u oip-avisos --no-pager -n 50` dice qué
variable, secreto o regla falta (solo nombres, nunca valores). Con un error de configuración
(código 2) systemd no lo reintenta: se corrige y `systemctl --user restart oip-avisos`.

**8. Primer aviso real.** Llega cuando una evaluación posterior a `OIP_AVISOS_DESDE` alcanza un
nivel que se avisa (o en el resumen de las horas de `alerts.digest_times`). Jesús deja en el PR
de T61 una captura del aviso (sin datos de terceros) y la línea de `journalctl` de su entrega.
Lo que no se pudo entregar sale en el tablero como "Aviso no entregado".

**9. Con la VPN.** Para que "Abrir en OIP" funcione desde el teléfono, la URL del tablero se
cambia por la de `wg0` con otro *drop-in*. La dirección se escribe a mano y se valida antes de
tocar nada:

```bash
cd ~/oip-pruebas
ip -4 -br addr show wg0                   # la IP fija de la VPN
read -rp 'IP de wg0: ' W
if [[ "$W" =~ ^[0-9]{1,3}(\.[0-9]{1,3}){3}$ ]]; then
  printf '[Container]\nEnvironment=OIP_AVISOS_URL_TABLERO=http://%s:8480\n' "$W" \
    > ~/.config/containers/systemd/oip-avisos.container.d/tablero.conf
  systemctl --user daemon-reload
  systemctl --user restart oip-avisos
else
  echo "no es una IPv4: no se cambió nada" >&2
fi
```

**10. Apagar.** `systemctl --user stop oip-avisos` lo detiene hasta el siguiente arranque del
servidor; los avisos pendientes siguen en la base y se reintentan al volver a arrancar. Para
que no vuelva a arrancar, se quita su Quadlet (los *drop-in*, con `desde.conf`, se conservan):

```bash
cd ~/oip-pruebas
systemctl --user stop oip-avisos
rm -f ~/.config/containers/systemd/oip-avisos.container
systemctl --user daemon-reload
systemctl --user is-active oip-avisos   # inactive
```

**11. Vuelta atrás.** Después de apagarlo (paso 10), `oip_avisos` vuelve a `NOLOGIN` con el
mismo método del paso 2 (la regla de salida se fue con el contenedor):

```bash
cd ~/oip-pruebas
podman run --rm --network oip-core \
  --secret oip_db_password,type=mount,target=/run/secrets/oip_db_password \
  localhost/oip-core:latest python -c '
import psycopg
with open("/run/secrets/oip_db_password") as f:
    p = f.read().strip()
try:
    with psycopg.connect(host="oip-db", dbname="oip", user="oip", password=p,
                         connect_timeout=10) as c:
        c.execute("ALTER ROLE oip_avisos NOLOGIN")
    print("listo")
except Exception as e:
    print(type(e).__name__)
'
```

Los secretos se pueden borrar con `podman secret rm oip_avisos_password oip_telegram_token`
(y el token se revoca en BotFather). Bajar el esquema (`downgrade 0006_rol_lector`, que borra
TAB-13 a TAB-19 y sus datos) solo con respaldo probado (§1.10); la parte B y el tablero no
dependen de esas tablas.

**12. Evidencia de que no hay secretos de `oip-avisos` en la imagen ni en los logs** (como §1.12,
paso 9): cada `grep` usa como patrón el secreto (sin mostrarlo) y tiene que dar `0` sobre un
conteo mayor que 0:

```bash
cd ~/oip-pruebas
podman inspect --format '{{json .Config.Env}} {{json .Mounts}}' oip-avisos | wc -c   # > 0
journalctl --user -q -u oip-avisos --no-pager | wc -l                                # > 0
for s in oip_avisos_password oip_telegram_token; do
  grep -cF -f <(podman secret inspect --showsecret --format '{{.SecretData}}' "$s") \
    <(podman inspect oip-avisos)                                        # 0 (dos veces)
  grep -cF -f <(podman secret inspect --showsecret --format '{{.SecretData}}' "$s") \
    <(journalctl --user -q -u oip-avisos --no-pager)                    # 0 (dos veces)
done
```

### 1.14 Bot de Telegram (parte C; T62)

`oip-bot` corre `oip bot correr` (CMP-57, DEC-343): le pide a Telegram los mensajes y los
botones con **sondeo largo** (`getUpdates`, 50 s) y registra cada uno en TAB-20 (`bot_event`,
MIG-0008, `0008_bitacora_bot`). Solo atiende `alerts.telegram.chat_id`; lo de cualquier otro
chat se ignora y queda en la bitácora con `allowed` falso, sin texto ni `chat_id`. Las acciones
de los botones (visitas y re-consulta) son de T63. Reglas de esta sección:

- **Ningún comando consulta comercios** (DEC-041, DEC-122, DEC-194). El único destino de fuera
  es `api.telegram.org`.
- **Sin webhook ni puertos publicados** (DEC-178): el bot solo sale, y solo a `oip-db`, al DNS
  de la red y a Telegram por TCP 443, con la misma regla de salida que `oip-avisos`
  (`deploy/oip-salida.sh aplicar oip-bot`, en su `ExecStartPost`).
- **Los secretos son los de §1.13** (`oip_avisos_password` y `oip_telegram_token`): no hay
  secretos nuevos. Se conecta como `oip_avisos`, que desde MIG-0008 inserta en `bot_event`,
  `store_visit` y `load_run` (sin `UPDATE` ni `DELETE` en la bitácora) y tiene `CONNECTION
  LIMIT 5`.
- **Un solo lector de `getUpdates`.** Telegram responde 409 si dos procesos piden
  `getUpdates` con el mismo token: con `oip-bot` activo no se corre el paso 5 de §1.13 (para
  leer el `chat_id`, primero `systemctl --user stop oip-bot`). Un 409 o una falla de red no
  pierden nada: el bot espera (5 s, el doble cada vez, hasta 60 s) y vuelve a pedir lo mismo;
  Telegram guarda lo no confirmado hasta 24 h. Al arrancar pide lo no confirmado; lo que ya
  estaba en `bot_event` no se registra dos veces.
- **Lo de otros chats** ocupa una fila de `bot_event` cada uno (sin texto) y una sola línea de
  resumen por vuelta en el journal. `oip_avisos` no puede borrar la bitácora; si una ráfaga la
  llenara, el dueño (`oip`) borra las filas viejas con `allowed` falso tras un respaldo (§1.10).

**1. Esquema e imagen.** Con §1.13 instalado, la imagen tiene que traer T62 y la base `oip`
estar en `0008_bitacora_bot`. Se sigue §1.5 tal cual (etiqueta de vuelta atrás, construir,
respaldo y su prueba, migración):

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0021_consultas_extra (head)
file deploy/quadlet/oip-bot.container deploy/oip-salida.sh      # sin "with CRLF line terminators"
install -m 755 deploy/oip-salida.sh ~/oip/bin/oip-salida.sh
```

**2. Instalar y arrancar.**

```bash
cd ~/oip-pruebas
cp deploy/quadlet/oip-bot.container ~/.config/containers/systemd/
systemctl --user daemon-reload
systemctl --user start oip-bot
systemctl --user is-active oip-bot                        # active
journalctl --user -u oip-bot --no-pager -n 20             # regla puesta y sin errores
podman port oip-bot                                       # sin salida: ningún puerto
~/oip/bin/oip-salida.sh mostrar oip-bot                   # la tabla inet oip_salida
```

**3. Prueba.** Jesús le escribe cualquier mensaje al bot desde su Telegram; si alguien más
puede, le escribe desde otra cuenta. La bitácora tiene que mostrar el suyo con `allowed` = `t`
y el otro con `f` (sin texto ni `chat_id`: la tabla no tiene esas columnas). Se lee con el
dueño desde `oip-db`:

```bash
cd ~/oip-pruebas
podman exec oip-db psql -U oip -d oip -Atc \
  "SELECT update_id, received_at, allowed, kind, action FROM bot_event ORDER BY update_id DESC LIMIT 5"
```

La salida (sin datos de terceros) va al PR de T62.

**4. Apagar.** `systemctl --user stop oip-bot` lo detiene hasta el siguiente arranque; lo que
llegue mientras tanto se recibe al volver (hasta 24 h). Para que no vuelva a arrancar:

```bash
cd ~/oip-pruebas
systemctl --user stop oip-bot
rm -f ~/.config/containers/systemd/oip-bot.container
systemctl --user daemon-reload
systemctl --user is-active oip-bot   # inactive
```

**5. Vuelta atrás.** Después de apagarlo, bajar a `0007_avisos_y_viajes` borra `bot_event` y
quita los permisos del bot (y regresa el límite a 3); solo con respaldo probado (§1.10):

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade 0007_avisos_y_viajes
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0007_avisos_y_viajes
```

**6. Evidencia de que no hay secretos de `oip-bot` en la imagen ni en los logs** (como §1.13,
paso 12): cada `grep` tiene que dar `0` sobre un conteo mayor que 0:

```bash
cd ~/oip-pruebas
podman inspect --format '{{json .Config.Env}} {{json .Mounts}}' oip-bot | wc -c   # > 0
journalctl --user -q -u oip-bot --no-pager | wc -l                                # > 0
for s in oip_avisos_password oip_telegram_token; do
  grep -cF -f <(podman secret inspect --showsecret --format '{{.SecretData}}' "$s") \
    <(podman inspect oip-bot)                                           # 0 (dos veces)
  grep -cF -f <(podman secret inspect --showsecret --format '{{.SecretData}}' "$s") \
    <(journalctl --user -q -u oip-bot --no-pager)                       # 0 (dos veces)
done
```

### 1.15 Esquema de la parte A (T65)

T65 trae MIG-0009 (`0009_adquisicion`): la cola de trabajos, la bitácora de consultas, las
pausas, los avisos 🛑, los recibos y el latido del Worker (TAB-21 a TAB-26), el rol
`oip_ingesta` (`NOLOGIN`, `CONNECTION LIMIT 3`; su `LOGIN` y su contraseña los pone T66 con el
secreto `oip_ingesta_password`) y la clase `OPERATIVO` de `alert.kind` (el mensaje 🛑 que manda
`oip-avisos`). **No instala ningún servicio, contenedor ni puerto** y no consulta comercios: la
cola queda vacía mientras los comercios sigan con `active: false`.

**Migrar.** Se sigue §1.5 tal cual (etiqueta de vuelta atrás, construir, respaldo y su prueba,
`systemctl --user restart oip-migraciones`) y se copia `config/` como en §1.12, paso 1:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0021_consultas_extra (head)
podman exec oip-db psql -U oip -d oip -tAc \
  "SELECT rolcanlogin, rolconnlimit FROM pg_roles WHERE rolname = 'oip_ingesta'"   # f|3
```

Con `oip-avisos` activo (§1.13) y la imagen nueva, cada aviso pendiente de TAB-24 sale por
Telegram con 🛑 en el siguiente `tick`. `oip adquisicion estado` (con `OIP_CONFIG` y, desde
T66, como `oip_ingesta`) dice la fase, los comercios y el último latido. El servicio que recibe al
Worker es `oip-ingesta` (§1.16).

**Vuelta atrás.** `deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade
0008_bitacora_bot` borra TAB-21 a TAB-26 y los mensajes `OPERATIVO` de TAB-13 (con sus
intentos) para regresar el catálogo de `alert.kind`; no borra el rol `oip_ingesta`.

### 1.16 Ingesta del Worker (parte A; T66)

`oip-ingesta` corre `oip ingesta servir` (CMP-65, CTR-24): recibe al Worker de la PC de Jesús
por el túnel SSH (fase 1, DEC-349 4) en `127.0.0.1:8481`, le entrega trabajos de la cola,
carga sus observaciones con el cargador de la parte B y da una vuelta del planificador cada
60 s (`oip adquisicion tick`). Reglas de esta sección:

- **Ningún comando consulta comercios** (DEC-041, DEC-122, DEC-194) y **`oip-ingesta` no tiene
  salida a Internet**: la regla `solo-base` de `deploy/oip-salida.sh` solo deja lo local, las
  respuestas, el DNS de la red y `oip-db` (DEC-349 5). Para probar que rechaza se usa `1.1.1.1`
  (un resolvedor de DNS público, no un comercio).
- **Puerto 8481 solo en `127.0.0.1`** (DEC-178; trampa T-16): antes de instalar se revisa que
  esté libre. Nunca se detiene ni se mueve un servicio que no es de OIP.
- **Rol `oip_ingesta`** (MIG-0009, `CONNECTION LIMIT 3`): el servicio usa a lo más 2
  conexiones; queda una para `oip adquisicion estado|autorizar` a mano.
- **Secretos nuevos:** `oip_ingesta_password` y `oip_ingesta_token`, aleatorios y por tubería
  (RNF-8). El token también lo necesita el Worker en la PC (archivo de solo el usuario).
- Mientras los comercios sigan con `active: false` (hasta la PoC-A, T68), la cola queda vacía y
  `tomar` responde 204.

**1. Puerto libre, imagen y esquema.** La imagen tiene que traer T66 y la base estar en
`0009_adquisicion` (§1.15). Se sigue §1.5 tal cual y se copia `config/` como en §1.12, paso 1:

```bash
cd ~/oip-pruebas
ss -ltn | grep -c ':8481 '                                      # 0: libre
podman ps --format '{{.Names}} {{.Ports}}' | grep -c 8481       # 0
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0021_consultas_extra (head)
cp config/*.yaml ~/oip/config/
file deploy/quadlet/oip-ingesta.container deploy/oip-salida.sh  # sin "with CRLF line terminators"
install -m 755 deploy/oip-salida.sh ~/oip/bin/oip-salida.sh
```

**2. `LOGIN` y contraseña de `oip_ingesta`**, como `oip_avisos` en §1.13, paso 2, cambiando
`oip_avisos` por `oip_ingesta` en el secreto, en `encrypt_password` y en `ALTER ROLE`:

```bash
cd ~/oip-pruebas
openssl rand -base64 32 | tr -d '\n' | podman secret create oip_ingesta_password -
podman secret ls --filter name=oip_ingesta_password   # solo nombre y fechas
```

Verificación (como §1.13, paso 2, con `oip_ingesta`): se espera `limite: 3`, `crawl_job:
<número>` (con `SELECT count(*) FROM crawl_job`) e `INSERT negado: ...` al intentar
`INSERT INTO client_request DEFAULT VALUES`.

**3. Token del Worker.** Se genera una sola vez en un archivo de solo el usuario, se crea el
secreto, Jesús lo copia a su PC y el archivo se borra:

```bash
cd ~/oip-pruebas
( umask 077; openssl rand -base64 33 | tr -d '\n' > ~/oip-ingesta.token )
podman secret create oip_ingesta_token ~/oip-ingesta.token
podman secret ls --filter name=oip_ingesta_token      # solo nombre y fechas
```

En la PC (PowerShell), al lado de `worker.toml` y fuera del repo del Worker:

```powershell
scp Agente@<rocky>:oip-ingesta.token "$env:USERPROFILE\oip-worker\oip-ingesta.token"
icacls "$env:USERPROFILE\oip-worker\oip-ingesta.token" /inheritance:r /grant:r "$($env:USERDOMAIN)\$($env:USERNAME):(R)"
```

Con `DOMINIO\usuario` y no solo el usuario: si el usuario y el equipo se llaman igual,
`icacls` resuelve el nombre al SID del equipo y el usuario no puede leer su propio archivo.
Comprobación: `icacls` debe listar solo `DOMINIO\usuario:(R)`.

Y de vuelta en Rocky: `shred -u ~/oip-ingesta.token`.

**4. Instalar y arrancar.**

```bash
cd ~/oip-pruebas
cp deploy/quadlet/oip-ingesta.container ~/.config/containers/systemd/
systemctl --user daemon-reload
systemctl --user start oip-ingesta
systemctl --user is-active oip-ingesta                       # active
journalctl --user -u oip-ingesta --no-pager -n 20            # "solo oip-db y DNS" y sin errores
podman port oip-ingesta                                      # 8481/tcp -> 127.0.0.1:8481
~/oip/bin/oip-salida.sh mostrar oip-ingesta                  # la tabla inet oip_salida
```

**5. Prueba sin el Worker.** Sin token responde 401 sin cuerpo; con el token, un latido con
otro equipo responde 409 (y deja un aviso 🛑 `IDENTIDAD` que `oip-avisos` manda); desde
dentro del contenedor no se puede salir a Internet:

```bash
cd ~/oip-pruebas
podman exec oip-ingesta python -c '
import urllib.request as u, json
t = open("/run/secrets/oip_ingesta_token").read().strip()
def post(ruta, cuerpo, token=None):
    h = {"Content-Type": "application/json"}
    if token: h["Authorization"] = "Bearer " + token
    r = u.Request("http://127.0.0.1:8481" + ruta, json.dumps(cuerpo).encode(), h)
    try:
        return u.urlopen(r, timeout=5).status
    except u.HTTPError as e:
        return e.code
print("sin token:", post("/v1/latido", {"phase": 1, "host": "x"}))         # 401
print("otro equipo:", post("/v1/latido", {"phase": 1, "host": "PRUEBA-RUNBOOK"}, t))  # 409
'
podman exec oip-ingesta python -c '
import socket
try:
    socket.create_connection(("1.1.1.1", 443), 5); print("ERROR: salió")
except OSError as e:
    print("salida negada:", type(e).__name__)
'
```

(El cliente de la prueba vive solo en ese comando, no en la imagen del Core: el gate de egress
sigue sin cliente de red fuera de `telegram.py`.)

**6. Desde la PC (fase 1).** El túnel y el Worker los arranca Jesús (o Claude por Remote
Control en T68) con la guía del repo `oip-worker`: `ssh -N -L 8481:127.0.0.1:8481
Agente@<rocky>` y `oip-worker verificar`.

**7. Evidencia de que no hay secretos de `oip-ingesta` en la imagen ni en los logs** (como
§1.13, paso 12): cada `grep` tiene que dar `0` sobre un conteo mayor que 0:

```bash
cd ~/oip-pruebas
podman inspect --format '{{json .Config.Env}} {{json .Mounts}}' oip-ingesta | wc -c   # > 0
journalctl --user -q -u oip-ingesta --no-pager | wc -l                                # > 0
for s in oip_ingesta_password oip_ingesta_token; do
  grep -cF -f <(podman secret inspect --showsecret --format '{{.SecretData}}' "$s") \
    <(podman inspect oip-ingesta)                                       # 0 (dos veces)
  grep -cF -f <(podman secret inspect --showsecret --format '{{.SecretData}}' "$s") \
    <(journalctl --user -q -u oip-ingesta --no-pager)                   # 0 (dos veces)
done
```

**8. Apagar y vuelta atrás.** `systemctl --user stop oip-ingesta` lo detiene (el Worker deja sus
resultados en su bandeja y los entrega al volver). Para quitarlo:

```bash
cd ~/oip-pruebas
systemctl --user stop oip-ingesta
rm -f ~/.config/containers/systemd/oip-ingesta.container
systemctl --user daemon-reload
systemctl --user is-active oip-ingesta   # inactive
```

No borra nada de la base; para quitar el `LOGIN` del rol: `ALTER ROLE oip_ingesta NOLOGIN` con
el dueño.

### 1.17 Búsqueda por artículo (parte D; T76)

No agrega contenedores, puertos ni secretos: usa `oip-ingesta` (crea y cierra las búsquedas),
`oip-avisos` (🔎 lista y 🛑 pasa 1 h) y `oip-web` (pantalla Solicitudes). Trae MIG-0011
(TAB-30, TAB-31, `crawl_job.search_id` y `query`), MIG-0012 (columnas de `client_request` para
`oip_lector`) y la configuración "4" (`client_search`). **Ningún comando de esta sección consulta
comercios**: la consulta la hace el Worker en la PC de Jesús.

**1. Imagen y esquema.** Se sigue §1.5 tal cual (etiqueta de vuelta atrás, respaldo y su prueba,
construir, migrar). La imagen nueva también lee la configuración "3": se instala primero, y con
"3" la búsqueda queda apagada.

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0021_consultas_extra (head)
systemctl --user restart oip-ingesta oip-avisos oip-web
systemctl --user is-active oip-ingesta oip-avisos oip-web      # active (tres veces)
~/oip/bin/oip-salida.sh mostrar oip-ingesta                    # la tabla inet oip_salida
```

**2. Worker de la PC.** Se actualiza **antes** de pasar a "4" (uno sin T75 contesta un `REQUEST`
con `ERROR` `SIN_URL`). Se detienen `oip-worker correr` y `descubrimiento servir`, sin una
corrida de descubrimiento a la mitad, y en el clon del Worker (PowerShell):

```powershell
git pull --ff-only
.venv\Scripts\pip install -e ".[dev,navegador]"
.venv\Scripts\oip-worker verificar
```

Después se vuelven a arrancar los dos. El túnel SSH no se toca.

**3. Configuración "4".** Con el PR de la configuración fusionado (si se niega porque el tablero
tiene otros valores, §1.19, paso 6):

```bash
cd ~/oip-pruebas
git pull --ff-only
cp config/*.yaml ~/oip/config/
deploy/oip-contenedor.sh oip config cargar /app/config/oip-config.yaml   # "created": true
systemctl --user restart oip-ingesta oip-avisos oip-web
```

**4. Una solicitud.** Un renglón de JSON Lines en un directorio temporal, con el cliente solo por
alias (RNF-11). `items` lleva de 1 a 3 modelos o GTIN; `modality`, `link_only` o
`buy_and_deliver`. El archivo se borra al terminar:

```bash
cd ~/oip-pruebas
( set -euo pipefail
  d="$(mktemp -d ~/oip/solicitud.XXXXXX)"
  trap 'rm -rf "$d"' EXIT
  chmod 755 "$d"
  printf '%s\n' '{"recordType": "client_request", "clientAlias": "ALIAS", "items": ["MODELO"], "quantity": 1, "modality": "link_only", "date": "AAAA-MM-DD"}' > "$d/solicitud.jsonl"
  chmod 644 "$d/solicitud.jsonl"
  OIP_DATOS_DIR="$d" deploy/oip-contenedor.sh oip cargar /datos/solicitud.jsonl   # loaded: 1
)
echo "solicitud: $?"   # 0
podman exec oip-db psql -U oip -d oip -At \
  -c "SELECT id, client_request_id, state, outcome FROM client_search ORDER BY id DESC LIMIT 1"
```

En la vuelta siguiente (60 s) aparece la búsqueda; el detalle se ve en Solicitudes del tablero y
el 🔎 llega por Telegram. Desde T80 lo normal es pedirla
en el tablero, con **Nueva búsqueda** (§1.20). Para repetirla por comando:
`podman exec oip-ingesta oip solicitud buscar <client_request_id>`.

**5. Tope de SerpApi.** Los `TRACK` y los `REQUEST` gastan juntos `daily_cap` (el día cambia a
medianoche de Tijuana), y `client_reserve` aparta una parte solo para los `REQUEST`. Un modelo
gasta 1 y un GTIN 2. Sin reserva, la cola de seguimiento puede gastar todo en la primera vuelta del
día y Home Depot sale "no consultado (tope diario)". El tope del Worker (`diario` en `[serpapi]` de
`parametros.toml`) tiene que ser igual o mayor que `daily_cap`. Una imagen anterior a la reserva no
lee una configuración con `client_reserve`: al volver atrás se quita (§1.10).
Lo gastado hoy por el Core:

```bash
cd ~/oip-pruebas
podman exec oip-db psql -U oip -d oip -At -c "SELECT kind, state, count(*) FROM crawl_job
  WHERE created_at >= date_trunc('day', now() AT TIME ZONE 'America/Tijuana')
                      AT TIME ZONE 'America/Tijuana' GROUP BY 1, 2 ORDER BY 1, 2"
```

**6. Vuelta atrás.** Para apagar la búsqueda basta volver a una configuración "3" con un
`version` nuevo (§1.10). Para quitar el esquema, con la configuración "3" ya activa y los tres
servicios detenidos: `deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade
0010_descubiertos` (borra las búsquedas, sus opciones y sus `REQUEST`; las solicitudes de
`client_request` se quedan), la imagen anterior (§1.10) y arrancar los servicios.

### 1.18 Ficha de Amazon por Keepa (parte A; T70)

No agrega contenedores, puertos, secretos en Rocky ni migraciones: Keepa lo llama el Worker en la
PC de Jesús, y su llave vive allá. **Ningún comando de esta sección consulta comercios ni Keepa.**

**1. Instalar.** Primero la imagen (§1.5; sin migración nueva) y después la configuración: una
imagen anterior no lee `acquisition.amazon.source`. Con Amazon en `active: false` nada cambia. Si
`config cargar` se niega porque el tablero tiene otros valores, §1.19, paso 6.

```bash
cd ~/oip-pruebas
cp config/*.yaml ~/oip/config/
deploy/oip-contenedor.sh oip config cargar /app/config/oip-config.yaml   # "created": true
systemctl --user restart oip-ingesta oip-avisos oip-web
```

**2. Encender Amazon (G5, solo Jesús).** Desde T83 se hace en Configuración › Comercios
(§1.22), sin PR ni carga; lo que sigue es el camino por archivo. Con Keepa contratado, el Worker actualizado y su llave en
la PC (runbook del Worker): un PR de configuración que en `retailers.amazon` ponga `active: true`,
`terms_reviewed_on: <fecha>` y `access_mode: api`, con `version` nueva, y se carga como en el paso
1. La primera vuelta crea un `AMAZON` por producto confirmado. Comprobación:

```bash
cd ~/oip-pruebas
podman exec oip-db psql -U oip -d oip -c "SELECT extraction_method, count(*),
  count(DISTINCT product_id) AS productos, max(observed_at) FROM price_observation
  WHERE extraction_method LIKE 'keepa:%' GROUP BY 1"
```

**3. Cancelar Keepa: borrar sus datos en 60 días.** Lo piden los términos de Keepa. En este orden:

1. PR de configuración con `retailers.amazon` en `active: false`; se carga como en el paso 1. El
   Worker deja de pedir fichas.
2. En la PC, borrar la llave y las respuestas guardadas (runbook del Worker).
3. En Rocky, contar, detener la ingesta, borrar y comprobar:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh oip keepa borrar                 # "done": false; solo cuenta
systemctl --user stop oip-ingesta
deploy/oip-contenedor.sh oip keepa borrar --confirmar     # "done": true
systemctl --user start oip-ingesta
deploy/oip-contenedor.sh oip keepa borrar                 # todo en 0
```

4. Los respaldos de `~/oip/respaldos/` hechos con Amazon encendido también traen esos datos: antes
   de los 60 días se hace un respaldo nuevo, se prueba (§1.10) y se borran los anteriores que los
   tengan. Es la única excepción a §1.2 para los respaldos, y la hace Jesús.

Las evaluaciones se conservan (los términos dejan guardar los análisis como registro interno).
`oip evaluacion recalcular` ya no coincide en las que usaron datos de Keepa.

### 1.19 Configuración en el tablero (parte C; T79)

Los valores de negocio (los mínimos de cada nivel, los descuentos, los costos, los viajes, los
avisos…) se ven y se cambian en el tablero, en **Configuración** (DEC-361). No agrega contenedores
ni puertos: guarda `oip-web`, con un rol nuevo, `oip_config` (MIG-0013). **Ningún comando de esta
sección consulta comercios.**

- **Manda la última versión guardada en la base**, venga del tablero o de un archivo (la de
  `loaded_at` más reciente, TAB-01). `oip-web` la usa al instante; `oip-ingesta` y `oip-avisos`, en
  su siguiente vuelta (60 s y 30 s), **sin reiniciarse**. Editar `~/oip/config/oip-config.yaml` y
  reiniciar un servicio ya no cambia nada por sí solo: hay que cargarlo (paso 6).
- **El archivo sigue haciendo falta**: cada servicio lo lee al arrancar y lo usa si la base todavía
  no tiene ninguna versión. Lo que no está en Configuración (qué comercios se consultan y a qué
  ritmo, el equipo autorizado, el chat de Telegram) se cambia ahí, en un PR, como siempre.
- **Rol `oip_config`** (`CONNECTION LIMIT 2`): solo lee y agrega filas en `config_version` y
  `config_change`. No puede modificar ni borrar una versión, ni ver las ofertas. Desde MIG-0014
  también agrega búsquedas de clientes (§1.20).
- Al guardar un valor que mueve las ofertas, `oip-ingesta` las vuelve a calcular con los datos que
  ya tienen (DEC-362); la pantalla enseña el avance.

**1. Imagen y esquema.** Se sigue §1.5 tal cual (etiqueta de vuelta atrás, construir, respaldo y su
prueba, migrar). **Se migra antes de reiniciar los servicios**: con el esquema anterior la pantalla
Inicio de la imagen nueva falla. La imagen anterior sí trabaja con el esquema nuevo.

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0021_consultas_extra (head)
```

**2. `LOGIN` y contraseña de `oip_config`**, como `oip_avisos` en §1.13, paso 2: el secreto,
aleatorio y por una tubería, y el verificador SCRAM calculado en el cliente. Imprime `listo` o el
tipo de error:

```bash
cd ~/oip-pruebas
openssl rand -base64 32 | tr -d '\n' | podman secret create oip_config_password -
podman secret ls --filter name=oip_config_password   # solo nombre y fechas
podman run --rm --network oip-core \
  --secret oip_db_password,type=mount,target=/run/secrets/oip_db_password \
  --secret oip_config_password,type=mount,target=/run/secrets/oip_config_password \
  localhost/oip-core:latest python -c '
import psycopg
def leer(n):
    with open("/run/secrets/" + n) as f:
        return f.read().strip()
try:
    with psycopg.connect(host="oip-db", dbname="oip", user="oip", connect_timeout=10,
                         password=leer("oip_db_password")) as c:
        c.execute("SET log_statement = 'none'")
        c.execute("SET log_min_error_statement = 'panic'")
        v = c.pgconn.encrypt_password(leer("oip_config_password").encode(), b"oip_config",
                                      b"scram-sha-256").decode()
        psycopg.ClientCursor(c).execute("ALTER ROLE oip_config LOGIN PASSWORD %s", (v,))
    print("listo")
except Exception as e:
    print(type(e).__name__)
'
```

**3. Verificación del rol:** entra, cuenta las versiones y no puede cambiarlas, borrarlas ni leer
las ofertas:

```bash
cd ~/oip-pruebas
podman run --rm --network oip-core \
  --secret oip_config_password,type=mount,target=/run/secrets/oip_config_password \
  localhost/oip-core:latest python -c '
import psycopg
with open("/run/secrets/oip_config_password") as f:
    p = f.read().strip()
try:
    with psycopg.connect(host="oip-db", dbname="oip", user="oip_config", password=p,
                         connect_timeout=10, autocommit=True) as c:
        print("limite:", c.execute("SELECT rolconnlimit FROM pg_roles"
                                   " WHERE rolname = current_user").fetchone()[0])
        print("config_version:", c.execute("SELECT count(*) FROM config_version").fetchone()[0])
        for que, sql in (("cambiar", "UPDATE config_version SET version = version"),
                         ("borrar", "DELETE FROM config_version"),
                         ("ofertas", "SELECT count(*) FROM evaluation")):
            try:
                c.execute(sql)
                print("ERROR: pudo", que)
            except psycopg.Error as e:
                print(que, "negado:", type(e).__name__)
except Exception as e:
    print(type(e).__name__)
'
```

Se espera `limite: 2`, `config_version: <número>` y tres renglones `negado:
InsufficientPrivilege`. Cualquier otra salida detiene la instalación.

**4. Instalar.** El Quadlet nuevo monta el secreto del paso 2 (sin él, `oip-web` no arranca):

```bash
cd ~/oip-pruebas
file deploy/quadlet/oip-web.container   # sin "with CRLF line terminators"
cp deploy/quadlet/oip-web.container ~/.config/containers/systemd/
systemctl --user daemon-reload
systemctl --user restart oip-web oip-ingesta oip-avisos
systemctl --user is-active oip-web oip-ingesta oip-avisos      # active (tres veces)
~/oip/bin/oip-salida.sh mostrar oip-ingesta                    # la tabla inet oip_salida
ss -ltnp | grep 8480                                           # solo 127.0.0.1:8480
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8480/entrar   # 200
```

**5. Comprobar en el tablero**, sin cambiar ningún valor: en Configuración › Qué comprar no sale el
aviso "Aquí solo puedes ver los valores", y **Guardar** sin tocar nada responde "No había nada que
guardar". Inicio abre y dice cuántas ofertas convienen. Abren también el Detalle de una oferta
evaluada antes del 23 de diciembre y la versión más vieja de Configuración › Historial (DEC-363).

**6. Cargar un archivo después de cambiar valores en el tablero.** `oip config cargar` no pisa en
silencio lo que se cambió en el tablero: si el archivo trae otros valores, no carga nada, los
enlista y sale con 1.

```bash
cd ~/oip-pruebas
git pull --ff-only
cp config/*.yaml ~/oip/config/
deploy/oip-contenedor.sh oip config cargar /app/config/oip-config.yaml
```

- Sin cambios del tablero, o si el archivo ya trae esos valores: `"created": true`, como siempre.
- Con choque, casi siempre se repite con `--conservar-tablero`: toma del archivo todo lo demás y
  deja encima los valores del tablero, en otra versión (`…T<n>`) que queda activa.
- `--descartar-tablero` usa solo el archivo: los valores del tablero se pierden. Se pueden volver a
  poner desde Configuración › Historial.
- Si los dos juntos no se pueden usar (por ejemplo, un nivel quedaría pidiendo más que el de
  arriba), no carga nada y dice cuál valor no va.

Para llevar al repo lo que se cambió en el tablero, `oip config exportar` imprime la versión activa
en YAML (sin comentarios):

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh oip config exportar
```

**7. Evidencia de que no hay secretos** (como §1.12, paso 9): cada `grep` tiene que dar `0`:

```bash
cd ~/oip-pruebas
grep -cF -f <(podman secret inspect --showsecret --format '{{.SecretData}}' oip_config_password) \
  <(podman inspect oip-web)                                             # 0
grep -cF -f <(podman secret inspect --showsecret --format '{{.SecretData}}' oip_config_password) \
  <(journalctl --user -q -u oip-web --no-pager)                         # 0
```

**8. Vuelta atrás.** Un valor se deshace en el tablero (Configuración › Historial). Para volver a la
imagen anterior a T79 (§1.10) el esquema se puede quedar, pero esa imagen lee los valores **del
archivo**: antes se guarda ahí la versión activa. Se copia con `cp`, no con `mv`, para que el
archivo conserve su permiso y su etiqueta de SELinux:

```bash
cd ~/oip-pruebas
( set -euo pipefail
  f="$(mktemp -p "${XDG_RUNTIME_DIR:?}" oip-config.XXXXXX)"
  trap 'rm -f "$f"' EXIT
  deploy/oip-contenedor.sh oip config exportar > "$f"
  test -s "$f"
  cp ~/oip/config/oip-config.yaml ~/oip/respaldos/"oip-config-$(date +%Y%m%d-%H%M).yaml"
  cp "$f" ~/oip/config/oip-config.yaml
)
echo "configuración al archivo: $?"   # 0
```

Después, la imagen y el Quadlet anteriores (sin el secreto) y reiniciar los tres servicios. Solo si
hace falta bajar el esquema: `deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade
0012_lector_solicitudes` (borra quién cambió qué y el avance del recálculo; las versiones guardadas
se quedan). Para quitar el `LOGIN` del rol: `ALTER ROLE oip_config NOLOGIN` con el dueño.

### 1.20 Nueva búsqueda desde el tablero (parte D; T80)

En Solicitudes, **Nueva búsqueda** guarda la solicitud de un cliente y `oip-ingesta` la busca en su
siguiente vuelta (60 s). No agrega contenedores, puertos, roles ni secretos: usa el rol
`oip_config`, que ya tiene que estar instalado (§1.19). **Ningún comando de esta sección consulta
comercios**; pedir una búsqueda en la pantalla sí gasta consultas del Worker.

**1. Imagen y esquema.** Se sigue §1.5 (etiqueta de vuelta atrás, construir, respaldo y su prueba,
migrar). **Se migra antes de reiniciar**: sin MIG-0014 el botón no puede guardar.

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0021_consultas_extra (head)
```

**2. Reiniciar los tres servicios** (los tres leen el resultado nuevo, "elige el artículo") y
comprobar:

```bash
cd ~/oip-pruebas
systemctl --user restart oip-web oip-ingesta oip-avisos
~/oip/bin/oip-salida.sh mostrar oip-ingesta                             # la tabla inet oip_salida
systemctl --user is-active oip-web oip-ingesta oip-avisos               # active (tres veces)
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8480/entrar   # 200
```

**3. Comprobar en el tablero.** Solicitudes › Nueva búsqueda abre el formulario y, al escribir un
modelo, dice qué comercios se consultan hoy y cuántas consultas quedan. Hasta ahí no se guarda ni se
gasta nada. La primera búsqueda real la pide Jesús.

**4. Vuelta atrás.** La imagen anterior no entiende una búsqueda "elige el artículo": primero se baja
el esquema **con la imagen nueva** y después se vuelve a la anterior (§1.10) y se reinician los tres.
Las solicitudes guardadas se quedan; las que estaban por elegir pasan a "sin opciones disponibles":

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade 0013_configuracion
```

### 1.21 Target y Walmart listos y apagados (parte A; T81)

Instala lo necesario para encenderlos después. **Ningún comando consulta comercios** y, apagados, no
se crea ningún trabajo para ellos.

**1. Imagen y esquema.** Se sigue §1.5. Se migra antes de reiniciar:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0021_consultas_extra (head)
```

**2. Reiniciar** `oip-web`, `oip-ingesta` y `oip-avisos`, y comprobar que los tres quedan `active`.
**Los tres antes del paso 3**: la imagen anterior no sabe leer `source: serpapi`.

**3. Cargar la configuración** `2026-12-23.2` con `oip config cargar --conservar-tablero` (§1.19). En
Configuración › Búsqueda automática aparecen Target y Walmart con "Se usa cuando el comercio esté
encendido"; en Inicio siguen solo las consultas de Home Depot.

**4. Vuelta atrás.** Primero se vuelve a cargar la configuración anterior y después la imagen (§1.10).
La migración puede quedarse; bajarla borra lo descubierto de los otros comercios.

**5. Best Buy (T81.3).** Solo es configuración: se carga la `2026-12-23.3` con `oip config cargar
--conservar-tablero`, sin imagen nueva ni reinicio. En Configuración › Comercios, Best Buy pasa de
"Todavía no están listos" a tener su interruptor, apagado.

**6. Encender uno (G5 de Jesús).** Antes, el Worker de la PC al día y reiniciado. Después: plan de SerpApi que alcance, `[serpapi] diario` y `mensual` en el Worker, y
encenderlo en Configuración › Comercios (§1.22).

### 1.22 Encender y apagar comercios desde Configuración (parte C; T83)

Solo cambia la imagen: sin migración, sin secretos y sin configuración nueva. **Instalar no enciende
nada.**

**1. Imagen.** Se sigue §1.5 y se reinician `oip-web`, `oip-ingesta` y `oip-avisos`. En Configuración
aparece **Comercios**, con Home Depot encendido y los demás apagados. Si §1.21 no está instalado, solo
salen Home Depot y Amazon.

**2. Encender uno (solo Jesús, con su usuario).** En Configuración › Comercios: mover el interruptor,
poner la fecha en que revisó los términos, leer cuántas consultas puede gastar y guardar. Se empieza a
consultar en un par de minutos. El plan de SerpApi o de Keepa y el tope del Worker se ajustan aparte.

**3. Apagarlo.** El mismo interruptor. "Deshacer" y "Volver a estos valores" no mueven comercios.

**4. Archivo.** Un archivo que traiga otro estado que el del tablero no se carga sin decirlo: con
`--conservar-tablero` gana lo que Jesús puso en la pantalla (§1.19).

**5. Vuelta atrás.** La imagen anterior (§1.10). Lo encendido sigue encendido: antes se apaga.

### 1.23 Compras y ventas (parte C; T85)

Agrega dos tablas y permisos al rol `oip_config`, que ya está instalado (§1.19). Sin secretos,
puertos, contenedores ni configuración nueva; el motor no cambia.

**1. Imagen y esquema.** Se sigue §1.5 y **se migra antes de reiniciar**:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0021_consultas_extra (head)
```

**2. Reiniciar solo `oip-web`** y comprobar:

```bash
cd ~/oip-pruebas
systemctl --user restart oip-web
systemctl --user is-active oip-web                                      # active
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8480/entrar   # 200
```

**3. Comprobar en el tablero.** El menú tiene **Compras** y el Detalle de una oferta, "Ya lo compré".
Abrirlas no guarda nada: la primera compra la registra Jesús.

**4. Vuelta atrás.** La imagen anterior (§1.10); el esquema puede quedarse. Bajarlo **borra las
compras registradas** y deja los resultados reales de sus ventas:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade 0015_descubiertos_comercios
```

### 1.27 Venta local desde el tablero (parte C; T89)

Agrega una tabla y permisos a los roles `oip_config`, `oip_ingesta` y `oip_lector`, que ya están
instalados. Sin secretos, puertos, contenedores ni configuración nueva.

**1. Imagen y esquema.** Se sigue §1.5 y **se migra antes de reiniciar**:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0021_consultas_extra (head)
```

**2. Reiniciar `oip-web` y `oip-ingesta`**, que es quien vuelve a calcular las ofertas, y comprobar:

```bash
cd ~/oip-pruebas
systemctl --user restart oip-web oip-ingesta
systemctl --user is-active oip-web oip-ingesta                          # active, dos veces
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8480/entrar   # 200
```

**3. Comprobar en el tablero.** El Detalle de una oferta tiene el botón **Venta local**. Abrir la
pantalla y ver la vista previa no guarda nada: el primer precio lo pone Jesús. Al guardarlo, la banda
azul debe decir "Listo" en un minuto o menos; si a los 5 minutos dice que revises `oip-ingesta`, ese
servicio está detenido o sigue con la imagen anterior.

**4. Vuelta atrás.** La imagen anterior en los dos servicios (§1.10); el esquema puede quedarse.
Bajarlo pierde quién puso y quitó cada precio; los precios vigentes se quedan y el motor los usa:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade 0017_reanudar_comercio
```

### 1.28 Reanudar un comercio en pausa (parte C; T90)

Solo agrega permisos al rol `oip_config`, que ya está instalado (§1.19). Sin tablas, secretos,
puertos ni configuración nueva.

**1. Imagen y esquema.** Se sigue §1.5 y **se migra antes de reiniciar**:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0021_consultas_extra (head)
```

**2. Reiniciar `oip-web` y `oip-avisos`** (el aviso 🛑 ahora enlaza a la pantalla) y comprobar:

```bash
cd ~/oip-pruebas
systemctl --user restart oip-web oip-avisos
systemctl --user is-active oip-web oip-avisos                           # active, active
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8480/entrar   # 200
```

**3. Comprobar en el tablero.** `/pausas` abre y dice qué comercios están en pausa, o que ninguno.
**No se pausa ni se reanuda nada para probar:** eso solo lo hace Jesús. Si el tablero no abre,
`oip adquisicion autorizar <comercio>` sigue sirviendo.

**4. Vuelta atrás.** La imagen anterior (§1.10); el esquema puede quedarse. Bajarlo solo quita los
permisos, lo autorizado se queda:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade 0016_compras
```

### 1.29 La PC se ajusta desde el tablero (parte C; T93)

Agrega una tabla de un renglón y sus permisos a `oip_ingesta` y `oip_lector`. Sin secretos, puertos
ni contenedores nuevos. **Primero Rocky y después la PC:** un Worker anterior sigue igual con este
Core, y un Worker nuevo con el Core anterior conserva lo suyo.

**1. Imagen y esquema.** Se sigue §1.5 y **se migra antes de reiniciar**:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini current   # 0021_consultas_extra (head)
```

**2. Reiniciar los tres servicios** (todos leen la configuración, que acepta campos nuevos) y comprobar:

```bash
cd ~/oip-pruebas
systemctl --user restart oip-web oip-ingesta oip-avisos
systemctl --user is-active oip-web oip-ingesta oip-avisos               # active, tres veces
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8480/entrar   # 200
```

**3. Antes de actualizar la PC**, revisar en Configuración › Búsqueda automática el reparto por
comercio: al actualizarse, la PC toma esa suma como tope del día, aunque tuviera otro.

**4. Actualizar el Worker** (`docs/runbook/pc-sola.md` de `oip-worker`). En un minuto o dos,
Configuración › Tu PC debe mostrar lo usado hoy y en el mes. Si a los 5 minutos no hay reporte, revisar
la VPN y la ventana "OIP servir".

**5. Vuelta atrás.** Primero, si ya se guardó algo en "Tu PC", dejar vacíos esos valores: el código
anterior no los conoce. Después, la imagen anterior (§1.10). La tabla puede quedarse; bajarla solo
pierde el último reporte. La PC conserva los últimos valores que tomó:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade 0018_precios_locales
```

### 1.30 Target por su tarea de Chrome (parte A; T94)

Sin migración, secretos, puertos ni contenedores nuevos. **Primero Rocky y después la PC:** con la
configuración anterior, el Core rechaza lo que entregue la tarea de Chrome de Target.

**1. Imagen.** Se sigue §1.5 y se reinician los tres servicios, como en §1.29 paso 2.

**2. Configuración**, con la imagen nueva ya puesta (la anterior no conoce `backup_from_hour`):

```bash
cd ~/oip-pruebas
cp config/*.yaml ~/oip/config/
deploy/oip-contenedor.sh oip config cargar /app/config/oip-config.yaml --conservar-tablero   # "created": true
```

Conserva lo que Jesús cambió en el tablero (topes, categorías, descuentos y Target encendido). En
Configuración › Búsqueda automática, Target debe decir "La tarea de Chrome lee las páginas de ofertas".

**3. PC.** Actualizar el Worker y seguir `docs/runbook/descubrimiento.md` §2.1 de `oip-worker`.

**4. Vuelta atrás.** Cargar primero, con otra `version`, un archivo con `source: serpapi` y sin
`backup_from_hour` para Target; después, la imagen anterior (§1.10).

### 1.31 Best Buy por su tarea de Chrome (parte A; T95)

Solo configuración: sin imagen, migración, secretos ni puertos nuevos. **Primero Rocky y después la
PC**, como en §1.30: con la configuración anterior, el Core rechaza lo que entregue la tarea.

**1. Configuración.**

```bash
cd ~/oip-pruebas
cp config/*.yaml ~/oip/config/
deploy/oip-contenedor.sh oip config cargar /app/config/oip-config.yaml --conservar-tablero   # "created": true
```

**2. PC.** Actualizar el Worker y seguir `docs/runbook/descubrimiento.md` §2.2 de `oip-worker`.

**3. Encender** (G5 de Jesús): repartir las consultas de SerpApi en Configuración › Búsqueda
automática y encender Best Buy en Configuración › Comercios. Mientras esté apagado, sus
páginas se guardan pero no se confirma ningún precio.

**4. Vuelta atrás.** Apagar Best Buy en el tablero y poner `activo = false` en su archivo de la PC.

### 1.32 Solo ofertas con descuento (parte A; T97)

Una migración (`0020_descuento_decide`), sin secretos ni puertos nuevos. **Primero Rocky y después la PC.**

**1. Respaldo, imagen y migración.** Se sigue §1.5; la base se migra **antes** de reiniciar los tres
servicios, como en §1.29 paso 2. `alembic current` debe decir `0021_consultas_extra (head)`.

**2. Configuración**, con la imagen nueva ya puesta (la anterior no conoce `default_category`):

```bash
cd ~/oip-pruebas
cp config/*.yaml ~/oip/config/
deploy/oip-contenedor.sh oip config cargar /app/config/oip-config.yaml --conservar-tablero   # "created": true
```

El descuento mínimo que Jesús puso en el tablero se conserva: para cambiarlo, Configuración ›
Búsqueda automática. Ahí mismo, Target y Best Buy ya no deben tener hora de respaldo de SerpApi.

**3. PC.** Actualizar el Worker (`docs/runbook/pc-sola.md` de `oip-worker`).

**4. Vuelta atrás.** Cargar, con otra `version`, un archivo sin `default_category`; después, la
imagen anterior (§1.10). La migración puede quedarse; bajarla marca como "no pasa" lo que no tiene
categoría:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade 0019_reporte_worker
```

### 1.33 Consultas extra para un cliente (parte D; T102)

Una migración (`0021_consultas_extra`), sin configuración, secretos ni puertos nuevos. **Primero Rocky y después la PC.**

**1. Respaldo, imagen y migración.** Se sigue §1.5; la base se migra **antes** de reiniciar los tres
servicios, como en §1.29 paso 2. `alembic current` debe decir `0021_consultas_extra (head)`.

**2. PC.** Actualizar el Worker (`docs/runbook/pc-sola.md` de `oip-worker`). Hasta entonces, una
búsqueda con consultas extra termina en "no consultado (tope diario)".

**3. Vuelta atrás.** La imagen anterior (§1.10) funciona con la migración puesta. Para bajarla:

```bash
cd ~/oip-pruebas
deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade 0020_descuento_decide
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
| T-17 | Regla de salida en un espacio de red que Podman recrea (el rootless compartido se borra cuando no queda ningún contenedor en una red puente) | La regla de `oip-avisos` va en el espacio de red del propio contenedor y la pone su `ExecStartPost` en cada arranque; si no puede, systemd lo detiene (§1.13) |

Las demás (T-05 a T-09, T-12, T-14, T-15) no aplican a la parte B; se revisan con la parte C y
con el VPS.
