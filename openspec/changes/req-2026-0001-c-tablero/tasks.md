# Tasks

Tareas del primer cambio de la parte C del REQ-2026-0001 v2.10 (`req-2026-0001-c-tablero`): tablero y API de solo lectura. **1 tarea = 1 PR**, de 4 a 8 h (DEC-228). Cada tarea dice qué construye de `design.md` con sus identificadores (`CMP`, `CTR`, `MIG`, `RNF`). La numeración sigue la de la parte B (**T36** en adelante, hitos desde **H13**) para que ningún ID se repita entre cambios. Las tareas de cimientos (T36 a T41) no tienen escenarios propios y sus comportamientos salen de `design.md` §12.

## Cómo pasar una tarea a Copilot

Cada tarea está escrita para pasarse **tal cual** a GitHub Copilot (modo agente, en VS Code, sobre el clon del repo). Prompt modelo (cambiar `<NN>`):

```text
Implementa la tarea T<NN> de openspec/changes/req-2026-0001-c-tablero/tasks.md.

Antes de escribir código, lee en este orden:
1. CLAUDE.md (reglas que no se negocian: la IP de casa nunca consulta comercios, Decimal para
   dinero, secretos solo como podman secret, nunca commits a main).
2. La sección T<NN> completa de tasks.md (objetivo, alcance, fuera de alcance, comportamientos,
   guía, pruebas y DoD).
3. Las secciones de openspec/changes/req-2026-0001-c-tablero/design.md que la tarea cita
   (CMP-xx, CTR-xx, §n), y las specs de specs/ si la tarea cubre un escenario.
4. El código existente que la tarea dice que reutiliza o extiende.

Reglas:
- Trabaja en la rama tarea/T<NN>-<tema-corto> creada desde main actualizado.
- No cambies nada fuera del alcance de la tarea; si algo del diseño no cuadra con el código,
  detente y descríbelo en vez de inventar una solución.
- No consultes ningún comercio (Home Depot, Walmart, Target, Best Buy, GameStop, Nintendo,
  Amazon) ni con curl, ni con un navegador, ni desde una prueba. Los datos de prueba son
  sintéticos.
- Escribe las pruebas que pide la tarea; los escenarios del REQ llevan
  @pytest.mark.scenario("<ID>").
- Corre y deja en verde: ruff check . ; ruff format --check . ; pytest ;
  bash scripts/check-egress.sh src ; openspec validate --all --no-interactive
  (en Windows usa py -3).
- Commits con los trailers:
    Change: req-2026-0001-c-tablero
    Refs: #2
- Abre el PR hacia main titulado "T<NN>: <título de la tarea>", con el resumen, la lista de
  comportamientos esperados marcados y la salida de las pruebas. No lo apruebes ni lo
  fusiones: eso es de Jesús (G4).
```

Las pruebas marcadas `integracion` se corren en Rocky con el runbook §1.8 (el prompt para Copilot de ese paso sigue el modelo de `/mnt/project-files/informes/prompt-copilot-t35-rocky-postgres.md`).

## Hitos y ruta crítica

| Hito | Resultado comprobable | Tareas |
|---|---|---|
| H13 Cimientos de lectura | Una sola definición de "vigente a un instante" para B y C; montos, porcentajes, fechas y etiquetas con formato en un solo lugar; puerto de lectura con adaptadores en memoria y en PostgreSQL que pasan la misma batería | T36, T37, T38, T39 |
| H14 Servicio web protegido | `oip web` arranca FastAPI con las cabeceras de seguridad; ninguna ruta responde sin sesión o token; los accesos negados quedan registrados sin credenciales | T40, T41 |
| H15 Tablero que cumple C12 | La API JSON y CSV y las pantallas Oportunidades, Detalle, Revisión manual y Cargas muestran B1, B2, B5 y B7 como pide C12; el CSV trae las mismas filas y columnas | T42, T43, T44 |
| H16 Desplegado en Rocky con C13 | `oip-web` corre con Podman y el rol `oip_lector`; C13 (a), (b) y (c) probados por Jesús con evidencia en el PR; se puede apagar Metabase (DEC-336) | T45 |
| H17 Desglose y Artículos (DEC-340, DEC-341) | El detalle muestra el desglose solo si cuadra; la ficha de un artículo muestra su gráfica y sus publicaciones | T46, T47, T48 |
| H33 Rediseño y Configuración (DEC-360 a DEC-363) | Todas las pantallas con la guía v1.5; los valores de las reglas se cambian en el tablero, se ve antes qué pasaría y las ofertas quedan al día con ellos | T79 |

**Ruta crítica:** T36 → T38 → T39 → T42 → T43 → T45 (42 h). En paralelo: T37 (sin dependencias), T40 (sin dependencias) → T41 (después de T40); T42 espera además a T37 y T41; T44 después de T43; T46 después de T43; T47 después de T39 y T41; T48 después de T43 y T47. Total: 13 tareas, 85 h (72 h sin Artículos, T47 y T48).

**Definition of Done común** (todas las tareas): comportamientos esperados con prueba en verde (los escenarios con `@pytest.mark.scenario("<ID de la matriz>")`); `ruff check .` y `ruff format --check .` limpios; `bash scripts/check-egress.sh src` en verde; `openspec validate --all --no-interactive` en verde; sin secretos ni datos personales en código, logs, pruebas o commits; sin `float` en montos; ningún comercio consultado; gates de GitHub Actions en verde; commits con `Refs: #2` y `Change: req-2026-0001-c-tablero`; PR revisado y fusionado por Jesús (G4). Las tareas marcadas **revisión independiente** (dinero o seguridad) llevan, además, una revisión de otra herramienta o persona antes de G4.

## 36. T36 — Evaluación vigente a un instante, una sola definición (cimientos)

- **Objetivo:** que el repositorio de la parte B y la lectura de la parte C usen la **misma** consulta de "evaluación vigente de cada publicación a un instante", con el resultado como filtro opcional.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio; lo ejercitan C12 (T42, T43) y las pruebas de T27 de la parte B, que no cambian.
- **Alcance:** crear `src/oip/persistencia/vigente.py` con `consulta_vigentes` (SQLAlchemy) y `vigentes_en_memoria` (Python); hacer que `RepositorioPostgres.oportunidades_abiertas` y `RepositorioMemoria.oportunidades_abiertas` las usen.
- **Fuera de alcance:** la vista TAB-12 (no cambia), cualquier migración, índices nuevos, el puerto de lectura.
- **Construye (design.md):** CMP-25 (§1, §4, §5).
- **Comportamientos esperados:** `consulta_vigentes(instante, resultados=None, id_producto=None)` devuelve un `Select` de `evaluation.id` con el orden de DEC-291: excluye las evaluaciones que ya tienen una reevaluación con `evaluated_at ≤ instante`; por publicación gana la de oferta observada más reciente (`min(observed_at)` de su `offer_observation_id`, nulos al final), después `evaluated_at` y después `id`; solo `evaluated_at ≤ instante`; `resultados` (un conjunto de `Resultado`) filtra **después** de elegir la vigente (una publicación cuya vigente es `REVISION_MANUAL` no aparece con `resultados={NIVEL_ASIGNADO}`, aunque una evaluación anterior lo fuera). `vigentes_en_memoria` da los mismos ids sobre filas en memoria. `oportunidades_abiertas` devuelve exactamente lo mismo que antes.
- **Guía de implementación:** mover, sin cambiar, la lógica que hoy está dentro de `RepositorioPostgres.oportunidades_abiertas` (`src/oip/persistencia/repositorios/postgres.py`) y de `RepositorioMemoria.oportunidades_abiertas` (`memoria.py`) a `vigente.py`; los repositorios llaman a la función con `resultados={Resultado.NIVEL_ASIGNADO}`. El orden de salida por `listing_id` se conserva.
- **Pruebas que escribe:** `tests/test_t36_vigente.py`: memoria y PostgreSQL (`integracion`) con publicaciones cuya vigente es cada resultado, una reevaluación posterior al instante (no oculta la vigente en ese instante), una observación vieja evaluada tarde (DEC-291 1), filtro por producto; en PostgreSQL, `consulta_vigentes(ahora, {NIVEL_ASIGNADO})` da los mismos ids que `SELECT id FROM open_opportunity`. Las pruebas de T27 (`tests/test_t27_*.py`) siguen en verde sin tocarlas.
- **Depende de:** —. **Estimación:** 5 h.
- **DoD:** común.

- [x] 36.1 Crear `vigente.py` con `consulta_vigentes` y `vigentes_en_memoria` y verificar con pruebas unitarias en memoria cada regla de DEC-291 y el filtro de resultado
- [x] 36.2 Hacer que los dos repositorios usen las funciones y verificar que T27 y la comparación con TAB-12 (integración) siguen en verde

## 37. T37 — Formato de montos, fechas y textos (cimientos; revisión independiente: dinero)

- **Objetivo:** que todo lo que la parte C muestre salga con el formato de la guía §11 y las etiquetas en español desde **un solo lugar**.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio; lo ejercita C12 (cifras del CSV y de la tabla).
- **Alcance:** `formatear_monto` en `src/oip/dinero.py`; `src/oip/lectura/__init__.py`; `src/oip/lectura/textos.py`; `src/oip/lectura/formato.py`.
- **Fuera de alcance:** modelos de lectura, consultas, plantillas, guía v1.1 (va en T43).
- **Construye (design.md):** CMP-24, CMP-29, CMP-30 (CTR-08: `Monto`, `Porcentaje`, `Codigo`, `Momento`), RNF-5.
- **Comportamientos esperados:** `formatear_monto(Decimal("1234.5"))` → `$1,234.50`; `Decimal("-9.21")` → `−$9.21` (U+2212); `Decimal("0")` → `$0.00`; `Decimal("119.1250")` → `$119.13` y `Decimal("119.1249")` → `$119.12` (`ROUND_HALF_UP` solo al mostrar); un `float` levanta `TypeError`. `Momento.desde(utc, zona, al)` da `texto` como `30 nov 2026, 09:00` en la zona (meses en español abreviados: ene, feb, mar, abr, may, jun, jul, ago, sep, oct, nov, dic, sin depender del *locale*) y `relativo` como `hace 5 min`, `hace 2 h`, `hace 3 días`; un `datetime` sin zona levanta `ValueError`. `textos.etiqueta(enum_miembro)` y `textos.comercio(codigo)` dan la etiqueta; las marcas con dato (`ESTIMADO (peso)`) se etiquetan con su dato; `textos.que_significa(motivo_rechazo)` y `textos.que_la_resolveria(motivo)` dan el texto del mapa §5 y §6; un código desconocido devuelve el código tal cual (nunca falla una pantalla).
- **Guía de implementación:** etiquetas de partida en `demo/sql/reporting.sql` y `docs/diseno/mapa-de-pantallas.md` §5 y §8 (`PRECIO_NORMAL` "Precio normal", `NO_APLICA` "No aplica (usado)", `in_stock` "En existencia", `listed` "Publicado (particular)", `SIN_NIVEL` "Sin nivel", `POR_REVISAR` "Por revisar"); los comercios de PAR-02 por su código (`homedepot` "Home Depot", `nintendo` "Nintendo Store", `particular` "Particular"). `formatear_monto` es el único lugar nuevo con `quantize` en todo el cambio. `formato.py` no importa nada de `fastapi`, `jinja2` ni `sqlalchemy`.
- **Pruebas que escribe:** `tests/test_dinero.py` (casos de `formatear_monto`); `tests/test_t37_textos.py`: recorre cada miembro de los enums de design.md §9 y exige una etiqueta distinta del código salvo los comercios; `tests/test_t37_formato.py`: `Momento` en `America/Tijuana` con cambio de horario (2026-11-01), relativos en sus límites (59 s, 59 min, 23 h, 2 días), y que `Porcentaje` conserva el valor sin redondear.
- **Depende de:** —. **Estimación:** 6 h.
- **DoD:** común; revisión independiente por tocar `oip.dinero`.

- [x] 37.1 Agregar `formatear_monto` a `dinero.py` y verificar las pruebas de miles, negativos, cuatro decimales y `float`
- [x] 37.2 Escribir `textos.py` y `formato.py` y verificar la prueba que recorre todos los enums y las de `Momento`

## 38. T38 — Puerto de lectura, filtros y adaptador en memoria (cimientos)

- **Objetivo:** definir lo que la API y las pantallas pueden pedir y una implementación en memoria que sirva para CI y para todas las pruebas de la web.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio; lo ejercita C12 (T42, T43).
- **Alcance:** `src/oip/lectura/modelos.py`, `filtros.py`, `puerto.py`; `src/oip/persistencia/lectura/__init__.py` y `memoria.py`; `tests/lectura_datos.py` (constructor de B1, B2, B5 y B7); la batería de contrato `tests/test_lectura_contrato.py` parametrizada por adaptador.
- **Fuera de alcance:** el adaptador PostgreSQL (T39), columnas y CSV (T42), Artículos (T47).
- **Construye (design.md):** CMP-26, CMP-27, CMP-28, CMP-33 (CTR-08, CTR-09, CTR-11), RNF-4.
- **Comportamientos esperados:** `ConsultasLecturaMemoria(repo: RepositorioMemoria, config, zona)` implementa `resumen`, `evaluaciones`, `evaluaciones_todas`, `evaluacion`, `entrada`, `revision_manual`, `cargas`, `carga` y `configuracion` de CTR-11. Con los datos de `tests/lectura_datos.py` a `al = 2026-11-18T17:00:00Z`: `evaluaciones(vista=vigentes, resultados={NIVEL_ASIGNADO})` da B1 y B2, en ese orden (orden por omisión de design.md §4); `revision_manual` da B5 con `amazon.nivel_calculado` = Muy recomendable; `evaluaciones(resultados={SOLO_REFERENCIA})` da B7 sin nivel; un filtro con un código fuera de catálogo levanta `FiltroInvalido` cuyo mensaje no contiene el valor; un comercio que no está en PAR-02 ni es `particular` también; nada con `evaluated_at` posterior a `al` aparece; la página 2 con el cursor de la 1 continúa sin repetir ni saltar filas; `evaluacion(uuid_inexistente)` da `None`; `evaluacion("texto")` levanta `TypeError` sin el valor.
- **Guía de implementación:** los modelos son `@dataclass(frozen=True, slots=True)` con los campos de CTR-08; los envoltorios de presentación vienen de `oip.lectura.formato` (T37). La memoria lee las filas de `RepositorioMemoria` (hoy en `self._t(tabla).filas`): agregar a `RepositorioMemoria` un método público de solo lectura `filas(tabla) -> tuple[Mapping[str, Any], ...]` en vez de leer atributos privados, sin cambiar el `Protocol` `Repositorio`. La vigente sale de `vigentes_en_memoria` (T36). El cursor es base64 URL de JSON `{"al": <ISO>, "desplazamiento": n}` (design.md §3). `tests/lectura_datos.py` guarda producto, publicación, observación de la oferta y `RegistroEvaluacion` con los números del REQ de B1, B2, B5 y B7 (`specs/tablero/spec.md`, C12) usando el repositorio de B, sin correr el motor; URLs con dominios de `example.com`.
- **Pruebas que escribe:** `tests/test_lectura_contrato.py` con un *fixture* parametrizado (`memoria` ahora; `postgres` lo agrega T39) que cubre cada filtro de CTR-09, el orden por omisión, la paginación, "a un instante", la cola de revisión, solo referencia, ya no recomendadas, cargas con rechazos y los errores sin datos; `tests/test_t38_filtros.py` (validación de cada parámetro).
- **Depende de:** T36, T37. **Estimación:** 8 h.
- **DoD:** común.

- [x] 38.1 Escribir `modelos.py`, `filtros.py` y `puerto.py` y verificar las pruebas unitarias de validación de filtros y del cursor
- [x] 38.2 Escribir `tests/lectura_datos.py` y `ConsultasLecturaMemoria` y verificar la batería de contrato en memoria

## 39. T39 — Adaptador de lectura en PostgreSQL (cimientos)

- **Objetivo:** la misma lectura que T38, contra PostgreSQL, con conexión de solo lectura y sin repetir reglas de la parte B.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio; lo ejercita C12 en integración (T42).
- **Alcance:** `src/oip/persistencia/lectura/postgres.py`; extensión opcional de `conexion.url_de_conexion`; agregar el adaptador `postgres` al *fixture* de la batería de contrato.
- **Fuera de alcance:** el rol `oip_lector` y MIG-0006 (T45: aquí las pruebas se conectan como el dueño, como las de B); índices.
- **Construye (design.md):** CMP-32 (CTR-11; §4, §5).
- **Comportamientos esperados:** `ConsultasLecturaPostgres(motor: Engine, config, zona)` pasa **la misma** batería de `tests/test_lectura_contrato.py` que la memoria; cada método corre en una transacción con `SET TRANSACTION READ ONLY`; la vigente sale de `consulta_vigentes` (T36); el detalle reconstruye el registro con `evaluacion_de_filas` de `_evaluaciones.py`; un error de la base se traduce con `traducir_error` (sin SQL, URL ni valores). `crear_motor_lectura(entorno)` arma el motor con `OIP_LECTURA_DATABASE_URL` y el secreto `/run/secrets/oip_lector_password`.
- **Guía de implementación:** SQLAlchemy Core, sin ORM; la oferta es la fila de `price_observation` con el menor `observed_at` de su `observation_id` (subconsulta o `LATERAL ... LIMIT 1`); los dos canales con dos uniones externas a `evaluation_channel` (alias `amazon` y `local`); el orden por omisión con un `CASE` sobre `alert_level` en el orden de `oip.catalogos.Nivel` y `monthly_yield_pct` del canal de `alert_channel`, `NULLS LAST`, y `evaluation.id` al final; ordenar solo por las claves de la lista permitida de CTR-09. Para la URL: agregar a `url_de_conexion` un parámetro opcional `variable: str = VARIABLE_URL` (el comportamiento por omisión no cambia; sus pruebas siguen en verde).
- **Pruebas que escribe:** el *fixture* `postgres` (marcador `integracion`, base propia por suite, como `docs/operacion/runbook.md` §1.8 y la memoria del proyecto); `tests/test_t39_conexion.py` para la variable nueva (sin contraseña en la URL, secreto vacío).
- **Depende de:** T38. **Estimación:** 7 h.
- **DoD:** común; la batería de integración corrida en Rocky con evidencia en el PR.

- [x] 39.1 Implementar `ConsultasLecturaPostgres` y `crear_motor_lectura` y verificar la batería de contrato en PostgreSQL (integración)
- [x] 39.2 Extender `url_de_conexion` con la variable opcional y verificar que sus pruebas de B siguen en verde

## 40. T40 — Dependencias web, ajustes y esqueleto del servicio (cimientos)

- **Objetivo:** que `oip web` arranque un FastAPI vacío pero ya endurecido, con sus ajustes leídos del entorno y sin abrir nada de más.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio.
- **Alcance:** `pyproject.toml` (dependencias `fastapi`, `uvicorn` y `jinja2` sin extras; `httpx` en `[dev]`; `package-data` de `oip.web`); `tests/test_t01_tester.py`; `src/oip/web/__init__.py`, `ajustes.py`, `app.py`; comando `oip web` en `src/oip/cli.py`; `scripts/check-egress.sh` también sobre `*.html`, `*.css` y `*.js`.
- **Fuera de alcance:** autenticación (T41), rutas de datos (T42, T43), Quadlet y runbook (T45).
- **Construye (design.md):** CMP-34, CMP-36 (sin rutas de datos), CMP-41 (`oip web`), CMP-42 (gate de egress), CTR-13, RNF-2, RNF-6, RNF-8.
- **Comportamientos esperados:** `AjustesWeb.desde_entorno(entorno)` lee las variables de CTR-13; si falta o es inválida una, levanta un error con el **nombre** de la variable (sin su valor) y `oip web` sale con 1. `crear_app(consultas, ajustes, acceso, reloj)` no expone `/docs`, `/redoc` ni `/openapi.json` (`404`); toda respuesta lleva las cabeceras de design.md §16; un error no controlado da `500` en `application/problem+json` sin traza ni mensaje interno; `/estaticos` sirve archivos del paquete. `test_t01_tester.py` acepta la lista nueva (`pydantic`, `pyyaml`, `sqlalchemy`, `psycopg`, `alembic`, `tzdata`, `fastapi`, `uvicorn`, `jinja2`) y **además** falla si alguna dependencia declarada pide extras (salvo `psycopg[binary]`, que ya existe) o si el cierre transitivo instalado, incluidos los extras declarados, trae un cliente HTTP. `check-egress.sh src` falla si una plantilla, un CSS o un JS de `src/` menciona un dominio de comercio.
- **Guía de implementación:** versiones mínimas: `fastapi>=0.115`, `uvicorn>=0.30`, `jinja2>=3.1` (sin `[standard]`); justificar en el PR que ninguna es cliente HTTP (FastAPI trae `starlette`, `anyio`, `annotated-doc` y `opentelemetry-api`, que no lo son; verificado el 2026-12-06). El acceso se inyecta en `crear_app` como un objeto con el protocolo que define T41; aquí basta un doble de prueba que niega todo. `oip web` llama a `uvicorn.run(app, host=..., port=..., workers=1, proxy_headers=False, server_header=False, date_header=False)`.
- **Pruebas que escribe:** `tests/test_t40_web_esqueleto.py` con `fastapi.testclient.TestClient`: ajustes faltantes, rutas de documentación ausentes, cabeceras, `500` sin traza; actualización de `tests/test_t01_tester.py`; una prueba que corre `check-egress.sh` sobre un directorio temporal con una plantilla que menciona un dominio de comercio de prueba y espera que falle.
- **Depende de:** —. **Estimación:** 6 h.
- **DoD:** común; `pip-audit --strict` limpio con las dependencias nuevas.

- [x] 40.1 Agregar las dependencias, actualizar `test_t01_tester.py` y ampliar `check-egress.sh` y verificar sus pruebas
- [x] 40.2 Escribir `ajustes.py`, `app.py` y `oip web` y verificar las pruebas del esqueleto

## 41. T41 — Acceso: usuarios, tokens, sesión y registro de negados (cimientos; revisión independiente: seguridad)

- **Objetivo:** que ninguna ruta del tablero ni de la API responda sin credenciales válidas y que cada acceso negado quede registrado sin datos sensibles.
- **Capacidad:** `api-y-acceso` (cimientos de C13). **Escenarios:** ninguno automático; C13 (b) y (c) los prueba Jesús por runbook (T45). Esta tarea deja la parte automática.
- **Alcance:** `src/oip/web/acceso.py`; rutas `GET /entrar`, `POST /entrar`, `POST /salir` y plantilla `entrar.html` mínima; comandos `oip acceso contrasena <usuario>` y `oip acceso token <nombre>`.
- **Fuera de alcance:** la VPN y el firewall (T45); roles o permisos por usuario (todos leen lo mismo).
- **Construye (design.md):** CMP-35, CMP-41 (`oip acceso`), CTR-12, RNF-1 (parte automática), RNF-3, RNF-4.
- **Comportamientos esperados:** lo de CTR-12. En concreto: sin cookie, una ruta HTML da `303` a `/entrar` y la API da `401` con `WWW-Authenticate: Bearer`; con contraseña correcta, `POST /entrar` pone la cookie `oip_sesion` con `HttpOnly`, `SameSite=Strict` y `Path=/` y redirige a `/`; con incorrecta, `401` con "Usuario o contraseña incorrectos" (igual para usuario inexistente, en tiempo parecido: se verifica un hash ficticio); después de `OIP_WEB_INTENTOS` fallos en la ventana, `429`; `Origin` ajeno en `POST /entrar` da `403`; la sesión vence a las `OIP_WEB_SESION_HORAS` (reloj inyectado); `POST /salir` la borra; un token válido en `Authorization: Bearer` abre la API y uno inválido da `401`; **cada negado escribe una línea JSON en el logger `oip.acceso`** con `evento`, `instante`, `ruta` (sin query), `metodo`, `causa` y `origen`, y **nunca** el token, la contraseña, el usuario intentado ni la query. `oip acceso contrasena` pide la contraseña dos veces con `getpass` (sin eco) e imprime solo la línea `usuario:scrypt$...`; `oip acceso token` imprime el token una vez y la línea `nombre:sha256$...`. Los archivos de secretos vacíos, ilegibles o con líneas mal formadas detienen el arranque con un mensaje sin su contenido.
- **Guía de implementación:** solo biblioteca estándar: `hashlib.scrypt` (n = 2**15, r = 8, p = 1, `maxmem` suficiente), `hashlib.sha256`, `hmac.compare_digest`, `secrets.token_urlsafe(32)`, `urllib.parse.parse_qs` para el formulario (sin `python-multipart`). La dependencia de FastAPI que exige sesión o token se aplica a **todo** router salvo `/entrar` y `/estaticos`. El origen es la IP del cliente que da Uvicorn (`proxy_headers=False`, no hay proxy). Sin `print` de secretos en ninguna parte.
- **Pruebas que escribe:** `tests/test_t41_acceso.py`: recorre `app.routes` y exige `401` o `303` sin credenciales en todas salvo las dos permitidas; cada causa del registro con `caplog`, comprobando que la línea no contiene la contraseña, el token ni la query usados en la prueba; límite de intentos; sesión vencida; `Origin`; hashes generados con las funciones del módulo en `tmp_path`.
- **Depende de:** T40. **Estimación:** 7 h.
- **DoD:** común; revisión independiente de seguridad.

- [x] 41.1 Implementar usuarios, tokens, sesión, límite de intentos y registro y verificar sus pruebas unitarias
- [x] 41.2 Agregar `/entrar`, `/salir` y `oip acceso` y verificar la prueba que recorre todas las rutas sin credenciales

## 42. T42 — API de solo lectura, columnas y CSV (`api-y-acceso`, `tablero`)

- **Objetivo:** que la API dé lo mismo que el tablero, con los mismos filtros, en JSON y en CSV.
- **Capacidad:** `api-y-acceso` y `tablero` (exportación). **Escenarios:** C12 a nivel de API y CSV (la pantalla la cierra T43).
- **Alcance:** `src/oip/lectura/columnas.py`, `src/oip/lectura/csv.py`, `src/oip/web/api.py`; montar el router en `crear_app`.
- **Fuera de alcance:** pantallas HTML (T43, T44), Artículos (T47), desglose (T46).
- **Construye (design.md):** CMP-31, CMP-37 (CTR-10, CTR-14), RNF-5, RNF-7.
- **Comportamientos esperados:** las rutas de CTR-14 (`/api/v1/resumen`, `/evaluaciones`, `/evaluaciones/{id}`, `/evaluaciones/{id}/entrada`, `/evaluaciones/{id}/cadena`, `/revision-manual`, `/cargas`, `/cargas/{id}`, `/cargas/{id}/rechazos`, `/configuraciones/{id}`, `/catalogos`) con los parámetros de `docs/diseno/api-de-lectura.md` §4; JSON con los envoltorios de CTR-08; `formato=csv` en toda lista devuelve `text/csv; charset=utf-8` con BOM, `Content-Disposition: attachment`, las columnas de CTR-10 aplanadas y las cifras con su valor guardado (`134.19`); una celda de texto que empieza con `=`, `+`, `-`, `@`, tabulador o retorno lleva apóstrofo delante; más de `OIP_WEB_CSV_MAX_FILAS` filas da `400` "acota los filtros"; un parámetro inválido da `400` `problem+json` sin eco; un id inexistente, `404`; otros métodos, `405`. **C12 (API):** con los datos de `tests/lectura_datos.py`, `GET /api/v1/evaluaciones?resultado=NIVEL_ASIGNADO` da B1 y luego B2; `GET /api/v1/revision-manual` da B5 con su nivel calculado; `resultado=SOLO_REFERENCIA` da B7; y el CSV con el mismo filtro y el mismo `al` trae las mismas filas, en el mismo orden, con los encabezados de CTR-10.
- **Guía de implementación:** las columnas se definen **una vez** en `columnas.py` y las usan el CSV y (en T43) la plantilla; el CSV con el módulo `csv` de la biblioteca estándar; los montos y porcentajes en el CSV con `str(valor)` del `Decimal` guardado, sin formato de pantalla; la API recibe `al` o toma el reloj inyectado y lo devuelve en la respuesta.
- **Pruebas que escribe:** `tests/test_c12_tablero.py` (API y CSV, `@pytest.mark.scenario("C12")`, en memoria; la misma prueba con el adaptador PostgreSQL bajo `integracion`); `tests/test_t42_csv.py` (BOM, neutralización, cifras, límite); `tests/test_t42_api.py` (cada ruta, errores sin eco, `405`).
- **Depende de:** T37, T39, T41. **Estimación:** 7 h.
- **DoD:** común.

- [x] 42.1 Escribir `columnas.py` y `csv.py` y verificar sus pruebas unitarias
- [x] 42.2 Escribir `api.py` y verificar C12 a nivel de API y CSV y las pruebas de errores

## 43. T43 — Base visual, Oportunidades y Detalle (`tablero`; C12)

- **Objetivo:** las dos pantallas principales del tablero con la guía de estilo y HTMX, cerrando C12 en la pantalla.
- **Capacidad:** `tablero`. **Escenarios:** **C12** (completo, con T42).
- **Alcance:** `src/oip/web/vistas.py` (rutas `/`, `/oportunidades`, `/evaluaciones/{id}`); `plantillas/base.html`, `oportunidades.html`, `_tabla_evaluaciones.html`, `detalle.html`, `error.html`; `estaticos/oip.css`, `estaticos/htmx.min.js` (versión 2.x fijada, con su versión y su SHA-256 en `estaticos/VENDOR.md`), `estaticos/fuentes/` (Inter, con su licencia OFL); `docs/diseno/guia-de-estilo.md` v1.1 con los seis códigos del mapa §8 (DEC-342).
- **Fuera de alcance:** Revisión manual y Cargas (T44), desglose (T46), Artículos (T48).
- **Construye (design.md):** CMP-38 (§10), RNF-7.
- **Comportamientos esperados:** Oportunidades con el embudo, pestañas Oportunidades y Solo referencia, vistas Vigentes e Historial, chips de filtro (resultado, nivel, canal, comercio, categoría, calidad, confianza, motivo, fechas en Historial), orden, bloque "Ya no recomendadas", estado vacío "Sin oportunidades hoy" y "Exportar CSV" que enlaza a la API con los mismos filtros y el mismo `al`; la tabla usa los encabezados de CTR-10 y cada fila abre el Detalle. El Detalle muestra los bloques del mapa §3 (sin desglose): veredicto, en una frase, motivos y marcas, eje 1, los dos canales lado a lado con el elegido marcado solo en `NIVEL_ASIGNADO` y `SIN_NIVEL` (DEC-306) y, cuando el canal del nivel no es el de mejor ganancia, los dos por separado (S-33), datos usados, historia y "Descargar entrada (JSON)". Con `HX-Request` la ruta de Oportunidades devuelve solo `_tabla_evaluaciones.html`; sin él, la página completa (funciona sin JavaScript). **C12 (pantalla):** con los datos de `tests/lectura_datos.py`, `/oportunidades?resultado=NIVEL_ASIGNADO` muestra B1 antes que B2, la pestaña Solo referencia muestra B7, y los encabezados de la tabla HTML coinciden con los del CSV de T42.
- **Guía de implementación:** Jinja2 con `autoescape=True`; ningún `|safe` sobre datos; ningún `<script>` ni `style=` en línea (la CSP de design.md §16 los bloquea); HTMX configurado por `<meta name="htmx-config" content='{"allowEval": false, "includeIndicatorStyles": false, "selfRequestsOnly": true}'>`, sin `hx-on`; tokens de la guía §2 como variables CSS, claro y oscuro con `prefers-color-scheme`; insignias de nivel monocromas (§7.1) y de calidad de color (§7.2), siempre con texto; `—` para lo ausente; `tabular-nums` a la derecha; en 375 px, tarjetas (§8); enlaces a comercios con `rel="noopener noreferrer"` y `target="_blank"`, solo `http`/`https`. Referencia visual: la maqueta del artifact (tableros de la parte C).
- **Pruebas que escribe:** `tests/test_c12_tablero.py` (pantalla, `@pytest.mark.scenario("C12")`): orden B1 antes que B2, B7 en Solo referencia, encabezados HTML = CSV; `tests/test_t43_vistas.py`: fragmento con `HX-Request`, página completa sin él, escape de un título con `<script>`, enlace `javascript:` no se pinta como enlace, ausencia `—`, ningún color literal fuera de `oip.css` (lista de la guía §13).
- **Depende de:** T42. **Estimación:** 8 h.
- **DoD:** común; capturas de pantalla (escritorio y 375 px) en el PR.

- [x] 43.1 Escribir la base visual (`base.html`, `oip.css`, HTMX y fuente) y verificar cabeceras, CSP sin errores y la lista de la guía §13
- [x] 43.2 Escribir Oportunidades y Detalle y verificar C12 en pantalla y las pruebas de vistas

## 44. T44 — Revisión manual y Cargas (`tablero`)

- **Objetivo:** la cola de revisión manual y la vigilancia de las cargas, para cubrir todo lo que el REQ pide al tablero.
- **Capacidad:** `tablero`. **Escenarios:** ninguno nuevo (B5 en la cola ya está en C12, T42 y T43).
- **Alcance:** rutas `/revision-manual`, `/cargas`, `/cargas/{id}` en `vistas.py`; plantillas `revision.html`, `cargas.html`, `carga.html` y sus fragmentos.
- **Fuera de alcance:** marcar como revisada o notas (seguimiento, después del MVP).
- **Construye (design.md):** CMP-38 (§10, Revisión manual y Cargas).
- **Comportamientos esperados:** Revisión manual con producto, comercio, precio, motivo principal y los demás, el nivel calculado de cada canal (S-30), el estado de cada canal, "desde" y "qué la resolvería" (texto de T37); filtros motivo, comercio, categoría y canal por revisar; orden por omisión: nivel calculado más alto y luego lo más viejo; CSV con las mismas columnas. Cargas: lista con archivo, formato, tipo, inicio, fin, cargados, rechazados, duplicados y versión de configuración; detalle con rechazos por motivo y por renglón con "qué significa", sin contenido del renglón, y las evaluaciones de la carga; CSV de rechazos.
- **Guía de implementación:** mismas reglas de plantillas que T43; columnas en `columnas.py` (CTR-10).
- **Pruebas que escribe:** `tests/test_t44_revision_y_cargas.py` con B5 en la cola y una carga sintética con cuatro rechazos (como la demo del Inc. 1): conteos, motivos, "qué significa", y que ninguna respuesta contiene el contenido de un renglón rechazado.
- **Depende de:** T43. **Estimación:** 6 h.
- **DoD:** común; capturas en el PR.

- [x] 44.1 Escribir Revisión manual con su CSV y verificar sus pruebas
- [x] 44.2 Escribir Cargas y el detalle de una carga y verificar sus pruebas

## 45. T45 — Despliegue en Rocky, rol de solo lectura y C13 (operación; revisión independiente: seguridad)

- **Objetivo:** dejar `oip-web` corriendo en el servidor de Jesús con el rol `oip_lector`, sus secretos y la VPN, y probar C13 con evidencia.
- **Capacidad:** `api-y-acceso`. **Escenarios:** **C13 (a), (b), (c)** (prueba de host, REQ §12).
- **Alcance:** `migrations/versions/0006_rol_lector.py` (MIG-0006); `deploy/quadlet/oip-web.container`; `deploy/Containerfile` (instala las dependencias web; `CMD` sin cambio); sección nueva del runbook "Tablero y API" (`docs/operacion/runbook.md`); actualización de `docs/incrementos/inc1-ver-el-motor.md` (puente de Metabase y pendiente de seguridad cerrados).
- **Fuera de alcance:** instalar WireGuard en el servidor (DEC-339): lo hace Jesús con su guía; el runbook solo dice qué debe existir (interfaz de la VPN con dirección fija, puerto UDP abierto en firewalld y la zona de la interfaz).
- **Construye (design.md):** MIG-0006, CMP-42 (CTR-15; §16; Migration Plan), RNF-1, RNF-2, RNF-3, RNF-7, RNF-8.
- **Comportamientos esperados:** MIG-0006 sube y baja (batería de migraciones de B); con ella, `oip_lector` puede `SELECT` en las tablas de CTR-15 y **no** puede `INSERT`, `CREATE TEMP TABLE` ni leer `client_request`, `store_visit`, `opportunity_outcome` ni `ingest_receipt`; `PUBLIC` ya no puede conectarse a la base. El Quadlet: imagen `localhost/oip-core`, `Exec=oip web`, red `oip-core`, `PublishPort=127.0.0.1:8480:8000` (puerto 8480 del host porque el 8000 lo usa otro servicio del servidor; nunca `0.0.0.0`), los tres secretos montados (`oip_lector_password`, `oip_web_usuarios`, `oip_api_tokens`), `config/` en solo lectura, las variables de CTR-13 con sus valores iniciales, `HealthCmd` con un socket TCP de Python (sin cliente HTTP) y `Restart=on-failure`. El runbook: crear los tres secretos; poner `LOGIN` y contraseña a `oip_lector` dentro de `oip-db` leyendo el secreto montado (nunca en la línea de comandos); instalar y arrancar `oip-web`; el *drop-in* `oip-web.container.d/vpn.conf` con `PublishPort=<IP de la VPN>:8480:8000` y la regla de firewalld que solo permite el puerto en la interfaz de la VPN; los pasos y la evidencia de **C13**: (a) desde internet, fuera de la VPN, `curl` al puerto no responde (tiempo agotado o conexión rechazada); (b) desde la VPN sin credenciales, la API da `401` y la pantalla redirige a `/entrar`, y `journalctl --user -u oip-web` muestra la línea `acceso_negado`; (c) desde la VPN con credenciales, responde; apagar el puente de Metabase.
- **Guía de implementación:** bloques de comandos que empiezan con `cd` al clon del repo; sin la plantilla `{{.HostIp}}` de podman (no la reconoce el podman de Rocky); como el runbook §1 de la parte B (tabla maestra, volúmenes que nunca se borran, vuelta atrás). La migración nombra la base con `current_database()` dentro de un bloque `DO`.
- **Pruebas que escribe:** `tests/test_t45_rol_lector.py` (`integracion`): permisos del rol después de `upgrade` y su ausencia después de `downgrade`; `tests/test_t45_despliegue.py`: el Quadlet no publica fuera de `127.0.0.1`, monta los tres secretos y no lleva valores de secretos; el runbook menciona C13 (a), (b) y (c).
- **Depende de:** T43 (y T44 para la prueba completa del tablero). **Estimación:** 7 h.
- **DoD:** común; evidencia de C13 (a), (b) y (c) en el PR, corrida por Jesús en el servidor.

- [x] 45.1 Escribir MIG-0006 y verificar con integración los permisos del rol, la subida y la bajada
- [x] 45.2 Escribir el Quadlet, el Containerfile y el runbook y verificar sus pruebas estáticas
- [x] 45.3 Correr en el servidor la instalación y C13 (a), (b) y (c) y dejar la evidencia en el PR (Jesús)

## 46. T46 — Desglose de costos en el Detalle (`tablero`; DEC-340)

- **Objetivo:** mostrar de qué se compone el costo de compra y el de venta, solo cuando cuadra con lo guardado.
- **Capacidad:** `tablero`. **Escenarios:** ninguno nuevo.
- **Alcance:** `src/oip/lectura/desglose.py`; bloque "Desglose del margen" en `detalle.html`; campo `desglose` en el detalle de la API.
- **Fuera de alcance:** guardar el desglose (cambiaría el motor y pediría migración).
- **Construye (design.md):** CMP-40 (§8).
- **Comportamientos esperados:** con el `input_snapshot` de B1, el desglose de compra es precio $29.00 + impuesto $2.25 = $31.25 y el de Amazon comisión $17.85 + envío $14.00 + empaque $2.00 = $33.85, iguales a `purchase_cost` y `selling_cost`; si las partes no suman exactamente los totales guardados (por ejemplo, con una configuración alterada en la prueba), no se muestra desglose, solo los totales, y no hay error.
- **Guía de implementación:** llamar a las funciones públicas de `oip.evaluacion.canales` (`costo_compra`, `comision_amazon`, `envio_amazon`, `costo_entrega`) con el contexto deserializado del `input_snapshot` (como hace `oip evaluacion recalcular`); no repetir fórmulas; solo en el detalle, nunca en listas.
- **Pruebas que escribe:** `tests/test_t46_desglose.py` con B1 (Amazon) y B2 (venta local, entrega $9.50) desde el registro guardado; el caso que no cuadra.
- **Depende de:** T43. **Estimación:** 5 h.
- **DoD:** común; revisión independiente por mostrar dinero recalculado.

- [x] 46.1 Implementar `desglose.py` y verificar B1, B2 y el caso que no cuadra
- [x] 46.2 Mostrar el desglose en el Detalle y en la API y verificar sus pruebas de vista

## 47. T47 — Artículos: lectura y API (`api-y-acceso`; DEC-341)

- **Objetivo:** que la API dé también las observaciones guardadas por artículo (REQ §7: "para todo lo anterior").
- **Capacidad:** `api-y-acceso`. **Escenarios:** ninguno nuevo.
- **Alcance:** métodos `articulos`, `articulo`, `precios`, `disponibilidad`, `amazon` y `capturas` en el puerto (CTR-11) y en los dos adaptadores; rutas `/api/v1/articulos*` (CTR-14); casos nuevos en la batería de contrato.
- **Fuera de alcance:** la pantalla y la gráfica (T48).
- **Construye (design.md):** CMP-26, CMP-28, CMP-32, CMP-33 y CMP-37 en su parte de Artículos.
- **Comportamientos esperados:** como `docs/diseno/api-de-lectura.md` §2 y §4; series hasta `al`, con `desde` y `hasta`; nombre del artículo de design.md §4; capturas sin datos personales.
- **Guía de implementación:** índices existentes por publicación y fecha; series sin agregar ni recalcular medianas.
- **Pruebas que escribe:** casos de Artículos en `tests/test_lectura_contrato.py` (memoria y PostgreSQL) y `tests/test_t47_api_articulos.py`.
- **Depende de:** T39, T41. **Estimación:** 7 h.
- **DoD:** común.

- [x] 47.1 Agregar los métodos de Artículos al puerto y a los dos adaptadores y verificar la batería de contrato
- [x] 47.2 Agregar las rutas de Artículos a la API y verificar sus pruebas

## 48. T48 — Artículos: pantalla y gráfica (`tablero`; DEC-341)

- **Objetivo:** la memoria de OIP en pantalla: cómo se movieron el precio y la disponibilidad de un artículo en cada comercio.
- **Capacidad:** `tablero`. **Escenarios:** ninguno nuevo.
- **Alcance:** `src/oip/web/grafica.py`; rutas `/articulos` y `/articulos/{id}`; plantillas `articulos.html` y `articulo.html`.
- **Fuera de alcance:** "artículos que sigo" (parte A), zoom o detalle al pasar el dedo.
- **Construye (design.md):** CMP-39, CMP-38 (Artículos).
- **Comportamientos esperados:** lista y ficha como el mapa §4; gráfica SVG armada en el servidor, una serie por publicación, con las referencias de la última evaluación como líneas punteadas, ejes con montos de `formatear_monto` y texto alternativo con los valores; rangos de 7, 30, 60 y 90 días.
- **Guía de implementación:** SVG con escape de todo texto; sin JavaScript; colores solo con las variables de `oip.css`.
- **Pruebas que escribe:** `tests/test_t48_grafica.py` (puntos y ejes con datos sintéticos, escape de un título con `<`, texto alternativo) y de vistas.
- **Depende de:** T43, T47. **Estimación:** 6 h.
- **DoD:** común; capturas en el PR.

- [x] 48.1 Implementar `grafica.py` y verificar sus pruebas
- [x] 48.2 Escribir la lista y la ficha de Artículos y verificar sus pruebas de vista

## 79. T79 — Rediseño de las pantallas y sección de Configuración (`tablero`; DEC-360 a DEC-363; revisión independiente: seguridad y dinero)

- **Objetivo:** que el tablero se use a diario sin explicación, en la computadora y en el teléfono, y que Jesús vea y cambie los valores de las reglas (% de ganancia, % de descuento, costos, viajes, avisos…) sin editar archivos en Rocky, sabiendo antes de guardar qué pasaría.
- **Capacidad:** `tablero`. **Escenarios:** ninguno nuevo del REQ; C12 y C13 siguen en verde con las pantallas nuevas.
- **Alcance:** todas las pantallas (`src/oip/web/`), Inicio, Configuración (`src/oip/configurable/`, `src/oip/persistencia/configurable/`), MIG-0013 y el rol `oip_config`, los servicios `oip-avisos` y `oip-ingesta` con los valores activos sin reiniciarse, el recálculo de las ofertas, `oip config cargar` y `exportar`, el Quadlet de `oip-web` y el runbook §1.19.
- **Fuera de alcance:** cambiar desde el tablero qué comercios se consultan y cómo (G5), el ritmo del Worker, el chat de Telegram o las RN; reglas nuevas del motor; React u otro JavaScript además de HTMX.
- **Construye (design.md §17):** CMP-85 a CMP-97, CTR-36, TAB-32, MIG-0013; guía de estilo v1.5.
- **Comportamientos esperados:**
  - Inicio responde qué hay hoy: ganancia posible, ofertas por nivel, las mejores, lo que toca revisar y cómo va el sistema.
  - Ninguna pantalla tiene scroll horizontal de 320 a 1,920 px; todo pasa AA en claro y en oscuro; sin scripts, filtrar, ordenar y guardar siguen funcionando.
  - Cambiar un valor muestra, sin guardar, cuántas ofertas suben o bajan de nivel y cuántas llegarían como aviso.
  - Un valor inválido o un nivel fuera de orden no se guarda y el mensaje sale en su campo, con lo escrito intacto.
  - Guardar crea una versión nueva con autor y nota; Deshacer y Volver crean otra; nada se edita ni se borra. Si alguien guardó antes, no se pisa.
  - Con un token de la API o sin el rol `oip_config`, Configuración solo se lee.
  - `oip-avisos` y `oip-ingesta` usan los valores nuevos en su siguiente vuelta, sin reiniciarse; una versión que no les sirve no los detiene.
  - Las ofertas vigentes se recalculan con sus mismos datos; solo cambia la que da otro resultado u otros números, y no se vuelve a avisar lo ya avisado si no sube de nivel.
  - Un archivo que pisaría valores del tablero no se carga sin decirlo.
  - Lo evaluado y lo guardado con cualquier configuración anterior se sigue leyendo: su Detalle abre, entra en la vista previa y en el recálculo, y se puede volver a esa versión.
- **Pruebas que escribe:** `tests/test_t79_catalogo.py`, `_edicion.py`, `_cambios_impacto.py`, `_repositorio.py`, `_servicio.py`, `_vivo.py`, `_migracion.py`, `_vistas_configuracion.py`, `_inicio.py`, `_por_que.py`, `_lectura.py`, `_colores.py` y `_lo_guardado.py`; las de pantalla ya existentes, con el HTML nuevo.
- **Depende de:** T43 a T48, T59 (avisos), T66 y T77 (ingesta), T74 (solicitudes).
- **DoD:** común; suite completa y de integración en verde; capturas de antes y después en el PR.

- [x] 79.1 Rediseñar las pantallas y crear Inicio, con la guía v1.5
- [x] 79.2 Escribir el catálogo, la edición y el impacto, con sus pruebas
- [x] 79.3 Escribir MIG-0013, el rol `oip_config` y `RepositorioCambios`, y verificar la batería en memoria y en PostgreSQL
- [x] 79.4 Escribir las pantallas de Configuración: cambiar, ver el impacto, guardar, deshacer y volver
- [x] 79.5 Usar los valores activos en `oip-avisos` y `oip-ingesta` sin reiniciarlos y recalcular las ofertas vigentes
- [x] 79.6 Proteger los valores del tablero en `oip config cargar` y agregar `oip config exportar`
- [x] 79.7 Instalar en Rocky (runbook §1.19) y verificar un cambio y su regreso (en una copia del respaldo de ese día, con la imagen que se instaló; en producción no se movió ningún valor)
- [x] 79.8 Leer lo guardado con las configuraciones anteriores (DEC-363) y probarlo con una muestra de cada forma
- [x] 79.9 Explicar por qué no conviene una oferta y qué le falta, en Inicio, Oportunidades y el Detalle
- [x] 79.10 Revisar todas las pantallas de 320 a 1,920 px: tarjetas por debajo de 1,100 px, ningún texto encima de otro y cinco ofertas a la vista en una laptop

## 83. T83 — Encender y apagar comercios desde Configuración (`tablero`; DEC-367; revisión: seguridad y dinero)

- **Objetivo:** que Jesús encienda o apague un comercio preparado desde la pantalla, sin archivos ni comandos.
- **Capacidad:** `tablero`. **Escenarios:** ninguno nuevo del REQ.
- **Alcance:** sección Comercios, sus candados y lo que dice antes de guardar; design §18. **Fuera de alcance:** encender alguno, preparar otros, el plan de SerpApi y el tope del Worker.
- **Comportamientos esperados:** solo los preparados tienen interruptor; sin fecha de términos no se enciende; siempre queda en `access_mode: api`; volver a otra versión no mueve comercios; un token no puede.
- **Pruebas que escribe:** `tests/test_t83_encender_comercios.py`.
- **Depende de:** T79, T81. **Estimación:** 6 h.

- [x] 83.1 Sección Comercios con sus candados y sus pruebas
- [x] 83.2 Cambiar la regla en el registro, RN-010 §4.4 y el runbook
- [x] 83.3 Instalar en Rocky (runbook §1.22; 2026-12-23)

## 85. T85 — Registrar compras y ventas (`tablero`; DEC-370; revisión: seguridad y dinero)

- **Objetivo:** que Jesús anote en el tablero cuánto pagó y en cuánto vendió, y vea si la ganancia que calculó OIP se cumplió.
- **Capacidad:** `tablero`. **Escenarios:** ninguno nuevo del REQ; C10 sigue en verde.
- **Alcance:** design §19. **Fuera de alcance:** recalibrar el motor con las diferencias, notas, y las ventas que entraron por archivo.
- **Comportamientos esperados:** una compra puede quedar sin vender; una venta parcial deja el resto por vender; no se vende más de lo comprado; un doble envío guarda una vez; quitar una venta la saca del motor; un token no puede escribir.
- **Pruebas que escribe:** `tests/test_t85_compras.py`.
- **Depende de:** T52, T79. **Estimación:** 12 h.

- [x] 85.1 Cuentas, tablas, MIG-0016 y repositorio, en memoria y en PostgreSQL con su rol
- [x] 85.2 Pantallas, Inicio, Detalle, API y CSV
- [x] 85.3 Instalar en Rocky (runbook §1.23; 2026-12-23)
- [ ] 85.4 Registrar la primera compra real (Jesús)

## 89. T89 — Poner en el tablero en cuánto se vende algo cerca (`tablero`; DEC-374; revisión: seguridad y dinero)

- **Objetivo:** que Jesús capture sin archivos ni comandos en cuánto se vende un artículo cerca y OIP calcule la ganancia por venta local.
- **Capacidad:** `tablero`. **Escenarios:** ninguno nuevo del REQ.
- **Alcance:** design §20. **Fuera de alcance:** capturar la demanda local y el MSRP, buscar anuncios solo, y quitar lo que entró por archivo.
- **Comportamientos esperados:** basta el estimado; la vista previa da lo mismo que después calcula `oip-ingesta`; el anuncio más barato pone el tope; guardar o quitar recalcula solo ese artículo; un doble envío guarda una vez; un token no puede escribir.
- **Pruebas que escribe:** `tests/test_t89_venta_local.py`.
- **Depende de:** T79, T85. **Estimación:** 12 h.

- [x] 89.1 Revisión de lo escrito, TAB-35, MIG-0018 y repositorio, en memoria y en PostgreSQL con sus roles
- [x] 89.2 Recálculo en `oip-ingesta`
- [x] 89.3 Pantallas, vista previa y entradas desde la ficha y el Detalle
- [ ] 89.4 Instalar en Rocky (runbook §1.27)
- [ ] 89.5 Poner el primer precio real (Jesús)

## 90. T90 — Reanudar un comercio en pausa (`tablero`; DEC-375; revisión: seguridad)

- **Objetivo:** que Jesús reanude un comercio en pausa por bloqueo desde la pantalla, sabiendo qué pasó y qué sigue.
- **Capacidad:** `tablero`. **Escenarios:** ninguno nuevo del REQ; A3 sigue en verde.
- **Alcance:** design §21. **Fuera de alcance:** pausar a mano, el `ALTO` del descubrimiento (se quita en la PC) y cambiar la escalera de pausas.
- **Comportamientos esperados:** deja en la base lo mismo que `oip adquisicion autorizar`; un botón viejo no reanuda una pausa nueva; enviarlo dos veces no cambia quién ni cuándo; un comercio apagado sigue apagado; un token no puede.
- **Pruebas que escribe:** `tests/test_t90_reanudar_comercio.py`.
- **Depende de:** T65, T79. **Estimación:** 6 h.

- [x] 90.1 MIG-0017 y repositorio, en memoria y en PostgreSQL con su rol
- [x] 90.2 Pantalla, Inicio, Configuración, Nueva búsqueda y aviso 🛑
- [ ] 90.3 Instalar en Rocky (runbook §1.28)

## 93. T93 — La PC se ajusta desde el tablero (`tablero`; DEC-378; revisión: seguridad)

- **Objetivo:** que Jesús cambie las consultas de SerpApi y el horario de la PC en el tablero, sin una segunda página con otro diseño. **Repos:** Core y `oip-worker`.
- **Capacidad:** `tablero`. **Escenarios:** ninguno nuevo del REQ.
- **Alcance:** design §22. **Fuera de alcance:** `/descubrimiento` (CTR-35) y el ritmo de RN-010.
- **Comportamientos esperados:** la PC toma un cambio en un minuto o dos; sin VPN o con un Core anterior sigue con lo suyo; un valor que no vale no cambia nada; el Core nunca llama a la PC.
- **Pruebas que escribe:** `tests/test_t93_tu_pc.py`; en el Worker, `tests/test_t93_ajustes.py`.
- **Depende de:** T79, T92. **Estimación:** 8 h.

- [x] 93.1 Sección "Tu PC", MIG-0019 y `POST /v1/ajustes`
- [x] 93.2 El Worker toma los valores y retira `/consultas` y `/horario`
- [x] 93.3 Instalar: primero Rocky (runbook §1.29) y después la PC (2026-12-26)
- [x] 93.4 Campos sin guardar: salen llenos con lo que reporta la PC

## Matriz de cobertura

| Escenario del REQ | Capacidad | Requisito (spec) | Tarea | RN |
|---|---|---|---|---|
| C12 | `tablero` | Tablero de evaluaciones y exportación | T43 (pantalla; completa C12), T42 (API y CSV) | RN-003 v2, RN-005 v2, RN-009 v2, RN-012 v1, RN-018 v1; S-30, S-33 |
| C13 (a) | `api-y-acceso` | API de solo lectura y acceso protegido | T45 (prueba de host) | — (REQ §10) |
| C13 (b) | `api-y-acceso` | API de solo lectura y acceso protegido | T45 (prueba de host; parte automática en T41) | — (REQ §10) |
| C13 (c) | `api-y-acceso` | API de solo lectura y acceso protegido | T45 (prueba de host; parte automática en T41) | — (REQ §10) |
