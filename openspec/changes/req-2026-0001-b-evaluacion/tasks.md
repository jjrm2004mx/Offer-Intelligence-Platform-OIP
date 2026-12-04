# Tasks

Tareas de la parte B del REQ-2026-0001 v2.9 (`req-2026-0001-b-evaluacion`). **1 tarea = 1 PR**, de 4 a 8 h (DEC-228). Cada tarea dice qué construye de `design.md` con sus identificadores (`CMP`, `TAB`, `CTR`, `PAR`, `RNF`). Las tareas de escenarios cubren escenarios completos de una sola capacidad; las de cimientos (T01 a T06) y la de operación (T23) no tienen escenarios y sus comportamientos salen de la estrategia de pruebas de `design.md` §12.

## Hitos y ruta crítica

| Hito | Resultado comprobable | Tareas |
|---|---|---|
| H1 Cimientos listos | El paquete instala, el dinero redondea solo la lista cerrada, la configuración de §5 carga con versión, el contrato y las capturas validan su forma, el motor devuelve un registro, las migraciones suben y bajan y el repositorio guarda y lee en memoria y en PostgreSQL | T01, T02, T03, T04, T05, T06 |
| H2 Entradas | Una observación inválida da `RECHAZADA_VALIDACION` con su motivo; un archivo JSON Lines o CSV carga, rechaza por registro y deja su reporte | T07, T08a, T08b, T08c |
| H3 Referencias de precio | Precio habitual con episodio de liquidación, descuento real, franja y calidad del precio, como B30, B6 y B7 | T09, T10 |
| H4 La parte evalúa una oferta de punta a punta | B1 completo: confianza, referencias, costo de compra, los dos canales, elección, nivel del aviso y resultado | T11 |
| H5 Canales, referencias y configuración completos | Todos los escenarios de `canales-y-margen`, B14, B32, B27 y B31 | T24, T25, T12, T13, T14, T15, T16, T17 |
| H6 Resultado completo | Descartadas, revisión manual, evitar, particular y usados | T18, T19, T20 |
| H7 Carga que evalúa, guarda, reevalúa y reproduce | B34 (a) de punta a punta, registro en PostgreSQL recalculable, ≤ 2 s, y reevaluación con "ya no recomendado" | T21, T22 |
| H8 Desplegado en Rocky | Migraciones probadas en Rocky (PoC de DEC-179) y carga de un archivo con Podman, con evidencia en el PR | T23 |
| H9 Cierre de observaciones de H5 y H7 | `oip cargar` aplica las listas por marca o producto; la oportunidad abierta no se cierra por una observación vieja ni por empate; entradas y regla de cadena cerradas | T26, T27, T28 |
| H10 Cierre del triage del #34 | Runbook que se detiene al primer fallo y revierte la configuración sin sorpresas; montos y códigos del reporte leídos igual en `validar` y `cargar`; `canal_elegido` y `nivel` coherentes con el estado; limitaciones del Inc. 1 y observaciones de T13 escritas | T29, T30, T31, T32 |
| H11 Cierre de observaciones de H10 | Runbook, `.gitattributes`, CTR-06, demo y pruebas sin las observaciones de H10; ningún monto de la evaluación tumba la carga sin reporte y un envío negativo se rechaza | T33, T34 |
| H12 Cierre de observaciones de H11 | Un renglón rechazado al evaluar no deja efectos en otras evaluaciones ni se reintenta; un desborde al reevaluar otra oportunidad no rechaza el renglón; un monto en notación científica en CSV se rechaza; la prueba de Target a $99 lleva `B9 (base)` | T35 |

**Ruta crítica:** T01 → T02 → T04 → T09 → T10 → T11 → T20 → T21 → T22 → T23 (72 h). En paralelo: T03 (después de T01), T05 → T06 y T07 → T08a → T08b → T08c (después de T04), T24 y T25 (después de T11) y T12 a T19 (después de T11; T12 a T16 y T18 esperan además a T24, y T13, T16 y T18 a T25). T26, T27 y T28 después de T22 (T28 además después de T16 y T17), y T19 espera además a T26. T29 a T32 después de T28, en paralelo entre sí. T33 después de T32 y T34 después de T30, en paralelo entre sí. T35 después de T33 y T34. Total: 37 tareas, 204 h. T08 se partió en T08a y T08b, y se agregaron T24 y T25, por las observaciones del issue #34 (DEC-273). T08c se agregó al cerrar H2, por las observaciones del #34 sobre T08a y T08b (DEC-281). T26, T27 y T28 se agregaron al cerrar H5 y H7 (DEC-296). T29 a T32 se agregaron al cerrar el triage del #34 (DEC-313). T33 y T34 se agregaron al cerrar H10 (DEC-322). T35 se agregó al cerrar H11 (DEC-330).

**Definition of Done común** (todas las tareas): comportamientos esperados con prueba en verde (los escenarios con `@pytest.mark.scenario("<ID de la matriz>")`); `ruff check .` y `ruff format --check .` limpios; `bash scripts/check-egress.sh src` en verde; sin secretos ni datos personales en código, logs, pruebas o commits; sin `float` en montos; gates de GitHub Actions en verde; commits con `Refs: #2` y `Change: req-2026-0001-b-evaluacion`; PR revisado y fusionado por Jesús (G4).

## 1. T01 — Estructura del paquete, catálogos cerrados y dinero (cimientos)

- **Objetivo:** dejar el paquete con su estructura, sus dependencias, los catálogos cerrados y el único módulo que redondea dinero.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio; lo ejercitan B33 (redondeo) y todos los escenarios con montos.
- **Alcance:** subpaquetes `entradas/`, `evaluacion/`, `persistencia/`; dependencias de `design.md` §5 en `pyproject.toml`; marcador `integracion`; `dinero.py`; `catalogos.py`.
- **Fuera de alcance:** configuración, contrato, persistencia y cualquier fórmula de negocio.
- **Construye (design.md):** CMP-01, CMP-02, CMP-03, RNF-5, RNF-6, RNF-10
- **Comportamientos esperados** (design.md §8, §9, §12): `redondear` aplica `ROUND_HALF_UP` a centavos para cada `TipoMonto` (2.2475 → 2.25, 5.215 → 5.22, 2.5375 → 2.54, 76.614750 → 76.61, −9.125 → −9.13); un `float` levanta `TypeError`; `formatear_porcentaje` da 1 decimal sin alterar el valor usado para comparar; los enums tienen los valores y el orden de §9 (el orden de motivos es el de REQ §3.2.3).
- **Guía de implementación:** ningún otro módulo usa `quantize`; los catálogos guardan el código exacto del REQ (con espacios y acentos) y su "lleva a"; las dependencias nuevas se justifican en el PR y pasan `pip-audit`; ninguna es cliente HTTP.
- **Depende de:** —. **Estimación:** 6 h.
- **DoD:** común; `pip install -e ".[dev]"` funciona en Windows (`py -3`) y Linux.

- [x] 1.1 Crear la estructura de subpaquetes, agregar las dependencias y el marcador `integracion`, y verificar que `pytest` y `ruff` corren limpios
- [x] 1.2 Implementar `dinero.py` con la lista cerrada de `TipoMonto` y verificar las pruebas unitarias de redondeo, negativos, `float` y porcentajes
- [x] 1.3 Implementar `catalogos.py` (§9) y verificar con pruebas unitarias los valores y el orden de motivos, niveles y calidad

## 2. T02 — Configuración versionada (cimientos)

- **Objetivo:** cargar la configuración desde YAML con esquema estricto, huella y versión, sin valores por defecto en el código.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio; la ejercitan todos, y B27 y B31 la prueban en T17.
- **Alcance:** esquema de las secciones PAR-01 a PAR-13; `configuracion.py`; `tests/fixtures/config/base.yaml` (REQ §5, con "—" como clave ausente); `config/oip-config.yaml` inicial de producción con la fuente de cada valor en comentarios (Pendiente 7).
- **Fuera de alcance:** guardar la versión en la base (T06) y la CLI (T08b); secciones de las partes A, C y D.
- **Construye (design.md):** CMP-04, PAR-01, PAR-02, PAR-03, PAR-04, PAR-05, PAR-06, PAR-07, PAR-08, PAR-09, PAR-10, PAR-11, PAR-12, PAR-13, RNF-2, RNF-6
- **Comportamientos esperados** (design.md §7, §12): un archivo válido da un objeto inmutable con `version`, `schemaVersion` y `sha256` estable; un parámetro faltante, un tipo inválido o una sección desconocida rechazan el archivo entero con el nombre del parámetro; los montos y porcentajes quedan como `Decimal`; los dos archivos del repo cargan.
- **Guía de implementación:** pydantic en modo estricto, `extra="forbid"`; comisiones con los tres tipos (`flat`, `total_threshold`, `tiers`) y el mínimo por unidad; la tasa de devolución asignada referencia otra categoría (S-27); el umbral de demanda se deriva del tamaño de la categoría (DEC-225); dominios de comercios solo en `config/` y en `tests/fixtures/` (gate de egress).
- **Depende de:** T01. **Estimación:** 7 h.
- **DoD:** común; Jesús revisa los valores de `config/oip-config.yaml` en el PR.

- [x] 2.1 Definir el esquema de PAR-01 a PAR-13 y la carga con huella y verificar las pruebas unitarias de archivo válido, faltante, tipo inválido y sección desconocida
- [x] 2.2 Escribir `tests/fixtures/config/base.yaml` y `config/oip-config.yaml` y verificar que los dos cargan y que `check-egress.sh src` sigue en verde

## 3. T03 — Contrato de ingesta 3.1 y esquemas de capturas (cimientos)

- **Objetivo:** modelar la observación del contrato 3.1 y las 7 capturas con los nombres y tipos de `design.md` CTR-04.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio; los ejercitan B20 (T07) y B34 (T08b, T21).
- **Alcance:** `entradas/contrato.py` (contrato 3.1 citado de la arquitectura §8, `schemaVersion` 3.1 / 3.0 / ausente, reglas del particular de DEC-227 b, `title` armado con `brand` + `model`, GTIN con dígito verificador) y `entradas/capturas.py` (7 esquemas, conversión MXN → USD sin redondear).
- **Fuera de alcance:** validación contra la configuración (dominios, ciudades: T07) y lectura de archivos (T08b).
- **Construye (design.md):** CMP-05, CMP-06, CTR-01, CTR-04, RNF-7, RNF-11
- **Comportamientos esperados** (design.md §6, §12): cada obligatorio faltante produce `CAMPO OBLIGATORIO FALTANTE (<campo>)` con el nombre del campo del archivo y en el orden de §6; campos desconocidos se descartan; `client_request` no tiene campo de notas; un GTIN con dígito verificador inválido no confirma la coincidencia; `price.current` con más de 2 decimales o ≤ 0 se marca para `PRECIO INVÁLIDO`.
- **Guía de implementación:** el contrato no se redefine: los nombres y obligatorios son los de la arquitectura §8; `recordType` no es parte del modelo (lo quita el cargador); el alias del cliente nunca se escribe en logs ni en mensajes de error.
- **Depende de:** T01. **Estimación:** 6 h.
- **DoD:** común.

- [x] 3.1 Implementar el modelo del contrato 3.1 con las reglas del particular y verificar las pruebas unitarias de obligatorios, `schemaVersion`, `title` y GTIN
- [x] 3.2 Implementar los 7 esquemas de capturas y verificar las pruebas unitarias de obligatorios, conversión de MXN y campos desconocidos descartados

## 4. T04 — Contexto, registro de evaluación y esqueleto del motor (cimientos)

- **Objetivo:** fijar los tipos de dominio que usa todo el motor, su serialización reproducible y la precedencia de §3.2.4.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio; la precedencia la verifican B3 y B29 (T18) y todos los escenarios con resultado.
- **Alcance:** `evaluacion/contexto.py` (`ContextoEvaluacion`, `RegistroEvaluacion` con todos los campos de REQ §7 y de TAB-10/TAB-11, serialización CTR-06); `evaluacion/resultado.py` (reunir motivos y precedencia); `evaluacion/motor.py` con los pasos de §3 de `design.md` como funciones vacías que las tareas siguientes llenan.
- **Fuera de alcance:** las reglas de cada paso.
- **Construye (design.md):** CMP-09, CMP-16, CMP-17, CTR-06, RNF-3
- **Comportamientos esperados** (design.md §3, §9, §12): ida y vuelta de la serialización da un contexto igual y una salida byte a byte igual; la precedencia da DESCARTADA con cualquier motivo de descarte, luego SOLO_REFERENCIA, luego REVISION_MANUAL, luego NIVEL_ASIGNADO o SIN_NIVEL; el motivo principal es el primero en el orden de §3.2.3 y se guardan todos.
- **Guía de implementación:** `evaluacion/` no importa `persistencia/` ni usa el reloj; el `instante` es parte del contexto; la versión de configuración y las versiones de RN viajan en el contexto.
- **Depende de:** T02, T03. **Estimación:** 7 h.
- **DoD:** común.

- [x] 4.1 Implementar `ContextoEvaluacion` y `RegistroEvaluacion` con su serialización canónica y verificar la prueba de ida y vuelta
- [x] 4.2 Implementar la precedencia de §3.2.4 y el esqueleto del motor y verificar las pruebas unitarias de la tabla de precedencia

## 5. T05 — Modelo de datos y migraciones (cimientos)

- **Objetivo:** crear el esquema de PostgreSQL + TimescaleDB con migraciones versionadas.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio; el registro lo ejercitan B34 (a) y B2 (b) / B9 (b) en T21 y T22.
- **Alcance:** `persistencia/tablas.py` (SQLAlchemy Core) y `migrations/` (Alembic): `0001_esquema` (TAB-01 a TAB-12) y `0002_hypertables` (TAB-05 a TAB-07).
- **Fuera de alcance:** repositorios (T06); compresión, agregados y retención (Pendiente 8); PoC en Rocky (T23).
- **Construye (design.md):** CMP-19, TAB-01, TAB-02, TAB-03, TAB-04, TAB-05, TAB-06, TAB-07, TAB-08, TAB-09, TAB-10, TAB-11, TAB-12, RNF-10
- **Comportamientos esperados** (design.md §4, §12): `alembic upgrade head` y `downgrade base` funcionan contra un contenedor TimescaleDB; las hypertables existen; los `CHECK` rechazan códigos fuera del catálogo; las claves únicas de idempotencia existen. Pruebas `@pytest.mark.integracion`, que se saltan sin `OIP_TEST_DATABASE_URL`.
- **Guía de implementación:** claves primarias con la columna de tiempo; montos `numeric(12,2)`, medianas y conversiones `numeric(14,4)`; ninguna tabla guarda el contenido de un renglón rechazado; la URL de pruebas sale del entorno, nunca del repo.
- **Depende de:** T04. **Estimación:** 7 h.
- **DoD:** común; evidencia en el PR de las pruebas de integración corridas en local.

- [x] 5.1 Definir las tablas de §4 en SQLAlchemy Core y la migración `0001_esquema` y verificar `upgrade` / `downgrade` en una prueba de integración
  - Evidencia de integración (T05): Jesús la corrió el 2026-11-19 en Rocky Linux 10.2 contra `docker.io/timescale/timescaledb:latest-pg16` (digest `sha256:62a5323a3c2e35f16b8e0a9fb8f15ac4bb7d95d57f5a95ab7767d4fcb51b9e8d`): 84 passed y 1 skipped (la esperada, `test_sin_timescaledb_la_0002_falla_y_no_deja_nada_a_medias`), 0 fallidas.
- [x] 5.2 Escribir `0002_hypertables` y verificar en integración que TAB-05 a TAB-07 son hypertables
  - Evidencia de integración (T05): Jesús la corrió el 2026-11-19 en Rocky Linux 10.2 contra `docker.io/timescale/timescaledb:latest-pg16` (digest `sha256:62a5323a3c2e35f16b8e0a9fb8f15ac4bb7d95d57f5a95ab7767d4fcb51b9e8d`): 84 passed y 1 skipped (la esperada, `test_sin_timescaledb_la_0002_falla_y_no_deja_nada_a_medias`), 0 fallidas.

## 6. T06 — Repositorios en memoria y PostgreSQL (cimientos)

- **Objetivo:** dar al cargador y al ensamblador una interfaz de datos con dos implementaciones equivalentes.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio; lo ejercitan B34 (T08b, T21) y la reevaluación (T22).
- **Alcance:** `persistencia/repositorios.py`: Protocol `Repositorio`, `RepositorioMemoria`, `RepositorioPostgres`; guardar y leer observaciones (con TAB-08), capturas, versiones de configuración, cargas y evaluaciones; lecturas "a un instante" de §5 de `design.md`; conexión con la contraseña del `podman secret`.
- **Fuera de alcance:** armar el contexto (T21).
- **Construye (design.md):** CMP-20, RNF-8
- **Comportamientos esperados** (design.md §5, §12): la misma batería de contrato pasa con memoria y con PostgreSQL (integración); un duplicado por clave de idempotencia no se guarda dos veces; ninguna lectura devuelve datos posteriores al instante; la URL de conexión no aparece en logs ni en excepciones.
- **Guía de implementación:** una transacción por registro y por evaluación; `Decimal` de ida y vuelta sin `float`; la contraseña se lee del archivo del secreto si existe.
- **Depende de:** T05. **Estimación:** 8 h.
- **DoD:** común; evidencia de la batería contra PostgreSQL en local.

- [x] 6.1 Implementar `Repositorio` y `RepositorioMemoria` y verificar la batería de contrato en CI
- [x] 6.2 Implementar `RepositorioPostgres` con la conexión por secreto y verificar la misma batería en integración
  - Implementado en el PR de T06 (con la migración `0003_registro_de_rechazo`, DEC-250).
  - Evidencia de integración (T06): Jesús la corrió el 2026-11-21 en Rocky Linux 10.2 contra `docker.io/timescale/timescaledb:latest-pg16` (digest `sha256:2f190aac33a7ee3913e104082e7ec953d3183b3e228331a11de359b00e413843`) sobre 0bb6da4: integración 159 passed y 1 skipped (la esperada, `test_sin_timescaledb_la_0002_falla_y_no_deja_nada_a_medias`), 0 fallidas; suite completa 3890 passed, 1 skipped.

## 7. T07 — Validación de cada observación (B20)

- **Objetivo:** paso 1 de REQ §3.2 con `RECHAZADA_VALIDACION` y su motivo.
- **Capacidad:** `carga-y-validacion`. **Escenarios:** B20 (a), B20 (b), B20 (c), B20 (d), B20 (e), B20 (f), B20 (g), B20 (h).
- **Alcance:** `entradas/validacion.py` (precio, dominio autorizado, enlace `https` de plataforma permitida, obligatorios del contrato y del particular, ciudad); el paso 1 del motor y el registro de rechazo.
- **Fuera de alcance:** lectura de archivos (T08b).
- **Construye (design.md):** CMP-07, CMP-17, RNF-7, RNF-4
- **Comportamientos esperados:** los 8 escenarios de B20; además, el orden de comprobaciones de `design.md` §6 cuando fallan dos a la vez (prueba unitaria); la publicación de un particular con `availability.state` distinto de `listed` se rechaza (REQ §6 punto 1; DEC-242).
- **Guía de implementación:** validación sintáctica de la URL (host igual o subdominio de un dominio autorizado; prefijo de ruta de la plataforma si lo configura PAR-09); nunca se abre una URL; el rechazo no guarda la observación en el historial; T07 valida `availability.state = listed` en la publicación de un particular (REQ §6 punto 1; DEC-242), que T03 no comprueba.
- **Depende de:** T02, T03, T04. **Estimación:** 6 h.
- **DoD:** común.

- [x] 7.1 Implementar la validación del paso 1 y verificar los 8 escenarios de B20 marcados con `@pytest.mark.scenario`

## 8. T08a — Validación y persistencia previas al cargador (cimientos)

- **Objetivo:** dejar listos los esquemas de entrada, la migración y el repositorio que usa el cargador, con las decisiones del issue #34 de validación y persistencia (DEC-273).
- **Capacidad:** `carga-y-validacion`. **Escenarios:** ninguno propio; los ejercitan B20 (T07) y B34 (T08b, T21).
- **Alcance:**
  - Montos con más de 2 decimales rechazados al leer en `entradas/contrato.py` y rangos de las capturas en `entradas/capturas.py`, con sus motivos (DEC-257; decisiones 2 y 2b).
  - Migración `0004`: `local_comparable.price_usd` a `numeric` sin escala, y se quita la excepción `_DERIVADAS` de T06 (DEC-258; decisión 3).
  - Repositorio, en memoria y en PostgreSQL: `buscar_publicacion` rechaza con `ValueError` una tienda vacía o solo espacios, y sin tienda se pasa `None` (decisión 16). Las lecturas por id (`version_configuracion`, `leer_producto`, `leer_observacion`, `leer_carga`, `leer_evaluacion`, `terminar_carga`, `observacion_por_clave`) verifican el tipo exacto (`int` sin `bool`, `UUID`, `str`) y dan `TypeError` (decisión 17).
  - `conexion.py`: `url_de_conexion` rechaza con `ErrorDeConexion`, sin la URL en el mensaje, las claves `password` y `passfile` en la query, sin distinguir mayúsculas (decisión 18).
  - `_checks.py` y `_columnas.py`: `NotImplementedError` al importar ante casts distintos de `::text[]`, identificadores que no son columnas de la tabla (y `TRUE`/`FALSE`) y `SmallInteger` (16 bits o `NotImplementedError`); en `_patron_are`, ante `[:`, `[.`, `[=`, `(?`, `***` y escapes alfabéticos, con los patrones validados al importar (decisión 19).
  - `entradas/contrato.py`: en la observación de un comercio, `pickupLocation` se descarta al leer; ni se valida ni se guarda (decisión 37).
- **Fuera de alcance:** el cargador, la clave de idempotencia y la URL canónica (T08b).
- **Construye (design.md):** CMP-05, CMP-06, CMP-19, CMP-20, CTR-01, CTR-04, TAB-09, RNF-5, RNF-4
- **Comportamientos esperados:** una prueba por regla: cada monto con más de 2 decimales y cada rango de CTR-04 con su motivo (`PRECIO INVÁLIDO` o `CAMPO OBLIGATORIO FALTANTE (<campo>)`); `0004` sube y baja en integración y `price_usd` guarda el mismo valor en memoria y en PostgreSQL; la batería de contrato con la tienda vacía y los tipos de id; `password` en la query rechazado; los `NotImplementedError` al importar; un comercio con una ciudad que no existe se acepta sin `pickup_location`.
- **Guía de implementación:** el rechazo del repositorio queda como última barrera de los decimales; los motivos solo llevan el código y el campo, nunca el valor (R-20).
- **Depende de:** T06, T07. **Estimación:** 6 h.
- **DoD:** común; evidencia de las pruebas de integración de `0004` (Jesús en Rocky o el job de CI de DEC-251).

- [x] 8.1 Implementar los decimales y rangos de entrada y el descarte de `pickupLocation` en un comercio, y verificar sus pruebas unitarias
- [x] 8.2 Escribir `0004`, endurecer el repositorio, la conexión y los `CHECK` de memoria, y verificar la batería de contrato en memoria y en integración

## 8b. T08b — Cargador de archivos JSON Lines y CSV con reporte (B34 b y c)

- **Objetivo:** un solo cargador que valida por `recordType`, rechaza por registro sin detener la carga y deja el reporte.
- **Capacidad:** `carga-y-validacion`. **Escenarios:** B34 (b), B34 (c).
- **Alcance:**
  - `entradas/cargador.py` (CTR-02, CTR-03, CTR-05); guardar en el repositorio; `oip config cargar` y `oip cargar` en la CLI (sin evaluar todavía: la evaluación la conecta T21).
  - Clave de idempotencia de una observación sin `idempotencyKey`, con `extractedAt` en UTC truncado al minuto y `storeCode` ausente como texto vacío (DEC-255; decisión 1).
  - URL canónica, y prefijo de ruta de PAR-09 comparado sobre la ruta normalizada en `entradas/validacion.py`, con una prueba de `..` y `%2e%2e` (DEC-256; decisiones 1b y 1b-bis).
  - El cargador pone `captured_at` = instante de la carga (reloj o `--instante`), con una prueba de reproducción (DEC-271; decisión 31).
  - Una prueba de que todo rechazo de una carga lleva su carga y su renglón (decisión 33).
  - El cargador pasa siempre `dia_de_carga` (instante de la carga en la zona de PAR-01) y un valor que el repositorio no puede guardar es rechazo de ese renglón sin detener la carga (DEC-274; puntos 8 y 9 del comentario 7069378959 del #34).
- **Fuera de alcance:** disparar evaluaciones (T21); el origen de un rechazo del Worker (parte A).
- **Construye (design.md):** CMP-08, CMP-22, CTR-02, CTR-03, CTR-05, CTR-07, RNF-5, RNF-4
- **Comportamientos esperados:** B34 (b) y B34 (c), con los motivos de `design.md` §6 (`CAMPO OBLIGATORIO FALTANTE (condition)` en B34 b); más las pruebas unitarias de §12 (archivo vacío, renglón que no es JSON, CSV sin tipo en el nombre, listas con `|`, duplicados contados en `duplicates`).
- **Guía de implementación:** JSON con `parse_float=Decimal`; `recordType` se quita antes de validar la observación; una transacción por registro; el reporte no guarda contenido; `citiesToRegister` con las ciudades de `CIUDAD NO CONFIGURADA`. Los esquemas de T03 tienen enteros y booleanos estrictos (DEC-238): el cargador convierte el texto de CSV (`"true"`/`"false"`, `"3"`) al tipo del campo antes de validar; un texto que no se convierte llega como está y el esquema lo rechaza. El cargador pasa a `leer_captura` la zona de `general.timezone` (DEC-240), siempre la zona ya validada de la configuración: una zona inválida es un error de configuración, no del registro (DEC-247).
- **Depende de:** T08a. **Estimación:** 7 h.
- **DoD:** común.

- [x] 8b.1 Implementar la lectura de JSON Lines y CSV con el despacho por `recordType`, la clave de idempotencia y la URL canónica, y verificar las pruebas unitarias de formato, de la clave y de la URL
- [x] 8b.2 Implementar el reporte de carga, `captured_at` y los comandos de la CLI, y verificar B34 (b) y B34 (c) con `RepositorioMemoria`

## 8c. T08c — Cierre de las entradas: observaciones de H2 (DEC-276 a DEC-280)

- **Objetivo:** cerrar los huecos de lectura que dejaron T08a y T08b, antes de que T21 conecte la evaluación.
- **Capacidad:** `carga-y-validacion`. **Escenarios:** ninguno propio; no cambia B20 ni B34.
- **Alcance:**
  - `entradas/capturas.py`: los cinco precios de las capturas que no son un número dan `PRECIO INVÁLIDO` (DEC-276).
  - `entradas/validacion.py`: `%2f`, `%5c` o `%25` en la ruta del enlace de un particular dan `DOMINIO NO AUTORIZADO` (DEC-277).
  - `cli.py`: `oip config cargar <archivo> [--instante ISO]`, con desfase obligatorio, fija `loaded_at` (DEC-278).
  - `entradas/_archivos.py` o `entradas/cargador.py`: una columna `recordType` en un CSV distinta del tipo del nombre, o vacía, da `TIPO DE REGISTRO DESCONOCIDO` en ese renglón (DEC-279).
  - Entrada de la observación: un `extractedAt` que no cabe en la zona de `general.timezone` da `CAMPO OBLIGATORIO FALTANTE (extractedAt)` al cargar, la carga sigue y deja su `RECHAZADA_VALIDACION` (DEC-280).
  - Docstring de `_patron_are` con la lectura de la decisión 19 (rechaza `(?:…)` y las formas escapadas como subcadena), sin cambiar su comportamiento.
- **Fuera de alcance:** la evaluación de una carga (T21); la regla de URL canónica por comercio (parte A).
- **Construye (design.md):** CMP-06, CMP-07, CMP-08, CMP-22, CTR-03, CTR-04, CTR-07
- **Comportamientos esperados:** una prueba por decisión: cada uno de los cinco precios con un valor que no es un número; `%2f`, `%2F`, `%5c` y `%25` en la ruta de un particular (y una ruta normal que sigue pasando); `config cargar --instante` con y sin desfase, y una carga con `--instante` anterior al registro que vuelve a encontrar la configuración; columna `recordType` igual, distinta y vacía; `extractedAt` = `0001-01-01T03:00:00Z` con `America/Tijuana`, por JSON Lines y por CSV, con la carga completa y su reporte.
- **Guía de implementación:** la zona llega por parámetro, como en T08b (DEC-240, DEC-247); los motivos solo llevan el código y el campo (R-20); las pruebas de T08a y T08b no se debilitan.
- **Depende de:** T08b. **Estimación:** 5 h.
- **DoD:** común.

- [x] 8c.1 Implementar DEC-276, DEC-277, DEC-279 y DEC-280 en la entrada y verificar sus pruebas unitarias
- [x] 8c.2 Implementar `--instante` en `oip config cargar` (DEC-278) y el docstring de `_patron_are`, y verificar sus pruebas

## 9. T09 — Precio habitual y episodio de liquidación (B30)

- **Objetivo:** el precio habitual con una observación por publicación y día y el episodio de liquidación de DEC-201, DEC-224 y DEC-226.
- **Capacidad:** `referencias-de-precio`. **Escenarios:** B30 (base), B30 (b), B30 (c), B30 (d), B30 (e).
- **Alcance:** en `evaluacion/referencias.py`: observación diaria, mediana sin el día evaluado (par = promedio, sin redondear), historial suficiente, baja, episodio (inicio, valor congelado, fin, límite); descuento real contra el valor que aplique (lo mínimo de `descuento.py` para la franja).
- **Fuera de alcance:** mercado hoy, Amazon y calidad (T10, T16).
- **Construye (design.md):** CMP-11, CMP-12, PAR-08, RNF-4
- **Comportamientos esperados:** los 5 escenarios de B30, leyendo `SOLO_REFERENCIA` y `MERCADO YA BARATO` como la franja (motivo) según `design.md` §12 (Pregunta 5); prueba unitaria de mediana par.
- **Guía de implementación:** el episodio se recalcula desde el historial de la publicación (design.md §10 punto 2); el registro guarda la referencia usada, su fuente (`historial_propio`) y, si hay episodio, su inicio y el valor congelado.
- **Depende de:** T04. **Estimación:** 8 h.
- **DoD:** común.

- [x] 9.1 Implementar la observación diaria, la mediana y el historial suficiente y verificar B30 (base) y la prueba de mediana par
- [x] 9.2 Implementar el episodio con su límite y su fin y verificar B30 (b) a B30 (e)

## 10. T10 — Descuento, franja, mercado hoy y calidad del precio (B6, B7)

- **Objetivo:** descuento anunciado y real con sus marcas, precio de mercado hoy y calidad del precio.
- **Capacidad:** `referencias-de-precio`. **Escenarios:** B6, B7.
- **Alcance:** `descuento.py` (CMP-12: franjas, `PRECIO ANTES INFLADO`, `DESCUENTO ANUNCIADO NO COMPROBADO`, calidad RN-012 con S-22 y S-28, y el uso del precio típico y del MSRP, este solo para mostrar) y, en `referencias.py` (CMP-11), el precio típico de la tienda, el MSRP y el precio de mercado hoy básico (48 h, disponible, sin la oferta evaluada). Corregido por la decisión 29 del issue #34: el precio típico y el MSRP están en `referencias.py`, como dice CMP-11.
- **Fuera de alcance:** comercio = cadena y su excepción (T16); Amazon sin oferta hoy (T16).
- **Construye (design.md):** CMP-11, CMP-12, PAR-10, RNF-4
- **Comportamientos esperados:** B6 y B7 (con el "Dado" completado como dice `design.md` §12).
- **Guía de implementación:** comparar porcentajes sin redondear; sin historial, la calidad no pasa de Precio competitivo; "comercios" para el mínimo de RN-012 = cadenas distintas de la evaluada.
- **Depende de:** T09. **Estimación:** 7 h.
- **DoD:** común.

- [x] 10.1 Implementar el descuento con sus marcas y el precio de mercado hoy y verificar B7
- [x] 10.2 Implementar la calidad del precio y verificar B6

## 11. T11 — Evaluación por canal de punta a punta (B1)

- **Objetivo:** la primera evaluación completa: confianza, costo de compra, canal Amazon, venta local, rentabilidad, nivel, elección y nivel del aviso.
- **Capacidad:** `canales-y-margen`. **Escenarios:** B1.
- **Alcance:** confianza RN-007 en `identificacion.py`; `canales.py` (costo de compra con impuesto, estado del canal, Amazon: ranking, demanda, comisión, envío, empaque; local: precio RN-016, demanda RN-017, entrega); `rentabilidad.py` (márgenes, devoluciones, castigo, nivel, `nivel_calculado`, tope, unidades, días, rendimiento); `eleccion.py` (RN-018 y S-33).
- **Fuera de alcance:** las variantes de los demás escenarios de canales (T12 a T15).
- **Construye (design.md):** CMP-10, CMP-13, CMP-14, CMP-15, PAR-06, PAR-07, PAR-11, PAR-12, PAR-13, RNF-9, RNF-4
- **Comportamientos esperados:** B1; prueba unitaria de que todo cálculo de Amazon lleva `MARGEN ESTIMADO` y `EMPAQUE POR CONFIRMAR` (RNF-9); concurrencia cerrado / por revisar (S-31).
- **Guía de implementación:** nivel antes que unidades (el tope depende del nivel); cada monto de la lista cerrada se redondea una vez con `dinero.redondear`; los montos combinados usan los ya redondeados (`design.md` §8).
- **Depende de:** T10. **Estimación:** 8 h.
- **DoD:** común.

- [x] 11.1 Implementar la confianza, el costo de compra y el canal Amazon y verificar las cuentas de Amazon de B1 en pruebas unitarias
- [x] 11.2 Implementar la venta local, la rentabilidad, la elección y el nivel del aviso y verificar B1 completo y RNF-9

## 12. T12 — Venta local con estimado y techo, castigo, peso y comisión (B2 base, B15, B16, B17)

- **Objetivo:** variantes sobre B2: estimado de Jesús con techo de comparables, castigo sin mínimo, peso desconocido y categoría sin comisión.
- **Capacidad:** `canales-y-margen`. **Escenarios:** B2 (base), B15, B16, B17.
- **Alcance:** techo con comparables locales; castigo del 10% sin mínimo de 60 días (S-05); envío y empaque sin peso con `ESTIMADO (peso)` (S-06); `COMISIÓN DESCONOCIDA`.
- **Fuera de alcance:** más de 6 kg (T14).
- **Construye (design.md):** CMP-13, CMP-14, PAR-06, PAR-12, RNF-4
- **Comportamientos esperados:** B2 (base), B15, B16, B17.
- **Guía de implementación:** los comparables cuentan solo del mismo producto y estado y de la zona de venta local (PAR-09).
- **Depende de:** T11, T24. **Estimación:** 6 h.
- **DoD:** común.

- [x] 12.1 Implementar el techo local, el castigo sin mínimo, el envío sin peso y la comisión desconocida y verificar B2 (base), B15, B16 y B17

## 13. T13 — Restricción, competencia más barata, confianza baja y sin rotación (B4, B9 base, B21, B25)

- **Objetivo:** causas de cierre de Amazon, la baja de nivel por competencia y el nivel del aviso cuando gana otro canal.
- **Capacidad:** `canales-y-margen`. **Escenarios:** B4, B9 (base), B21, B25.
- **Alcance:** restricción por categoría, marca y producto (S-09), `MATERIAL PELIGROSO` (S-07), temporada de juguetes (S-10); `COMPETENCIA MÁS BARATA`; confianza Baja sin nivel con `nivel_calculado`; `SIN ROTACIÓN` (S-08).
- **Fuera de alcance:** el disparo de la reevaluación (T22). El último punto de B9 (base) se verifica como la evaluación de la oferta de B1 con Target a $99 y nivel del aviso Muy recomendable; "no se repite" es de la parte C (C5).
- **Construye (design.md):** CMP-13, CMP-14, CMP-15, PAR-05, PAR-13, RNF-4
- **Comportamientos esperados:** B4, B9 (base), B21, B25; prueba unitaria del empate de nivel del aviso (`design.md` §10 punto 6).
- **Guía de implementación:** la baja por competencia aplica solo en Amazon; `nivel_calculado` solo en canales disponibles o por revisar (DEC-224 a).
- **Depende de:** T11, T24, T25. **Estimación:** 6 h.
- **DoD:** común.

- [x] 13.1 Implementar restricciones, competencia más barata, confianza baja y sin rotación y verificar B4, B9 (base), B21 y B25

## 14. T14 — Ranking, demanda, unidades y más de 6 kg (B10 a y b, B12, B13, B26 a y b)

- **Objetivo:** el ranking de DEC-206, la demanda desconocida con Amazon por revisar, las unidades sin ventas al mes, la demanda a la baja y el envío de más de 6 kg.
- **Capacidad:** `canales-y-margen`. **Escenarios:** B10 (a), B10 (b), B12, B13, B26 (a), B26 (b).
- **Alcance:** promedio de 1 a 7 días; canal por revisar con margen y `nivel_calculado` informativo (S-30); máximo 2 unidades con `ESTIMADO (unidades)`; `DEMANDA A LA BAJA`; cotización capturada y `ENVÍO POR COTIZAR`; desempate por rendimiento.
- **Fuera de alcance:** el motivo `DEMANDA DESCONOCIDA` sin otro canal con nivel (B11, T19).
- **Construye (design.md):** CMP-13, CMP-14, CMP-15, PAR-06, PAR-11, RNF-4
- **Comportamientos esperados:** B10 (a), B10 (b), B12, B13, B26 (a), B26 (b).
- **Guía de implementación:** el mismo ranking sirve para umbral, días y tope; ventana del ranking según `design.md` §10 punto 3.
- **Depende de:** T11, T24. **Estimación:** 7 h.
- **DoD:** común.

- [x] 14.1 Implementar el ranking y la demanda desconocida y verificar B10 (a) y B10 (b)
- [x] 14.2 Implementar unidades sin ventas, demanda a la baja y más de 6 kg y verificar B12, B13, B26 (a) y B26 (b)

## 15. T15 — Sin precio de venta en Amazon y redondeo una vez por fórmula (B28 a y b, B33)

- **Objetivo:** cerrar Amazon sin precio de venta (DEC-197) y probar el redondeo de DEC-207 y DEC-222 en la venta local.
- **Capacidad:** `canales-y-margen`. **Escenarios:** B28 (a), B28 (b), B33.
- **Alcance:** `SIN PRECIO DE VENTA EN AMAZON` con prevalencia sobre `DEMANDA DESCONOCIDA`; sin margen de Amazon; precio local redondeado una sola vez.
- **Fuera de alcance:** Amazon sin oferta hoy con precio habitual (T16).
- **Construye (design.md):** CMP-13, CMP-02, RNF-5, RNF-4
- **Comportamientos esperados:** B28 (a), B28 (b), B33.
- **Guía de implementación:** sin precio de venta no hay margen de Amazon, ni informativo; la venta local se calcula con la fórmula completa y un solo `redondear`.
- **Depende de:** T11, T24. **Estimación:** 5 h.
- **DoD:** común.

- [x] 15.1 Implementar el cierre sin precio de venta en Amazon y verificar B28 (a), B28 (b) y B33

## 16. T16 — Amazon sin oferta hoy y comercio = cadena (B14, B32)

- **Objetivo:** el precio de venta esperado con el habitual de Amazon (S-02) y la regla de comercio = cadena con su excepción (DEC-216).
- **Capacidad:** `referencias-de-precio`. **Escenarios:** B14, B32.
- **Alcance:** en `referencias.py`: oferta nueva hoy (`design.md` §10 punto 3), `SIN OFERTA HOY`, precio habitual de Amazon; exclusión de la misma cadena y su excepción en liquidación en sucursal, para el mercado hoy y para el mínimo de 2 comercios de RN-012.
- **Fuera de alcance:** —.
- **Construye (design.md):** CMP-11, CMP-12, PAR-02, PAR-08, RNF-4
- **Comportamientos esperados:** B14, B32.
- **Guía de implementación:** la cadena sale de PAR-02; S-28 en la calidad de B14.
- **Depende de:** T11, T24, T25. **Estimación:** 5 h.
- **DoD:** común.

- [x] 16.1 Implementar el precio de venta sin oferta hoy y la regla de cadena y verificar B14 y B32

## 17. T17 — Impuesto por ubicación y valores por categoría (B27, B31)

- **Objetivo:** probar la lectura de las tablas de impuestos y de categorías de la configuración en la evaluación.
- **Capacidad:** `configuracion`. **Escenarios:** B27, B31.
- **Alcance:** impuesto por `taxLocation` con respaldo de 7.75% (DEC-220); comisión con umbral y por tramos (DEC-217); tasa asignada con `ESTIMADO (devolución)` (S-27), `TASA DE DEVOLUCIÓN DESCONOCIDA`; sin umbral de demanda → por revisar (DEC-225).
- **Fuera de alcance:** —.
- **Construye (design.md):** CMP-13, PAR-04, PAR-07, RNF-4
- **Comportamientos esperados:** B27 (la categoría sin tasa la elige el fixture de la tabla de §5, pregunta 2 de `proposal.md`), B31; prueba unitaria de comisiones `total_threshold` y `tiers` con los ejemplos de REQ §5.
- **Guía de implementación:** la tasa de respaldo y las tasas por ubicación salen solo de PAR-07.
- **Depende de:** T11. **Estimación:** 5 h.
- **DoD:** común.

- [x] 17.1 Completar impuestos y valores por categoría y verificar B27, B31 y las pruebas de comisiones

## 18. T18 — Descartadas: mercado ya barato, sin canal y margen negativo (B3, B22, B23, B29)

- **Objetivo:** los caminos a `DESCARTADA` con el margen ajustado calculado aunque no haya descuento real (DEC-198).
- **Capacidad:** `resultado-y-reevaluacion`. **Escenarios:** B3, B22, B23, B29.
- **Alcance:** motivos `MERCADO YA BARATO`, `SIN CANAL DISPONIBLE`, `MARGEN NEGATIVO`; demanda local baja cierra el canal local; todos los motivos guardados. Con `SIN CANAL DISPONIBLE`, las cuatro invariantes del registro por estado del canal (decisión 14 del issue #34; REQ §3.2.1, §3.2.2 y DEC-224 a): un canal cerrado sin `nivel` ni `nivel_calculado`; `NIVEL_ASIGNADO` con al menos un canal disponible con nivel; `SIN_NIVEL` con al menos un canal disponible.
- **Fuera de alcance:** usados y particulares (T20).
- **Construye (design.md):** CMP-16, CMP-14, RNF-4
- **Comportamientos esperados:** B3, B22, B23, B29.
- **Guía de implementación:** `MARGEN NEGATIVO` solo mira canales disponibles y exige que no haya canal por revisar; un canal por revisar no entra.
- **Depende de:** T11, T24, T25. **Estimación:** 6 h.
- **DoD:** común.

- [x] 18.1 Implementar los motivos de descarte y verificar B3, B22, B23 y B29

## 19. T19 — Revisión manual y evitar siempre (B5, B8, B11, B19)

- **Objetivo:** motivos de revisión manual con `nivel_calculado` y el descarte por la lista "evitar siempre".
- **Capacidad:** `resultado-y-reevaluacion`. **Escenarios:** B5, B8, B11, B19.
- **Alcance:** en `identificacion.py`: coincidencia no confirmada (RN-013), vendedor externo o desconocido, riesgo de procedencia por categoría o marca (PAR-05, S-21), evitar siempre; `DEMANDA DESCONOCIDA` sin otro canal con nivel, incluido el caso de B27 con Amazon por revisar y venta local cerrada (DEC-294).
- **Fuera de alcance:** particular y usados (T20).
- **Construye (design.md):** CMP-10, CMP-16, PAR-05, RNF-4
- **Comportamientos esperados:** B5, B8, B11, B19; consola de B27 (sin umbral de demanda) con la venta local cerrada → `REVISION_MANUAL` con `DEMANDA DESCONOCIDA` (DEC-294); B19 por `oip cargar` con la marca en `avoid_always` (DEC-290).
- **Guía de implementación:** la coincidencia sale de la evidencia de la observación evaluada (`design.md` §10 punto 7); B8: vendedor externo sin confirmar da calidad Descuento cuestionable.
- **Depende de:** T11, T26. **Estimación:** 6 h.
- **DoD:** común.

- [x] 19.1 Implementar los motivos de revisión manual y evitar siempre y verificar B5, B8, B11 y B19

## 20. T20 — Compra a particular y usados (B18, B24 a, b y c)

- **Objetivo:** el particular con inspección y el usado con o sin valor de referencia (RN-014, S-31).
- **Capacidad:** `resultado-y-reevaluacion`. **Escenarios:** B18, B24 (a), B24 (b), B24 (c).
- **Alcance:** valor de referencia de usados (3 comparables, 85% de pedidos o mediana de ventas); recogida por ciudad (PAR-09) sin impuesto (S-14); Amazon cerrado por producto no nuevo (S-12); venta local por revisar sin valor de referencia y su prevalencia de cerrado; calidad "no aplica"; motivos `PARTICULAR`, `RIESGO DE PROCEDENCIA`, `SIN REFERENCIA DE USADOS`.
- **Fuera de alcance:** la carga del archivo de B34 (a) (T21).
- **Construye (design.md):** CMP-10, CMP-11, CMP-12, CMP-13, PAR-09, PAR-12, RNF-4
- **Comportamientos esperados:** B18, B24 (a), B24 (b), B24 (c).
- **Guía de implementación:** el usado usa el valor de referencia en lugar del precio habitual; con estimado de Jesús, margen informativo con el techo de los comparables que haya. En un usado, `references.precio_habitual` y su fuente quedan vacíos, con su prueba (DEC-263).
- **Depende de:** T11. **Estimación:** 8 h.
- **DoD:** común.

- [x] 20.1 Implementar el valor de referencia de usados y el canal local por revisar y verificar B24 (a), B24 (b) y B24 (c)
- [x] 20.2 Implementar la compra a particular con recogida y verificar B18

## 21. T21 — Carga que dispara la evaluación, registro guardado y reproducible (B34 a)

- **Objetivo:** cerrar el flujo de `design.md` §2: la carga evalúa cada observación nueva de un origen de compra, guarda el registro y lo puede recalcular.
- **Capacidad:** `carga-y-validacion`. **Escenarios:** B34 (a).
- **Alcance:** `persistencia/ensamblador.py` (contexto "a un instante", guardar TAB-10/TAB-11 con `config_version_id` y versiones de RN); conexión cargador → ensamblador; `oip evaluacion recalcular`; prueba de tiempo de RNF-1.
- **Fuera de alcance:** reevaluación (T22).
- **Construye (design.md):** CMP-21, CMP-08, CMP-22, RNF-1, RNF-2, RNF-3, RNF-4
- **Comportamientos esperados:** B34 (a) (con `CAMPO OBLIGATORIO FALTANTE (exchangeRate)` y la observación evaluada con el resultado de B18); recalcular cada evaluación guardada da el mismo registro (RNF-3); cambiar un parámetro y cargar la configuración cambia el resultado de una evaluación nueva y la anterior conserva su versión (RNF-2); evaluar con el historial sintético de `design.md` §11 tarda < 2 s (RNF-1), en memoria y en integración.
- **Guía de implementación:** las evaluaciones van después de cargar todo el archivo, en orden; la ficha de Amazon no se evalúa como oferta; `observations_used` lista cada observación del contexto con su fecha. Prueba del borde de los 90 días del contexto: una cadena de episodios que empezó antes no se ve y el recálculo da el mismo registro (DEC-264). El contexto toma las capturas con `captured_at` ≤ instante (DEC-271).
- **Depende de:** T08b, T08c, T20. **Estimación:** 8 h.
- **DoD:** común; evidencia de las pruebas de integración en local.

- [x] 21.1 Implementar el ensamblador y guardar el registro y verificar B34 (a) con `RepositorioMemoria`
- [x] 21.2 Implementar `oip evaluacion recalcular` y las pruebas de RNF-1, RNF-2 y RNF-3 y verificarlas en CI y en integración

## 22. T22 — Reevaluación de oportunidades abiertas (B2 b, B9 b)

- **Objetivo:** reevaluar las oportunidades abiertas cuando cambia una referencia de precio y marcar "ya no recomendado" (§3.2.5).
- **Capacidad:** `resultado-y-reevaluacion`. **Escenarios:** B2 (b), B9 (b).
- **Alcance:** `evaluacion/reevaluacion.py` (referencias cambiadas, oportunidades a reevaluar, `no_longer_recommended`); su uso desde el ensamblador; vista `open_opportunity`.
- **Fuera de alcance:** el resumen y el tablero (parte C).
- **Construye (design.md):** CMP-18, CMP-21, TAB-12, RNF-4
- **Comportamientos esperados:** B2 (b), B9 (b); prueba unitaria de que una observación del mismo día no cambia el habitual (excluye el día evaluado).
- **Guía de implementación:** `design.md` §10 punto 5 y Pendiente 6; la reevaluación guarda la evaluación anterior y las referencias que cambiaron. La oferta se toma exacta del `input_snapshot` de la evaluación anterior, con una prueba de que una marca restringida reevaluada da el mismo resultado (DEC-265); el mercado hoy usa el orden del filtro de DEC-261 (T25).
- **Depende de:** T21, T12, T13. **Estimación:** 7 h.
- **DoD:** común.

- [x] 22.1 Implementar la detección de referencias cambiadas y la reevaluación y verificar B2 (b) y B9 (b)

## 23. T23 — Despliegue en Rocky y PoC de las migraciones (operación)

- **Objetivo:** dejar la parte B corriendo en Rocky con Podman y probar las migraciones de TimescaleDB antes de producción (DEC-179, DEC-182).
- **Capacidad:** operación. **Escenarios:** ninguno; prueba de host (la hace Jesús con el runbook).
- **Alcance:** `deploy/`: `Containerfile` del Core, Quadlets de `oip-db` y del contenedor de migraciones, `podman secret` de la contraseña, volumen de `config/` montado, sección del runbook (DEC-183) con la tabla de contenedores y puertos en `127.0.0.1` (DEC-178).
- **Fuera de alcance:** servicio HTTP, Metabase y Telegram (parte C).
- **Construye (design.md):** CMP-23, RNF-8, RNF-10
- **Comportamientos esperados** (design.md Migration Plan): respaldo, `upgrade` de `0001` y `0002`, `downgrade` y `upgrade` otra vez; `oip config cargar` y `oip cargar` de un archivo sintético en el contenedor; las pruebas de integración pasan contra la base de Rocky; ningún secreto en la imagen ni en los logs.
- **Guía de implementación:** contenedor de migraciones de una sola ejecución antes del servicio; etiqueta `:rollback-<fecha>-<hora>` (DEC-301, DEC-329); ningún puerto fuera de `127.0.0.1`. Notas del runbook (decisión 32 del issue #34): no subir `psycopg` a DEBUG en producción; no bajar `0003` con rechazos guardados; esperar a la base con `pg_isready -h 127.0.0.1`. Código: `0003` se niega a bajar con rechazos guardados, como `0002` (se edita por DEC-272, antes de aplicarla en una base que no sea desechable), con prueba de integración en Rocky; el arranque fija el logger `psycopg` en WARNING de forma explícita.
- **Depende de:** T21, T22. **Estimación:** 6 h.
- **DoD:** común; evidencia de Jesús en el PR (salidas de los comandos en Rocky). No se archiva el cambio sin esta prueba (DEC-182).

- [x] 23.1 Escribir el `Containerfile`, los Quadlets y la sección del runbook y verificar que la imagen construye sin secretos
- [x] 23.2 Correr en Rocky el respaldo, las migraciones y una carga, y verificar la evidencia en el PR

## 24. T24 — Endurecimiento de los tipos de T04 (cimientos)

- **Objetivo:** cerrar las observaciones del issue #34 sobre los tipos del dominio, la configuración y los fixtures antes de las variantes de canales (DEC-273).
- **Capacidad:** cimientos. **Escenarios:** ninguno propio; lo ejercitan T12 a T22.
- **Alcance** (decisiones del issue #34):
  - 12: `RegistroEvaluacion` y `Referencias` rechazan con `ValueError` texto vacío o solo espacios en `motivo_rechazo`, `marcas` y `fuente_precio_habitual`.
  - 13: un `RegistroEvaluacion` con entrada exige `id`, `evaluado_en`, versiones de RN, evaluación anterior, referencias cambiadas y carga iguales a los de la entrada.
  - 15: `EvaluacionCanal` y `RegistroEvaluacion` validan cada marca contra el catálogo, con el catálogo cerrado nuevo del dato de `ESTIMADO (<dato>)` (DEC-266).
  - 20: `_ENTERO_DECIMAL` y `_ZONA_IANA` de `configuracion.py` usan `fullmatch`, con una prueba de un entero con salto de línea final rechazado.
  - 23: `EvaluacionCanal` rechaza con `ValueError` causas fuera del orden del catálogo (DEC-269).
  - 24: el docstring de `CanalEvaluado` dice que en venta local `costo_venta` = entrega + otros (sin prueba nueva).
  - 28: sucursales sintéticas por cadena (`tp-cv` y una de una segunda cadena sintética) en `tests/config_tienda_prueba.py`, para usar desde T12; los fixtures viejos no se reescriben.
  - 34: al construir, las tuplas dentro de un valor `Any` (`evidence`) se convierten en listas, con una prueba de ida y vuelta del `input_snapshot`.
  - 36: renombrar `test_el_particular_conserva_content_mientras_se_resuelve_rn_013` y `test_dec236_content_del_particular_se_conserva_pendiente_de_jesus` (sin "pendiente") y citar DEC-245 en sus docstrings; las aserciones no cambian.
- **Fuera de alcance:** las invariantes por estado del canal (T18); emitir marcas nuevas.
- **Construye (design.md):** CMP-04, CMP-09, CMP-17, CTR-06, RNF-3
- **Comportamientos esperados:** una prueba por punto (salvo el 24); la suite completa sigue en verde.
- **Guía de implementación:** si choca con T08a en los fixtures o en `configuracion.py`, la sesión de orquestación simula el merge y da el orden (DEC-253).
- **Depende de:** T11. **Estimación:** 6 h.
- **DoD:** común.

- [x] 24.1 Implementar las validaciones de los tipos del dominio (12, 13, 15, 23, 34) y verificar sus pruebas unitarias
- [x] 24.2 Aplicar `fullmatch`, las sucursales sintéticas, el docstring y los nombres de las pruebas (20, 24, 28, 36) y verificar la suite completa

## 25. T25 — Mercado hoy y calidad sin datos: ajustes (decisiones 6 y 10)

- **Objetivo:** fijar el orden del filtro del mercado hoy y la calidad con precio antes inflado sin datos, antes de las tareas que los usan.
- **Capacidad:** `referencias-de-precio`. **Escenarios:** ninguno nuevo; los ejercitan B6, B7, B9, B14, B32 y B3.
- **Alcance:** en `referencias.py`, de cada publicación primero la observación más reciente dentro de las 48 h y después el filtro de nueva, vendida por el comercio y disponible (DEC-261), para el mercado hoy, la competencia más barata y la reevaluación, con el ajuste de la prueba del developer de T10; en `descuento.py`, la marca `PRECIO ANTES INFLADO` se revisa antes de la salida "sin datos" y da Descuento cuestionable (RN-012 §3, "sin importar los números"; decisión 10 del issue #34).
- **Fuera de alcance:** comercio = cadena y su excepción (T16).
- **Construye (design.md):** CMP-11, CMP-12, RNF-4
- **Comportamientos esperados:** un agotado reciente saca a la publicación del mercado hoy; `PRECIO ANTES INFLADO` sin habitual ni mercado hoy da Descuento cuestionable; B6 y B7 siguen en verde.
- **Guía de implementación:** `design.md` §10 punto 4.
- **Depende de:** T11. **Estimación:** 4 h.
- **DoD:** común.

- [x] 25.1 Implementar el orden del filtro del mercado hoy y la calidad con precio antes inflado sin datos, y verificar sus pruebas unitarias

## 26. T26 — Oferta completa en la carga (DEC-290)

- **Objetivo:** que la evaluación de una carga, las pendientes de DEC-284 y la reevaluación vean la marca, el modelo y el GTIN de la oferta, para aplicar las listas de PAR-05 por marca o producto.
- **Capacidad:** `carga-y-validacion`. **Escenarios:** ninguno propio; B4 y los cierres por lista (S-07, S-09, S-21) quedan probados de punta a punta por `oip cargar`.
- **Alcance:** al leer una observación del repositorio para evaluarla (`leer_observacion` en memoria y en PostgreSQL, o el ensamblador), completar `brand`, `model` y `gtin` desde el producto (TAB-03 y sus identificadores). Sin migración.
- **Fuera de alcance:** guardar `content` (sigue sin columna); la lista "evitar siempre" (T19).
- **Construye (design.md):** CMP-21, CMP-04 (lectura), CTR-06, RNF-3
- **Comportamientos esperados:** B1 cargado por archivo con la marca o el producto (GTIN, o marca y modelo) en `amazon_restricted_brands` / `amazon_restricted_products` cierra Amazon con `NO VENDIBLE EN AMAZON (POR AHORA)`; con `hazmat_brands`, `MATERIAL PELIGROSO`; con `provenance_risk_brands`, `RIESGO DE PROCEDENCIA`; lo mismo para una pendiente de DEC-284 y para su reevaluación; el `input_snapshot` lleva la marca, el modelo y el GTIN; `recalcular` coincide. Se quitan los `xfail` de `tests/test_t22_tester.py::test_lectura_1_*` sin cambiar sus aserciones. Integración contra PostgreSQL para Rocky.
- **Guía de implementación:** la marca y el modelo salen del producto, no de la publicación; un producto sin GTIN deja `gtin` vacío (vacío = ausente).
- **Depende de:** T22. **Estimación:** 3 h.
- **DoD:** común.

- [x] 26.1 Completar la oferta desde el producto al leerla y verificar los cierres por lista por `oip cargar`, DEC-284 y la reevaluación

## 27. T27 — Oportunidad abierta y reevaluación: orden y disparo (DEC-291)

- **Objetivo:** que la oportunidad abierta sea la de la observación más reciente de cada publicación, que una reevaluación gane siempre a su anterior y que las pendientes de DEC-284 disparen su reevaluación.
- **Capacidad:** `resultado-y-reevaluacion`. **Escenarios:** B2 (b), B9 (b) (regresión, con los IDs de la matriz).
- **Alcance:** vista `open_opportunity` (TAB-12) con migración nueva: orden por `observed_at` de la oferta y después `evaluated_at`, y la reevaluación por encima de su anterior (`previous_evaluation_id`); lo mismo en `RepositorioMemoria`; en `reevaluar_carga`, pasar las pendientes de DEC-284 por la detección de referencias cambiadas; `scenario("B2 (b)")` y `scenario("B9 (b)")` en las pruebas de T22.
- **Fuera de alcance:** el índice para el volumen de la parte A; el resumen y el tablero (parte C).
- **Construye (design.md):** TAB-12, CMP-18, CMP-21, RNF-4
- **Comportamientos esperados:** una observación vieja de la publicación evaluada después (por DEC-284 o en un archivo posterior) no cierra la oportunidad; dos cargas con el mismo `--instante` dejan siempre la reevaluación como la más reciente (prueba repetida); una pendiente que cambia una referencia dispara la reevaluación con "ya no recomendado" cuando aplica; la migración sube y baja. Se quitan los `xfail` que fijó `oip-tester` en T22 para estos casos, si los hay, sin cambiar sus aserciones.
- **Guía de implementación:** `design.md` TAB-12 y §10 punto 5 se actualizan citando DEC-291.
- **Depende de:** T22. **Estimación:** 4 h.
- **DoD:** común.

- [x] 27.1 Ajustar TAB-12 y la reevaluación de pendientes y verificar los tres casos de DEC-291 y la migración

## 28. T28 — Entradas, CLI y regla de cadena (DEC-288, DEC-292, DEC-293)

- **Objetivo:** cerrar los huecos de entrada y de la regla de cadena que dejaron T08c, T16 y T17.
- **Capacidad:** `carga-y-validacion` y `referencias-de-precio`. **Escenarios:** ninguno propio; B14, B31 y B32 siguen en verde.
- **Alcance:**
  - `cli.py`: `oip config cargar --instante` con una versión ya registrada con otro `loaded_at` avisa, sale con código distinto de 0 e incluye `loadedAt` en la salida (DEC-288); `design.md` CTR-07 dice que `--instante` solo fija `loaded_at` en una base donde la versión no esté.
  - Entrada de la ficha de Amazon: `buyBoxPrice` ≤ 0 da `PRECIO INVÁLIDO` (DEC-292 punto 1).
  - Reporte de carga (CTR-05): aviso cuando un `taxLocation` viene y no está en PAR-07 (DEC-292 punto 2).
  - `referencias.py`: en la excepción de liquidación en sucursal, la publicación en línea de la misma cadena cuenta solo si no está en liquidación (DEC-293).
- **Fuera de alcance:** mover `loaded_at` hacia atrás (DEC-288 lo descarta).
- **Construye (design.md):** CTR-02, CTR-05, CTR-07, CMP-11, CMP-22
- **Comportamientos esperados:** una prueba por punto: `config cargar --instante` sobre una versión ya registrada (con y sin el mismo `loaded_at`); `buyBoxPrice` en 0.00 y negativo por JSON Lines y CSV; `taxLocation` desconocido con aviso y con el impuesto de respaldo; liquidación en línea de la misma cadena que no cuenta y precio normal en línea que sí.
- **Guía de implementación:** los motivos solo llevan el código y el campo (R-20); las pruebas de T08c, T16 y T17 no se debilitan.
- **Depende de:** T16, T17, T08c. **Estimación:** 3 h.
- **DoD:** común.

- [x] 28.1 Implementar DEC-288, DEC-292 y DEC-293 y verificar sus pruebas

## 29. T29 — Runbook, vuelta atrás y `.gitattributes` (DEC-299 a DEC-301, DEC-312)

- **Objetivo:** que el runbook de Rocky se detenga al primer fallo, que la vuelta atrás de la configuración funcione y que la evidencia del despliegue no pueda salir vacía.
- **Capacidad:** operación. **Escenarios:** ninguno; prueba de host (la hace Jesús con el runbook).
- **Alcance:**
  - DEC-299: `design.md` (Migration Plan, punto 3) y runbook §1.10 dicen que para volver a una configuración anterior se carga su contenido con un `version` nuevo; recargar el YAML viejo no lo reactiva (DEC-288, CTR-07).
  - DEC-300: en `restaurar`, `|| return 1` en `createdb` y en el `psql` previo; la vuelta atrás comprueba que `dropdb` terminó bien antes de llamar a `restaurar`.
  - DEC-301: evidencia de §1.11 con número de líneas > 0; `PGPASSFILE` temporal 0600 en `$XDG_RUNTIME_DIR` en lugar de `PGPASSWORD`; PoC de migraciones antes de la primera migración (o en una base vacía); etiqueta `:rollback-%Y%m%d-%H%M` (o comprobar que no exista); restauración del respaldo en una base desechable como evidencia; conteo por cada tabla de `oip.persistencia.tablas.metadata`; `echo "pg_restore: $?"` dentro de `restaurar`; `python3 --version` ≥ 3.12 en Rocky 10.2 (sin instalar `python3.12` aparte) y "Rocky 10.2" donde diga otra versión.
  - DEC-312: `.gitattributes` con `*.container text eol=lf` y `*.sh text eol=lf`.
- **Fuera de alcance:** `Requisite=` para `oip-api` (parte C, DEC-302); cambios de código del Core.
- **Construye (design.md):** CMP-23, RNF-8, RNF-10
- **Comportamientos esperados:** las pruebas de `tests/test_t23_despliegue.py` y `tests/test_t23_tester.py` cubren lo que se pueda revisar sin host (texto del runbook, `.gitattributes`, `|| return 1`); Jesús corre en Rocky la restauración en una base desechable y la vuelta atrás de la configuración, con evidencia en el PR.
- **Guía de implementación:** los bloques de comandos empiezan con `cd` al clon del repo; no usar la plantilla `{{.HostIp}}` de podman.
- **Depende de:** T23, T28. **Estimación:** 3 h.
- **DoD:** común; evidencia de Jesús en el PR.

- [x] 29.1 Corregir el runbook, `design.md` y `deploy/` (DEC-299 a DEC-301) y agregar `.gitattributes` (DEC-312), y verificar sus pruebas
- [x] 29.2 Correr en Rocky la restauración en una base desechable y la vuelta atrás de la configuración, y verificar la evidencia en el PR

## 30. T30 — Montos y códigos del reporte de carga (DEC-303, DEC-304)

- **Objetivo:** que `validar` y `cargar` lean igual los montos, que un desborde no tumbe la carga sin reporte y que el reporte no devuelva texto libre.
- **Capacidad:** `carga-y-validacion`. **Escenarios:** ninguno propio; B34 (a), (b) y (c) siguen en verde.
- **Alcance:**
  - DEC-304 (ceros finales): `_numeric` de `persistencia/repositorios/_columnas.py` normaliza el exponente cuando el valor tiene a lo más 2 decimales significativos (`1.230` → `1.23`, `10.000` → `10.00`), igual que `validar` (DEC-257).
  - DEC-304 (desborde): un monto cuyo `purchase_cost` (precio más impuesto) no cabe en `numeric(12,2)` se rechaza de forma controlada en el renglón, con su motivo en el reporte CTR-05, en vez de un `ValueError` sin control; el tope se documenta en CTR-02.
  - DEC-303: `taxLocation` y `citiesToRegister` se exponen en el reporte solo si cumplen `^[a-z0-9]+([_-][a-z0-9]+)*$` y miden a lo más 64 caracteres; si no, el aviso dice el renglón sin el código.
- **Fuera de alcance:** cambiar el contrato de ingesta 3.1.
- **Construye (design.md):** CMP-02, CMP-08, CMP-20, CTR-02, CTR-05
- **Comportamientos esperados:** una prueba por punto: `1.230` y `10.000` pasan `validar` y `cargar` (JSON Lines y CSV); `price.current = 9999999999.99` con impuesto da rechazo controlado y la carga deja su reporte; `taxLocation` válido aparece en el aviso y uno con espacios, mayúsculas o largo de más avisa sin el código. Integración contra PostgreSQL para Rocky.
- **Guía de implementación:** los motivos solo llevan el código y el campo (R-20); las pruebas de T08b, T21 y T28 no se debilitan.
- **Depende de:** T28. **Estimación:** 3 h.
- **DoD:** común.

- [x] 30.1 Normalizar el exponente, controlar el desborde y filtrar los códigos del reporte, y verificar sus pruebas

## 31. T31 — `canal_elegido` y `nivel` coherentes con el estado (DEC-306, DEC-309)

- **Objetivo:** que un registro descartado o en revisión manual no guarde canal elegido y que un canal por revisar no guarde nivel.
- **Capacidad:** `resultado-y-reevaluacion` y `canales-y-margen`. **Escenarios:** B19 (regresión); los demás siguen en verde.
- **Alcance:**
  - DEC-306: el motor deja `canal_elegido` en nulo fuera de `NIVEL_ASIGNADO` y `SIN_NIVEL`, y `RegistroEvaluacion` lo exige como invariante (`ValueError`).
  - DEC-309: `EvaluacionCanal` rechaza con `ValueError` un canal `POR_REVISAR` con `nivel` no nulo; se ajustan `test_precedencia.py`, `test_t18_descartadas.py` y `test_t18_tester.py`.
  - `docs/diseno/mapa-de-pantallas.md` y `docs/diseno/api-de-lectura.md`: el Detalle de una descartada o en revisión manual no muestra canal elegido.
- **Fuera de alcance:** la UI (parte C); reescribir registros ya guardados (un `input_snapshot` viejo se sigue leyendo).
- **Construye (design.md):** CMP-09, CMP-15, CMP-17, CTR-06
- **Comportamientos esperados:** B19 queda `DESCARTADA · EVITAR` con `canal_elegido` nulo; un `RegistroEvaluacion` `DESCARTADA` o `REVISION_MANUAL` con canal elegido da `ValueError`; un canal `POR_REVISAR` con nivel da `ValueError`; `recalcular` de un registro viejo con canal elegido en una descartada sigue funcionando (se documenta si difiere).
- **Guía de implementación:** `design.md` §10.6 cita DEC-306; las pruebas ajustadas cambian solo el dato inválido, no lo que verifican.
- **Depende de:** T28. **Estimación:** 3 h.
- **DoD:** común.

- [x] 31.1 Aplicar las dos invariantes en el motor y los tipos, ajustar las tres pruebas y los documentos de diseño, y verificar la suite completa

## 32. T32 — Limitaciones del Inc. 1 y observaciones de T20 y T13 (DEC-308, DEC-310, DEC-311)

- **Objetivo:** dejar escrito lo que el Inc. 1 no cubre y cerrar las observaciones menores de T20 y T13.
- **Capacidad:** documentación y pruebas. **Escenarios:** B4 y B9 (base) (regresión).
- **Alcance:**
  - DEC-308: `design.md` documenta las tres limitaciones del Inc. 1 ("evitar siempre" por producto y sin reevaluar, carga que falla a la mitad, cargas concurrentes) y lo que queda para la parte A.
  - DEC-310: `design.md` TAB-10 nombra `valor_referencia_usados` (T20-3) y §9 escribe la convención de las causas de por revisar registradas en un canal cerrado (T20-5).
  - DEC-311: marcador `scenario("B9 (base)")` en `tests/test_t25_tester.py`; `design.md` lista `MATERIAL PELIGROSO` entre las marcas del canal Amazon (DEC-267); ubicación `po_box_san_diego: 7.75` en `tests/fixtures/config/base.yaml` y `config/oip-config.yaml`, y B4 la usa.
- **Fuera de alcance:** construir las limitaciones (parte A); la versión nueva del REQ (DEC-287, DEC-307, `acceptedConditions`).
- **Construye (design.md):** TAB-10, §9, §10, PAR-07
- **Comportamientos esperados:** B4 con `taxLocation: po_box_san_diego` da $2.09 y $29.09; una prueba que cambie la tasa del PO Box cambia B4; B9 (base) sigue en verde con su marcador; `openspec validate --all --no-interactive` limpio.
- **Guía de implementación:** el cambio a `config/oip-config.yaml` es configuración de producción: lo revisa Jesús en el PR.
- **Depende de:** T28. **Estimación:** 2 h.
- **DoD:** común.

- [x] 32.1 Escribir las limitaciones y las convenciones en `design.md` y aplicar los puntos 1 a 3 de DEC-311, y verificar B4 y B9 (base)

## 33. T33 — Limpieza de H10: runbook, `.gitattributes`, CTR-06, configuración y pruebas (DEC-315, DEC-316, DEC-319, DEC-320, DEC-323)

- **Objetivo:** cerrar las observaciones menores de H10 en el runbook, la documentación, el demo y las pruebas.
- **Capacidad:** operación, documentación y pruebas. **Escenarios:** B4, B9 (b) y B19 (regresión).
- **Alcance:**
  - DEC-315: `.gitattributes` agrega `*.network text eol=lf`, `*.volume text eol=lf` y `.githooks/* text eol=lf`.
  - DEC-316: runbook (§1.7 en `( set -euo pipefail ... )`; §1.8 con `trap 'rm -f "$pgpass"' EXIT` y la frase de linger corregida; marcadores `ARCHIVO.dump`; los `*-prueba.dump` fuera de `~/oip/respaldos/`) y `design.md` (Migration Plan, punto 2: `:rollback-<fecha>-<hora>`).
  - DEC-319: CTR-06 escribe la segunda excepción (`chosen_channel` fuera de `NIVEL_ASIGNADO` y `SIN_NIVEL` se lee nulo); `demo/sql/reporting.sql` muestra el canal elegido solo con `CASE WHEN e.result IN ('NIVEL_ASIGNADO','SIN_NIVEL')`; se corrige el comentario de `test_t18_descartadas.py`.
  - DEC-320: la aserción de DEC-267 vuelve a la prueba de B4 base de `test_t13_canales.py`; `test_t22_reevaluacion.py` usa `scenario("B9 (b)")`; se corrigen los dos comentarios de `taxes` en `config/oip-config.yaml` sin cambiar valores ni `version`; se marca la casilla 29.1.
  - DEC-323: `po_box_san_diego` de `config/oip-config.yaml` lleva `source: CDTFA (CP 92174, San Diego: 7.25% estatal + 0.50% TransNet)` y `effective_date: 2026-01-01`, sigue en 7.75%, y `version` sube porque cambia el contenido (TAB-01).
- **Fuera de alcance:** el CHECK en la base (parte A); las tasas de Chula Vista y National City; cambios de código del Core.
- **Construye (design.md):** CMP-23, CTR-06, RNF-8, RNF-10
- **Comportamientos esperados:** las pruebas de `tests/test_t23_despliegue.py`, `tests/test_t23_tester.py` y `tests/test_t29_*.py` cubren el texto nuevo del runbook y `.gitattributes`; la prueba de B4 base vuelve a comprobar que `MATERIAL PELIGROSO` no está en `registro.marcas`; ninguna prueba queda con `scenario("B9")` a secas; la configuración de producción carga con su `version` nueva y B4 sigue dando $2.09 y $29.09; `openspec validate --all --no-interactive` limpio.
- **Guía de implementación:** los bloques de comandos empiezan con `cd` al clon del repo; el cambio a `config/oip-config.yaml` toca comentarios y la fuente del PO Box, y lo revisa Jesús en el PR; las pruebas ajustadas no se debilitan.
- **Depende de:** T32. **Estimación:** 3 h.
- **DoD:** común.

- [x] 33.1 Aplicar DEC-315, DEC-316, DEC-319, DEC-320 y DEC-323, y verificar sus pruebas

## 34. T34 — Montos de la evaluación que no caben y envío negativo (DEC-317, DEC-318)

- **Objetivo:** que ningún monto de la evaluación tumbe la carga sin reporte y que un envío negativo no baje el costo de compra.
- **Capacidad:** `carga-y-validacion` y `resultado-y-reevaluacion`. **Escenarios:** ninguno propio; B34 (a), (b) y (c) siguen en verde.
- **Alcance:**
  - DEC-317: si un monto de la evaluación o de sus canales (por ejemplo `evaluation_channel.net_margin`) no cabe en `numeric(12,2)`, el renglón se rechaza de forma controlada, con su motivo en el reporte CTR-05, y la carga sigue; igual en la reevaluación. Se documenta en CTR-02.
  - DEC-318: `shipping.toMeCost` < 0 se rechaza al leer con `PRECIO INVÁLIDO`, en `validar` y en `cargar` (JSON Lines y CSV); cero sigue siendo válido. Se documenta en CTR-02.
- **Fuera de alcance:** bajar el tope de `purchase_cost`; cambiar la versión del contrato de ingesta 3.1.
- **Construye (design.md):** CMP-07, CMP-08, CMP-20, CTR-02, CTR-05
- **Comportamientos esperados:** una oferta de `tienda-prueba` con `price.current = 9195402298.84` y `taxLocation = chula_vista` más una ficha de Amazon con el mismo `gtin` y `buyBoxPrice = 1.00` dan un rechazo controlado y la carga deja su reporte; lo mismo cuando el desborde aparece al reevaluar; `toMeCost = -1.230` da `PRECIO INVÁLIDO` en `validar` y en `cargar`, y `0` se acepta. Integración contra PostgreSQL para Rocky.
- **Guía de implementación:** los motivos solo llevan el código y el campo (R-20); Decimal sin float; las pruebas de T08b, T21, T28 y T30 no se debilitan.
- **Depende de:** T30. **Estimación:** 3 h.
- **DoD:** común.

- [x] 34.1 Aplicar el rechazo controlado de los montos que no caben y el rechazo del envío negativo, y verificar sus pruebas

## 35. T35 — Rechazo al evaluar sin efectos y montos sin notación científica (DEC-325, DEC-326, DEC-327, DEC-328)

- **Objetivo:** que un renglón rechazado al evaluar no deje efectos en otras evaluaciones, que un desborde al reevaluar otra oportunidad no rechace el renglón que la disparó, y que un monto en notación científica en CSV se rechace.
- **Capacidad:** `carga-y-validacion` y `resultado-y-reevaluacion`. **Escenarios:** B9 (base) (marcador); B9 (b) y B34 (a), (b) y (c) siguen en verde.
- **Alcance:**
  - DEC-326: la observación cuyo renglón se rechaza al evaluar queda marcada como rechazada, no cuenta como referencia de otra evaluación (precio de venta de Amazon, precio de mercado hoy, precio habitual), no aparece en `unknownTaxLocations` y no es pendiente de DEC-284, en esa carga y en las siguientes; en memoria y en PostgreSQL. Si queda un caso de pendiente que se reintenta sin aviso, se escribe como limitación del Inc. 1 en `design.md`.
  - DEC-327: un renglón se rechaza solo si su propia evaluación no cabe; si la reevaluación de otra oportunidad no cabe, esa oportunidad se queda como estaba y el renglón se carga. Se corrige el texto de `design.md` (sección de la reevaluación y CTR-05) que dice que se rechaza el renglón que la originó.
  - DEC-328: en CSV, un monto (`price.current`, `price.was`, `shipping.toMeCost`, `msrp.value`, `amazonListing.buyBoxPrice`) en notación científica da `PRECIO INVÁLIDO`, en `validar` y en `cargar`. Se escribe en CTR-03.
  - DEC-325: `test_b9_otra_cadena_a_99_reevalua_b1_y_el_aviso_sigue_en_muy_recomendable` de `tests/test_t22_reevaluacion.py` pasa a `scenario("B9 (base)")`, sin cambiar su aserción.
- **Fuera de alcance:** notación científica en JSON Lines; bajar el tope de `purchase_cost`; cambiar la versión del contrato de ingesta 3.1; el CHECK en la base (parte A).
- **Construye (design.md):** CMP-08, CMP-20, CTR-03, CTR-05
- **Comportamientos esperados:** la reproducción de T34-2 (B1 abierta de T22 con botón de compra a $1,000,000,000.00, y un archivo con una oferta de `tienda-prueba-2` del mismo producto a $20.00 y una ficha de Amazon con `buyBoxPrice = 9999999999.99`) ya no guarda una evaluación de otro renglón que use una ficha rechazada: la reevaluación de B1 no se guarda, B1 se queda como estaba y ningún renglón queda rechazado con efectos; una oferta que se rechaza porque su propia evaluación no cabe (el caso de T34: `price.current = 9195402298.84` con ficha de Amazon a $1.00) no sirve de precio de mercado hoy ni de habitual a otra oferta del mismo producto, en la misma carga ni en la siguiente; una observación rechazada al evaluar no aparece en `unknownTaxLocations` ni se reintenta en la carga siguiente; una oferta ya evaluada que dispara una reevaluación que no cabe sigue cargada con su evaluación; `5e1`, `5E+1` y `1e0` en un monto de CSV dan `PRECIO INVÁLIDO` y `50`, `50.00` y `0` se aceptan; integración contra PostgreSQL para Rocky.
- **Guía de implementación:** los motivos solo llevan el código y el campo (R-20); Decimal sin float; las pruebas de T08b, T21, T22, T28, T30 y T34 no se debilitan, y cualquier prueba de T34 que fije "se rechaza el renglón que la disparó" se ajusta citando DEC-327.
- **Depende de:** T33, T34. **Estimación:** 4 h.
- **DoD:** común.

- [x] 35.1 Aplicar DEC-325 a DEC-328 y verificar sus pruebas

## Matriz de cobertura

Una fila por escenario y variante de la parte B (54). La columna RN es la del encabezado del criterio en el REQ; donde el criterio no cita RN, la del requisito de la spec.

| Escenario del REQ | Capacidad | Requisito (spec) | Tarea | RN |
|---|---|---|---|---|
| B1 | `canales-y-margen` | Evaluación por canal y elección del canal | T11 | RN-001, RN-002, RN-003, RN-004, RN-005, RN-006, RN-007, RN-009, RN-012, RN-013, RN-016, RN-017, RN-018 |
| B2 (base) | `canales-y-margen` | Evaluación por canal y elección del canal | T12 | RN-001, RN-002, RN-003, RN-004, RN-005, RN-006, RN-009, RN-012, RN-016, RN-017, RN-018 |
| B2 (b) | `resultado-y-reevaluacion` | Reevaluación de oportunidades abiertas | T22 | RN-001, RN-002, RN-003, RN-004, RN-005, RN-006, RN-009, RN-012, RN-016, RN-017, RN-018 |
| B3 | `resultado-y-reevaluacion` | Precedencia, motivo principal y todos los motivos | T18 | RN-001, RN-002, RN-003, RN-004, RN-005, RN-012, RN-016 |
| B4 | `canales-y-margen` | Restricción en Amazon cierra el canal | T13 | RN-001, RN-003, RN-005, RN-006, RN-009, RN-012, RN-016, RN-017, RN-018 |
| B5 | `resultado-y-reevaluacion` | Revisión manual con nivel calculado | T19 | RN-009, RN-013 |
| B6 | `referencias-de-precio` | Sin historial suficiente no hay descuento real | T10 | RN-002, RN-003, RN-012 |
| B7 | `referencias-de-precio` | Franja del descuento real | T10 | RN-003 |
| B8 | `resultado-y-reevaluacion` | Vendedor externo y riesgo de procedencia | T19 | RN-009, RN-012, RN-015 |
| B9 (base) | `canales-y-margen` | Competencia más barata y nivel del aviso | T13 | RN-002, RN-005, RN-009, RN-016, RN-018 |
| B9 (b) | `resultado-y-reevaluacion` | Reevaluación de oportunidades abiertas | T22 | RN-002, RN-005, RN-009, RN-016, RN-018 |
| B10 (a) | `canales-y-margen` | Ranking de Amazon y demanda desconocida | T14 | RN-004, RN-009, RN-018 |
| B10 (b) | `canales-y-margen` | Ranking de Amazon y demanda desconocida | T14 | RN-004, RN-009, RN-018 |
| B11 | `resultado-y-reevaluacion` | Demanda desconocida sin otro canal con nivel | T19 | RN-004, RN-009 |
| B12 | `canales-y-margen` | Unidades y demanda a la baja en Amazon | T14 | RN-005, RN-018 |
| B13 | `canales-y-margen` | Unidades y demanda a la baja en Amazon | T14 | RN-004, RN-005 |
| B14 | `referencias-de-precio` | Precio de venta esperado en Amazon sin oferta hoy | T16 | RN-002, RN-005 |
| B15 | `canales-y-margen` | Castigo sin mínimo de 60 días | T12 | RN-005, RN-009 |
| B16 | `canales-y-margen` | Envío y empaque según el peso | T12 | RN-001, RN-006 |
| B17 | `canales-y-margen` | Comisión desconocida cierra Amazon | T12 | RN-006, RN-018 |
| B18 | `resultado-y-reevaluacion` | Compra a particular con inspección | T20 | RN-001, RN-008, RN-014, RN-015, RN-016 |
| B19 | `resultado-y-reevaluacion` | Evitar siempre descarta | T19 | RN-015 |
| B20 (a) | `carga-y-validacion` | Validación de cada observación | T07 | RN-013, RN-014 (del requisito; el criterio del REQ no cita RN) |
| B20 (b) | `carga-y-validacion` | Validación de cada observación | T07 | RN-013, RN-014 (del requisito; el criterio del REQ no cita RN) |
| B20 (c) | `carga-y-validacion` | Validación de cada observación | T07 | RN-013, RN-014 (del requisito; el criterio del REQ no cita RN) |
| B20 (d) | `carga-y-validacion` | Validación de cada observación | T07 | RN-013, RN-014 (del requisito; el criterio del REQ no cita RN) |
| B20 (e) | `carga-y-validacion` | Validación de cada observación | T07 | RN-013, RN-014 (del requisito; el criterio del REQ no cita RN) |
| B20 (f) | `carga-y-validacion` | Validación de cada observación | T07 | RN-013, RN-014 (del requisito; el criterio del REQ no cita RN) |
| B20 (g) | `carga-y-validacion` | Validación de cada observación | T07 | RN-013, RN-014 (del requisito; el criterio del REQ no cita RN) |
| B20 (h) | `carga-y-validacion` | Validación de cada observación | T07 | RN-013, RN-014 (del requisito; el criterio del REQ no cita RN) |
| B21 | `canales-y-margen` | Confianza en tienda física para el nivel | T13 | RN-007, RN-009 |
| B22 | `resultado-y-reevaluacion` | Sin canal disponible descarta | T18 | RN-004, RN-009, RN-017, RN-018 |
| B23 | `resultado-y-reevaluacion` | Margen negativo descarta | T18 | RN-001, RN-004, RN-005, RN-009, RN-016 |
| B24 (a) | `resultado-y-reevaluacion` | Usado sin valor de referencia | T20 | RN-009, RN-014, RN-015, RN-016 |
| B24 (b) | `resultado-y-reevaluacion` | Usado sin valor de referencia | T20 | RN-009, RN-014, RN-015, RN-016 |
| B24 (c) | `resultado-y-reevaluacion` | Usado sin valor de referencia | T20 | RN-009, RN-014, RN-015, RN-016 |
| B25 | `canales-y-margen` | Sin rotación cierra el canal | T13 | RN-004, RN-005, RN-018 |
| B26 (a) | `canales-y-margen` | Envío y empaque según el peso | T14 | RN-005, RN-006, RN-018 |
| B26 (b) | `canales-y-margen` | Envío y empaque según el peso | T14 | RN-005, RN-006, RN-018 |
| B27 | `configuracion` | Valores por código de category | T17 | RN-005, RN-006 |
| B28 (a) | `canales-y-margen` | Sin precio de venta en Amazon | T15 | RN-002, RN-005, RN-009, RN-016, RN-018 |
| B28 (b) | `canales-y-margen` | Sin precio de venta en Amazon | T15 | RN-002, RN-005, RN-009, RN-016, RN-018 |
| B29 | `resultado-y-reevaluacion` | Precedencia, motivo principal y todos los motivos | T18 | RN-001, RN-003, RN-005, RN-009, RN-012, RN-016 |
| B30 (base) | `referencias-de-precio` | Precio habitual con observaciones diarias y episodio de liquidación | T09 | RN-002, RN-003 |
| B30 (b) | `referencias-de-precio` | Precio habitual con observaciones diarias y episodio de liquidación | T09 | RN-002, RN-003 |
| B30 (c) | `referencias-de-precio` | Precio habitual con observaciones diarias y episodio de liquidación | T09 | RN-002, RN-003 |
| B30 (d) | `referencias-de-precio` | Precio habitual con observaciones diarias y episodio de liquidación | T09 | RN-002, RN-003 |
| B30 (e) | `referencias-de-precio` | Precio habitual con observaciones diarias y episodio de liquidación | T09 | RN-002, RN-003 |
| B31 | `configuracion` | Impuesto por ubicación de la tienda | T17 | RN-001, RN-005, RN-009, RN-018 |
| B32 | `referencias-de-precio` | Comercio = cadena | T16 | RN-002, RN-012, RN-016, RN-018 |
| B33 | `canales-y-margen` | Redondeo una sola vez por fórmula | T15 | RN-001, RN-005, RN-016 |
| B34 (a) | `carga-y-validacion` | Carga de un archivo JSON Lines con registros de varios tipos | T21 | RN-014, RN-016, RN-017 (del requisito; el criterio del REQ no cita RN) |
| B34 (b) | `carga-y-validacion` | Carga de un archivo CSV de un solo tipo | T08b | RN-014, RN-016 (del requisito; el criterio del REQ no cita RN) |
| B34 (c) | `carga-y-validacion` | recordType obligatorio en cada renglón JSON Lines | T08b | RN-013 (del requisito; el criterio del REQ no cita RN) |
