# Runbook de operación de OIP

Runbook de DEC-183 (arquitectura §9.2): tabla maestra de los hosts, secretos, volúmenes que
nunca se borran, despliegue, migraciones y trampas conocidas. Hoy cubre **solo el servidor de
Jesús (Rocky Linux + Podman rootless) con la parte B** del REQ-2026-0001 (T23 de
`req-2026-0001-b-evaluacion`). El VPS (`oip-worker`) tiene su propio runbook en su repo; el
servicio HTTP, Metabase y Telegram llegan con la parte C.

Reglas que valen para todos los comandos de este documento:

- **Ningún comando consulta comercios** (DEC-041, DEC-122, DEC-194). Los archivos de carga son
  sintéticos (`tests/fixtures/`).
- **Todos los puertos en `127.0.0.1`** (DEC-178).
- **La contraseña de la base nunca se escribe** en un comando, un archivo del repo, un log ni el
  historial del shell: vive solo en el `podman secret` `oip_db_password` (RNF-8).
- Los comandos se corren como el usuario de Jesús (rootless), **desde la raíz del clon** del
  repo del Core, salvo que se diga otra cosa.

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
| Bases desechables | `oip_poc` (cargas sintéticas, §1.7) y `oip_test` (pruebas de integración, §1.8) |
| Secreto | `oip_db_password`, montado en `/run/secrets/oip_db_password` en `oip-db`, `oip-migraciones` y los contenedores efímeros |
| URL dentro de la red | `postgresql://oip@oip-db:5432/<base>` (sin contraseña: `OIP_DATABASE_URL`) |
| URL desde el host | `postgresql+psycopg://oip@127.0.0.1:5432/<base>` (sin contraseña) |
| Usuario de la imagen del Core | `oip` (uid 10001), sin privilegios |
| Respaldos | `~/oip/respaldos/` (permisos 700) |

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
openssl rand -hex 32 | tr -d '\n' | podman secret create oip_db_password -
podman secret ls --filter name=oip_db_password   # solo muestra nombre y fechas
```

- La imagen de TimescaleDB solo usa `POSTGRES_PASSWORD_FILE` al **inicializar un volumen vacío**.
  Si el volumen `oip-db-datos` ya tiene datos, cambiar el secreto no cambia la contraseña de la
  base: hay que cambiarla también con `ALTER ROLE` dentro de la base.
- Para usarla desde el host (solo en §1.8) se lee con
  `podman secret inspect --showsecret --format '{{.SecretData}}' oip_db_password` dentro de
  `$(...)`, nunca escrita a mano.

### 1.4 Instalación (primera vez)

1. Linger para que `systemd --user` siga sin sesión abierta:
   `loginctl enable-linger "$USER"`.
2. Comprobar la imagen de TimescaleDB (no se hace pull en Rocky: `Pull=never`):

   ```bash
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
6. Instalar los Quadlets y arrancar la base:

   ```bash
   mkdir -p ~/.config/containers/systemd
   cp deploy/quadlet/oip-core.network deploy/quadlet/oip-db-datos.volume \
      deploy/quadlet/oip-db.container deploy/quadlet/oip-migraciones.container \
      ~/.config/containers/systemd/
   systemctl --user daemon-reload
   systemctl --user start oip-db
   ```

7. Esperar a la base **por TCP en `127.0.0.1`** (no por el socket, §1.9):

   ```bash
   until podman exec oip-db pg_isready -h 127.0.0.1 -U oip -d oip; do sleep 2; done
   ```

8. Migrar (§1.5, pasos 3 a 5).

### 1.5 Despliegue y migración (cada vez)

1. Etiqueta de vuelta atrás de la imagen vigente (DEC-179), si ya existe una:

   ```bash
   podman tag localhost/oip-core:latest "localhost/oip-core:rollback-$(date +%Y%m%d)"
   ```

2. Construir: `podman build -f deploy/Containerfile -t localhost/oip-core:latest .`
3. **Respaldo antes de migrar** (I-06), con la fecha y la revisión actual en el nombre. Va por el
   socket local dentro del contenedor, así que no pide contraseña:

   ```bash
   rev="$(deploy/oip-contenedor.sh alembic -c /app/alembic.ini current 2>/dev/null | awk 'NR==1{print $1}')"
   podman exec oip-db pg_dump -Fc -U oip -d oip \
     > ~/oip/respaldos/"oip-$(date +%Y%m%d-%H%M)-antes-${rev:-vacia}.dump"
   ls -l ~/oip/respaldos/
   ```

4. Migrar con el contenedor de una sola ejecución (espera solo a `oip-db` con
   `pg_isready -h 127.0.0.1`). Como queda activo después de terminar (`RemainAfterExit`), para
   volver a correrlo se usa `restart`:

   ```bash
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

En `oip` **todavía vacía** (antes de la primera carga real), después del respaldo de §1.5:

```bash
A="deploy/oip-contenedor.sh alembic -c /app/alembic.ini"
Q() { podman exec oip-db psql -U oip -d oip -At -c "$1"; }

$A upgrade 0001_esquema && $A current
$A upgrade 0002_hypertables && $A current
Q "SELECT hypertable_name FROM timescaledb_information.hypertables ORDER BY 1"
#   amazon_listing_observation, availability_observation, price_observation
Q "SELECT hypertable_name, column_name, time_interval FROM timescaledb_information.dimensions ORDER BY 1"
#   las tres en observed_at, 7 days
$A downgrade 0001_esquema && $A current
Q "SELECT count(*) FROM timescaledb_information.hypertables"   # 0
$A upgrade head && $A current                                   # 0005_tab12_por_observacion (head)
Q "SELECT count(*) FROM timescaledb_information.hypertables"   # 3
```

Toda la corrida de `alembic` va en una sola transacción: si una reversión se niega, no queda
nada a medias. `0002` se niega a bajar si TAB-05 a TAB-07 tienen datos y `0003` se niega con
rechazos guardados (§1.9); en ese caso la vuelta atrás es restaurar el respaldo (§1.10).

### 1.7 Carga sintética en el contenedor (`oip config cargar` y `oip cargar`)

Se hace en la base desechable `oip_poc`, para no dejar datos sintéticos en el historial de
`oip` (con datos, `0002` ya no se puede bajar):

```bash
podman exec oip-db createdb -U oip oip_poc
OIP_BASE=oip_poc deploy/oip-contenedor.sh alembic -c /app/alembic.ini upgrade head
OIP_BASE=oip_poc deploy/oip-contenedor.sh oip config cargar /app/config/oip-config.yaml
OIP_BASE=oip_poc OIP_DATOS_DIR="$PWD/tests/fixtures/archivos" \
  deploy/oip-contenedor.sh oip cargar /datos/b34a.jsonl
OIP_BASE=oip_poc OIP_DATOS_DIR="$PWD/tests/fixtures/archivos" \
  deploy/oip-contenedor.sh oip cargar /datos/local_comparable__b34b.csv
```

Esperado (lo mismo que da `RepositorioMemoria`): `config cargar` imprime `"created": true` la
primera vez (y `false` si se repite, mismo `sha256`); `b34a.jsonl` da `loaded: 2`, `rejected: 2`
(`CAMPO OBLIGATORIO FALTANTE (exchangeRate)` en el renglón 2 y `TIPO DE REGISTRO DESCONOCIDO`
en el 4); `local_comparable__b34b.csv` da `loaded: 3`, `rejected: 1`
(`CAMPO OBLIGATORIO FALTANTE (condition)` en el renglón 5). `oip_poc` se conserva para la
prueba de restauración de §1.10 y se borra al final de esa prueba.

### 1.8 Pruebas de integración contra la base de Rocky

Las pruebas **borran las tablas de OIP** de la base a la que apuntan: solo contra `oip_test`,
nunca contra `oip`. La contraseña va en `PGPASSWORD` (la lee libpq), tomada del secreto en el
momento; la URL va sin ella.

```bash
podman exec oip-db createdb -U oip oip_test
OIP_TEST_DATABASE_URL='postgresql+psycopg://oip@127.0.0.1:5432/oip_test' \
PGPASSWORD="$(podman secret inspect --showsecret --format '{{.SecretData}}' oip_db_password)" \
  .venv/bin/pytest -m integracion -rxX
podman exec oip-db dropdb -U oip oip_test
```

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

- **Imagen:** `podman tag localhost/oip-core:rollback-<fecha> localhost/oip-core:latest`.
- **Esquema sin datos:** `deploy/oip-contenedor.sh alembic -c /app/alembic.ini downgrade <revisión>`.
- **Con datos:** restaurar el respaldo en una base limpia con el procedimiento de TimescaleDB
  para respaldos lógicos (`pg_dump -Fc`). La base destino tiene que tener la extensión
  `timescaledb` creada **antes** de restaurar y en la **misma versión** que la base de origen
  (con la misma imagen de `oip-db`, lo es). Después se llama `timescaledb_pre_restore()`, se
  restaura y se llama `timescaledb_post_restore()`. Sin esos dos pasos la restauración puede
  fallar o dejar las hypertables (TAB-05 a TAB-07) incompletas.

  ```bash
  restaurar() {  # restaurar <base destino> <archivo .dump>
    podman exec oip-db createdb -U oip "$1"
    podman exec oip-db psql -U oip -d "$1" -v ON_ERROR_STOP=1 \
      -c "CREATE EXTENSION IF NOT EXISTS timescaledb" \
      -c "SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'" \
      -c "SELECT timescaledb_pre_restore()"
    podman exec -i oip-db pg_restore -U oip -d "$1" < "$2"
    podman exec oip-db psql -U oip -d "$1" -v ON_ERROR_STOP=1 \
      -c "SELECT timescaledb_post_restore()"
  }

  # Versión de la extensión en el origen: debe ser la misma que imprime restaurar.
  podman exec oip-db psql -U oip -d oip -At \
    -c "SELECT extversion FROM pg_extension WHERE extname = 'timescaledb'"

  # Vuelta atrás real, solo si se decidió volver atrás:
  podman exec oip-db dropdb -U oip oip
  restaurar oip ~/oip/respaldos/<archivo>.dump
  ```

  Si al final se lee `errors ignored on restore: N`, la salida completa va a la evidencia y
  se revisa cada error antes de dar la base por buena; la comparación de abajo decide. Una
  restauración a medias se borra con `dropdb` y se repite.

- **Prueba de la restauración (23.2, DEC-179).** Un respaldo que nunca se restauró no está
  probado. En la PoC se restaura el respaldo de `oip_poc` (que ya tiene las cargas de §1.7) en
  la base desechable `oip_restaurada` y se compara con el origen:

  ```bash
  d=~/oip/respaldos/"oip_poc-$(date +%Y%m%d-%H%M)-prueba.dump"
  podman exec oip-db pg_dump -Fc -U oip -d oip_poc > "$d"
  restaurar oip_restaurada "$d"

  V="SELECT (SELECT version_num FROM alembic_version),
            (SELECT string_agg(hypertable_name || ':' || num_chunks, ',' ORDER BY hypertable_name)
               FROM timescaledb_information.hypertables),
            (SELECT count(*) FROM price_observation),
            (SELECT count(*) FROM availability_observation),
            (SELECT count(*) FROM amazon_listing_observation),
            (SELECT count(*) FROM load_run),
            (SELECT count(*) FROM evaluation)"
  for b in oip_poc oip_restaurada; do podman exec oip-db psql -U oip -d "$b" -At -c "$V"; done
  #   los dos renglones deben ser idénticos: misma revisión, las tres hypertables con los
  #   mismos chunks y los mismos conteos

  podman exec oip-db dropdb -U oip oip_restaurada
  podman exec oip-db dropdb -U oip oip_poc
  ```

- **Configuración:** cargar la versión anterior del YAML con `oip config cargar` (queda en
  TAB-01).

### 1.11 Evidencia de que no hay secretos en la imagen ni en los logs

```bash
podman image inspect --format '{{json .Config.Env}}' localhost/oip-core:latest
podman history --no-trunc --format '{{.CreatedBy}}' localhost/oip-core:latest \
  | grep -icE 'pass|secret|token'                                       # 0
podman run --rm localhost/oip-core:latest sh -c 'ls /app; ls /run/secrets 2>&1'  # sin config/ ni secretos
grep -cF -f <(podman secret inspect --showsecret --format '{{.SecretData}}' oip_db_password) \
  <(journalctl --user -u oip-db -u oip-migraciones --no-pager)          # 0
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
| T-11 | Scripts con CRLF | Los `.sh` se editan con LF |
| T-13 | Reiniciar en vez de migrar | Solo en `oip_poc` y `oip_test`; `oip` se migra con respaldo |

Las demás (T-05 a T-09, T-12, T-14, T-15) no aplican a la parte B; se revisan con la parte C y
con el VPS.
