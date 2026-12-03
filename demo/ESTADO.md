# Estado del Inc. 1 "Ver el motor" (para retomar)

Rama `feat/inc1-ver-el-motor`, PR #72 (sin merge; el merge es de Jesús), issue #71.
Actualizado: 2026-12-01, después de la prueba en Rocky (corrección del puerto publicado en
`tablero`).

## Bloque del 2026-12-01

| Tarea | Estado | Dónde |
|---|---|---|
| 1. Verificar el puerto configurable | Hecha: todo estaba; no hubo que cambiar código | Este PR (#72) |
| 2. Reglas fijas del agente (`.github/copilot-instructions.md`) | Hecha, sin merge | Rama `chore/copilot-instructions`, PR #73 |
| 3. Borrador de diseño de la UI (7 de dic.) | Hecha, sin merge | Rama `docs/diseno-ui-borrador`, PR #74; estado en `docs/diseno/ESTADO.md` |

Verificación de la tarea 1, sobre el commit `11c833b` (ya en `origin`):

- `demo/inc1.sh` usa `MB_PUERTO="${MB_PUERTO:-3100}"` (número de 1024 a 65535) y `estado`
  muestra `127.0.0.1:<puerto>` y si está libre, en uso por la demo u ocupado.
- `demo/metabase/tablero.py` imprime el enlace con el mismo puerto: `tablero` le pasa
  `MB_PUERTO` al contenedor y se niega si no coincide con el que publica Metabase.
- `demo/README.md` y `demo/guion-inc1.md` explican `MB_PUERTO=3200` y el túnel
  `ssh -N -L 3200:127.0.0.1:3200 Agente@10.187.21.30`.
- Metabase solo se publica en `127.0.0.1` (`--publish "127.0.0.1:${MB_PUERTO}:3000"`); ninguna
  otra interfaz.
- La nota `docs/incrementos/inc1-ver-el-motor.md` todavía dice `127.0.0.1:3100`: se corrige junto
  con lo probado en Rocky (punto 3 de "Qué falta").
- Pruebas en este equipo (Windows): `ruff` en verde; `pytest` da 6146 que pasan y 19 que fallan
  por el entorno, ninguna del motor: `time.tzset` no existe en Windows (t09), rutas con `\` y el
  `bash` de WSL sin distribución (t23), y un archivo local sin seguimiento en `.tmp/oip/` que
  revisa t05. En la CI (Linux) corren todas.

## Qué se hizo

- PR #72 con la nota de alcance, 25 renglones sintéticos, `demo/inc1.sh`, las vistas
  `reporting.*` con el rol de solo lectura, el script del tablero, el README y el guion.
- Los datos se simularon en local con el motor real y `RepositorioMemoria`: dan lo esperado
  (2 oportunidades, 2 descartadas, 2 en revisión manual y 4 rechazos; tabla en `README.md`).
- Revisión de seguridad: un hallazgo MEDIUM (el lector hereda los permisos de `PUBLIC`). Se
  corrigió dentro de `oip_demo`; lo que toca a `oip` quedó como pendiente de Jesús en la nota.
- En Rocky el puerto 3100 está ocupado por otro servicio. Ahora el puerto de Metabase se da
  con `MB_PUERTO` (3100 si no se da), siempre en `127.0.0.1`:
  - `estado` muestra el puerto y si está libre, en uso por la demo u ocupado.
  - `metabase` se detiene si el puerto está ocupado y vuelve a crear el contenedor si existía
    con otro puerto.
  - `tablero` imprime el enlace con ese puerto y se niega si no coincide con el de Metabase.
  - Se probó con `podman`, `ss` y `curl` simulados en Git Bash. La simulación no detectó que la
    plantilla `{{.HostIp}}` no existe en el podman de Rocky: se vio en Rocky y se corrigió a
    `{{.HostIP}}` (y sin ocultar el error de `podman container inspect`).

## En qué paso vamos

En Rocky (2026-12-01, `MB_PUERTO=3200`) la cadena llegó hasta `tablero`: `verificar` dio
COINCIDE, `lector` terminó bien y Metabase responde en `127.0.0.1:3200`. `tablero` se negó con
"publicado en ningún puerto": la plantilla de `podman container inspect` usaba `{{.HostIp}}`, que
el podman de Rocky no conoce (el campo es `HostIP`; `HostIp` llegó después, podman#29164), y el
error quedaba oculto. Ya está corregido en `demo/inc1.sh`. Metabase sigue arriba, así que basta
con actualizar el clon y correr `estado` y `tablero`:

```bash
cd /home/Agente/oip-pruebas && git checkout demo/inc1.sh && git pull --ff-only && chmod +x demo/inc1.sh
export MB_PUERTO=3200
demo/inc1.sh estado       # "publicado en 127.0.0.1:3200" y "en uso por oip-demo-metabase (la demo)"
demo/inc1.sh tablero      # imprime http://localhost:3200/public/dashboard/<id>
```

Desde cero, siempre desde el clon (desde `~` git dice "no es un repositorio git"):

```bash
cd /home/Agente/oip-pruebas && git status --short --branch   # rama feat/inc1-ver-el-motor
git checkout demo/inc1.sh && git pull --ff-only && chmod +x demo/inc1.sh
export MB_PUERTO=3200
demo/inc1.sh estado       # "cargas: 1" = base y cargar ya corrieron: sigue con verificar
demo/inc1.sh base         # solo si oip_demo no existe o no tiene cargas
demo/inc1.sh cargar       # ídem
demo/inc1.sh verificar && demo/inc1.sh lector && demo/inc1.sh metabase && demo/inc1.sh tablero
```

La última línea se detiene en el primer paso que falle.

## Qué falta

1. `tablero` con la corrección de la plantilla. Después, abrir el tablero por el túnel
   `ssh -N -L 3200:127.0.0.1:3200 Agente@10.187.21.30`.
2. Actualizar `docs/incrementos/inc1-ver-el-motor.md` con lo probado en Rocky y el resultado
   (sin contraseñas). Después, commit y push.
3. Que Jesús decida el pendiente de seguridad: `REVOKE` en `oip` o una regla en `pg_hba.conf`.
4. Merge del PR #72: solo Jesús.

## Avisos para los pasos que faltan

- **`lector`**: en la prueba del rol, la línea de `evaluation` puede salir como `ERROR:
  permission denied for schema public`. Se espera así: el lector ya no puede usar el esquema
  `public`. El paso termina bien.
- **`tablero`**: si falla con `Metabase respondió ... en PUT /api/setting/enable-public-sharing`,
  es porque ese ajuste ya viene fijado por variable de entorno; la corrección es quitar esa
  llamada.
- Correcciones preparadas y **no subidas** (por la instrucción de no cambiar nada más que el
  puerto); se suben si aparece el error o si Jesús lo pide:
  1. La prueba del rol en `lector`, sin el `ERROR` de arriba (pregunta por el catálogo).
  2. `tablero.py`: sin el `PUT` de `enable-public-sharing` y sin el campo `color` al crear la
     colección.
  3. `CONNECTION LIMIT` del lector de 5 a 20: Metabase puede abrir hasta 15 conexiones y, con
     5, una tarjeta podría fallar con `too many connections for role`.
  4. `crear_secreto` sin `--label`, por si el `podman` de Rocky no lo acepta en `secret create`.
  5. La frase "Por qué" con "Canal: Venta local" en lugar de "Vendiendo en Venta local".
  6. El comando para borrar la imagen de Metabase, con su digest.
