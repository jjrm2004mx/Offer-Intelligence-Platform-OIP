# Design

## Context

Primer cambio de la parte A del REQ-2026-0001 **v2.11** (DEC-347): adquisición de **Home Depot** (en línea y por sucursal) y de la **ficha de Amazon**. Lo que ya está en `main`: la parte B completa (contrato de ingesta 3.1, cargador con validación, identificación, idempotencia y evaluación al final de la carga; TAB-01 a TAB-12) y la parte C (tablero, API, viajes, avisos con `oip-avisos` en Rocky, puerto `ReConsulta` con `ReConsultaSinParteA`).

Decisiones de Jesús del 2026-12-15: **DEC-347** (alcance), **DEC-348** (fase 1: el Worker corre en su máquina personal y consulta con la IP de casa; fase 2: VPS) y **DEC-349** (lote de 16, citado aquí como "DEC-349 n"). Proceso ligero (DEC-349 7): tareas de 8 a 16 h, 1 tarea = 1 PR; las implementa Claude en un hilo por tarea, con autorrevisión y PR para G4 (proceso del 2026-12-14).

Hay **dos repos** (DEC-173): este (Core) y `oip-worker` (nuevo, privado, DEC-349 8). Este `design.md` describe los dos lados; el Worker lleva sus contratos como spec y remite aquí.

## Goals / Non-Goals

**Goals**
- A1 a A11 con pruebas automatizadas (A6 es prueba de host).
- Toda regla de RN-010 en funciones **puras** con instantes explícitos (pausas, caché, reintentos, prioridad), probadas minuto a minuto.
- Un solo camino de entrada: lo que trae el Worker pasa por el mismo cargador que los archivos de la parte B.
- El Worker no cambia entre la fase 1 y la 2: solo cambia su configuración y el túnel.

**Non-Goals**
- Otros comercios (cambios siguientes, como configuración y un spider más cada uno).
- La búsqueda por artículo (parte D): aquí solo queda la prioridad en la cola.
- Stealth, CAPTCHA, cuentas, proxies, modo túnel de DEC-120, Puppeteer.
- Cambiar el contrato de ingesta 3.1 (se usa tal cual).

## Decisions

### 1. Topología por fase (DEC-348; DEC-349 3 a 5)

```mermaid
flowchart LR
    subgraph PC["Fase 1: PC de Jesús (.venv)"]
        W["oip-worker<br/>Scrapy + Playwright"]
        BO["Bandeja de salida (SQLite)"]
    end
    subgraph ROCKY["Rocky (Core)"]
        I["oip-ingesta<br/>127.0.0.1:8481"]
        Q[("oip-db<br/>cola, bitácora, pausas")]
        AV["oip-avisos (🛑)"]
        B["Cargador + motor (parte B)"]
    end
    HD["homedepot.com"] & AMZ["amazon.com"]
    W -->|"consulta (IP de casa en fase 1;<br/>IP del VPS en fase 2)"| HD & AMZ
    W --> BO
    W <-->|"túnel SSH -L 8481 (fase 1)<br/>WireGuard (fase 2)"| I
    I --> Q
    I --> B
    Q --> AV
```

- **El Worker pide trabajo** (`POST /v1/trabajos/tomar`) y entrega resultados (`POST /v1/resultados`) a `oip-ingesta`. Así, en ninguna fase el Core abre conexiones hacia el Worker y en casa no se abre ningún puerto de entrada (DEC-178). Esto precisa la dirección del contrato `schedule` de la arquitectura §8 (Core → Worker por Scrapyd): en la arquitectura v2.3 `schedule` pasa a ser "el Worker toma trabajos del Core"; Scrapyd no se usa en la fase 1 (el Worker corre Scrapy como proceso).
- **Fase 1:** el Worker corre en la PC de Jesús como proceso de Python en su `.venv` (sin Podman en Windows). Abre el túnel con `ssh -N -L 8481:127.0.0.1:8481 <usuario>@<rocky>` (el mismo acceso sin contraseña que ya existe). `oip-ingesta` publica solo en `127.0.0.1:8481` de Rocky (puerto libre al 2026-12-15; la tarea lo vuelve a revisar con `ss`).
- **Fase 2:** el mismo Worker en el VPS (Rocky + Podman, DEC-118), con WireGuard; Rocky es el cliente que sale hacia el VPS. Solo cambia `acquisition.phase`, la identidad autorizada y la URL de ingesta.
- Rocky **sigue sin consultar comercios**: `oip-ingesta` no tiene salida a Internet (misma técnica que `deploy/oip-salida.sh`, regla en el espacio de red del contenedor que solo deja lo local y oip-db).

### 2. Componentes

| Reutiliza sin cambiar | Extiende | Crea |
|---|---|---|
| `oip.entradas.cargador.cargar` (validación, identificación, idempotencia, evaluación), `oip.entradas.contrato`, `oip.persistencia.ensamblador.evaluar_observacion`, `oip.avisos.telegram`, `oip.avisos.ventana` | `oip.configuracion` (`schemaVersion` "3"), `config/oip-config.yaml`, `oip.avisos` (aviso 🛑 de pausa y de Worker caído), `oip.viajes.reconsulta` (implementación real), `oip.cli`, `scripts/check-egress.sh`, `deploy/`, runbook | `oip.adquisicion` (Core), `oip.persistencia.adquisicion`, `oip.ingesta` (servicio), MIG-0009; repo `oip-worker` |

| ID | Módulo | Responsabilidad | Prohibido | Depende de |
|---|---|---|---|---|
| CMP-59 | `oip/configuracion.py` (extiende) | `schemaVersion` "1", "2" o "3"; con "3" exige `acquisition` (CTR-23) y amplía `retailers` (PAR-02) con `active`, `terms_reviewed_on`, `robots_exception`, `access_mode`, `stealth` (siempre `false` sin G5) | Valores por defecto en el código | — |
| CMP-60 | `oip/adquisicion/pausas.py` | `revisar_bloqueo(consultas_ultima_hora, pausas_previas, ahora, fase, cfg) -> DecisionPausa` (A2, A3; S-19, S-20; DEC-349 2) y `reanudar(...)` | Reloj, I/O | CMP-59 |
| CMP-61 | `oip/adquisicion/reintentos.py` | `siguiente_intento(intentos, resultado, ahora, cfg)`: 1, 5 y 15 min solo para `ERROR`; `BLOQUEADA` no se reintenta (A4) | Reloj, I/O | CMP-59 |
| CMP-62 | `oip/adquisicion/cache.py` | `vigente(ultima_consulta, proposito, ahora, cfg) -> bool`: 6 h automática, 1 h cliente, 0 re-consulta (A5) | Reloj, I/O | CMP-59 |
| CMP-63 | `oip/adquisicion/planificador.py` | `planificar(catalogo, trabajos, pausas, ahora, cfg) -> list[TrabajoNuevo]`: descubrimiento por comercio y categoría, seguimiento cada 24 h por publicación (tope 300, DEC-349 12), Amazon por producto confirmado, prioridad `REQUEST` > `RECHECK` > `TRACK` > `DISCOVER`, tope diario y horario en fase 1 | Reloj, I/O | CMP-60 a CMP-62 |
| CMP-64 | `oip/persistencia/adquisicion/` | `RepositorioAdquisicion` (CTR-25): trabajos con transiciones condicionales (DEC-176), barrido de recuperación, bitácora, pausas, recibos del Worker; memoria y PostgreSQL con la misma batería | SQL fuera de aquí | MIG-0009 |
| CMP-65 | `oip/ingesta/app.py` | Servicio FastAPI `oip-ingesta` (CTR-24): token por servicio, tomar trabajo, entregar resultado; un resultado `ok` va a `cargar(...)` como un JSON Lines de un renglón con `recordType: observation`; `blocked`/`error` solo a la bitácora; aplica CMP-60 y CMP-61 al recibir | Clientes HTTP; consultar comercios | CMP-64, cargador |
| CMP-66 | `oip/adquisicion/servicio.py` | `tick(ahora)`: planifica, barre lo atascado, revisa pausas, detecta Worker caído (sin latido en `worker_silence_minutes`) y deja avisos 🛑 para `oip-avisos` | Reglas propias | CMP-60 a CMP-64 |
| CMP-67 | `oip/viajes/reconsulta.py` (extiende) | `ReConsultaPorParteA`: encola un `RECHECK` sin caché, con prioridad, y espera su resultado hasta `recheck_timeout_s`; si no llega, `ResultadoReConsulta` fallido (C8 sigue igual) | Clientes HTTP | CMP-64 |
| CMP-68 | `oip-worker/oip_worker/nucleo/` | Verificador de identidad por fase (A6 b), cliente de ingesta (`urllib`), bandeja de salida en SQLite `PENDIENTE → ENTREGADO` (DEC-175), latido, ciclo "tomar → consultar → entregar" | Consultar sin verificar; guardar cookies | CTR-24 |
| CMP-69 | `oip-worker/oip_worker/consulta/` | Limitador por dominio (6/min, 1 a la vez, 10-15 s; A1), timeouts 30/60 s, robots.txt, detector de bloqueo (S-19), `BrowserRenderer` con Playwright (stealth nunca) | Stealth, CAPTCHA | CMP-68 |
| CMP-70 | `oip-worker/oip_worker/spiders/homedepot.py` | Descubrimiento en liquidación y ofertas de `tools` y `home_lighting` con filtro previo (A7); ficha en línea y por sucursal (A8) | Decidir identidad u oportunidad | CMP-69 |
| CMP-71 | `oip-worker/oip_worker/spiders/amazon.py` | Búsqueda por GTIN o marca + modelo y lectura de la ficha (A10) | Comprar, iniciar sesión | CMP-69 |
| CMP-72 | `oip-worker/poc_a/` | PoC-A: robots.txt, escalón por comercio, tasa de bloqueo 7 días, páginas de muestra fuera del repo (DEC-349 9) | Correr fuera de la fase autorizada | CMP-68, CMP-69 |
| CMP-73 | `deploy/` y runbook | `oip-ingesta.container` (127.0.0.1:8481, sin salida a Internet), secreto `oip_ingesta_token`, rol `oip_ingesta`; en la PC, `worker.toml` fuera del repo y el túnel | — | CMP-65 |
| MIG-0009 | `migrations/versions/0009_adquisicion.py` | TAB-21 a TAB-26 (CTR-26), rol `oip_ingesta` y la clase `OPERATIVO` de `alert.kind` (el 🛑 de `oip-avisos`, T65) | Tocar TAB-01 a TAB-20 (salvo ese catálogo) | MIG-0008 |

**Límites:** `oip.adquisicion` (salvo `servicio.py`) no importa `sqlalchemy`, `fastapi`, `urllib` ni `datetime.now`. En el Core **ningún** módulo importa `urllib`, `http.client`, `socket` ni `ssl` salvo `oip/avisos/telegram.py` (sin cambio): `oip-ingesta` solo recibe. En el Worker, solo `oip_worker/nucleo/ingesta.py` habla con el Core y solo `oip_worker/consulta/` habla con comercios.

### 3. Flujos

1. **Planificar** (CMP-66, cada minuto en `oip-ingesta`): crea trabajos `DISCOVER` (por comercio y categoría, una vez al día), `TRACK` (cada publicación seguida cuyo último dato tiene 24 h o más, nunca con caché vigente), `AMAZON` (cada producto con identificación confirmada sin ficha en 6 h) y deja `RECHECK` y `REQUEST` cuando los piden C o D.
2. **Tomar** (Worker): `POST /v1/trabajos/tomar {comercio?}` devuelve el trabajo de mayor prioridad de un comercio no pausado, con `crawlJobId` y el plazo; la transición `PENDIENTE → TOMADO` es condicional (DEC-176).
3. **Consultar** (Worker): verifica identidad (A6 b), respeta el limitador, consulta, detecta bloqueo, extrae a contrato 3.1 y guarda en la bandeja.
4. **Entregar**: `POST /v1/resultados` con `crawlJobId`, `outcome` (`OK`, `BLOQUEADA`, `ERROR`), duración y, si `OK`, las observaciones (una por publicación y tienda) y los candidatos de descubrimiento. El Core registra la bitácora, aplica pausa y reintentos, y carga las observaciones con `cargar(...)`; el cargador evalúa (origen de compra) o reevalúa (ficha de Amazon, §3.2.5).
5. **Avisar**: una pausa o un Worker caído deja una fila en TAB-24; `oip-avisos` la manda con 🛑 (guía de estilo §10) y la marca enviada.

### 4. Consulta responsable (RN-010 v3; A1 a A5)

- **Bloqueo** (S-19): página de verificación, 403/429, "acceso negado" o "demasiadas consultas"; lo decide el detector del Worker con señales configurables por comercio. **Error temporal:** sin respuesta en 30 s (60 s con navegador) o 5xx.
- **Pausa** (CMP-60): ventana de 60 min hacia atrás desde `ahora` (inclusiva en el inicio); `bloqueadas / total > 20%` con `total ≥ 10`. Escalón: sin pausa previa → 24 h; pausa previa reanudada hace ≤ 7 días → 48 h; segunda pausa previa en esa racha → `HASTA_AUTORIZAR`. **Fase 1:** el primer escalón ya es `HASTA_AUTORIZAR` (DEC-349 2). Autorizar: `oip adquisicion autorizar <comercio>` (registra quién y cuándo).
- **Reintentos** (CMP-61): `ERROR` → nuevo intento a +1, +5 y +15 min desde el fallo anterior; después `FALLIDO` en la bitácora. Cuentan como consultas.
- **Caché** (CMP-62): `ahora − extractedAt < 6 h` (automática), `< 1 h` (cliente); `RECHECK` nunca usa caché.
- **Tope diario y horario** (fase 1): `daily_cap` por comercio (300) y `hours` (por ejemplo `08:00-22:00`, zona de `general.timezone`); fuera de horario no se entregan trabajos.

### 5. Home Depot (CMP-70; DEC-349 12)

- **Descubrimiento:** URLs de liquidación y ofertas por categoría en `acquisition.retailers.homedepot.discovery` (las fija la PoC-A). Filtro previo en el Worker con `prefilter` (umbral 40%, marcas por categoría de PAR-05, categorías) que el Core manda en el trabajo: el Worker no lee la configuración del Core.
- **Ficha:** JSON-LD primero (`extruct`), selectores después; `availability.state` con la tabla cerrada; en línea `addToCart` decide `in_stock_confirmed` / `unconfirmed`; por sucursal, una observación por sucursal de PAR-03 (`purchaseMode: tienda`, `storeCode`, `taxLocation`).
- **URL canónica:** los parámetros que se conservan los fija la PoC-A (DEC-349 15) en PAR-02.

### 6. Ficha de Amazon (CMP-71; DEC-349 13)

Búsqueda por GTIN; si no hay, por marca + modelo, y se acepta solo un resultado cuya marca y modelo coincidan. Lee `buyBoxPrice` (nuevo, o `null`), `sellersNew`, `rankMain`, `rankSub`, `reviews`, `boughtLastMonth` (de "300+" toma 300). Sin coincidencia: resultado `OK` sin observación. Amazon empieza con `active: false` hasta que Jesús registre `terms_reviewed_on` (R-A2).

### 7. Modelo de datos (MIG-0009; CTR-26)

| Tabla | Qué guarda | Columnas clave |
|---|---|---|
| TAB-21 `crawl_job` | Un trabajo | `id` (= `crawlJobId`), `retailer`, `kind` (`DISCOVER`, `TRACK`, `AMAZON`, `RECHECK`, `REQUEST`), `priority`, `target` (URL, categoría o producto), `store_code`, `state` (`PENDIENTE`, `TOMADO`, `HECHO`, `REINTENTO`, `FALLIDO`), `attempts`, `next_attempt_at`, `taken_at`, `deadline_at`, `created_at` |
| TAB-22 `crawl_log` | Bitácora de consultas (REQ §7) | `crawl_job_id`, `retailer`, `at`, `outcome` (`OK`, `ERROR`, `BLOQUEADA`), `duration_ms`, `phase`, `access_mode`, `error_code`; **sin** HTML, cookies ni IP |
| TAB-23 `retailer_pause` | Pausas | `retailer`, `started_at`, `until` (nulo = hasta autorizar), `step` (1, 2, 3), `blocked`, `total`, `authorized_at`, `authorized_by` |
| TAB-24 `acquisition_notice` | Avisos 🛑 pendientes | `kind` (`PAUSA`, `WORKER_CAIDO`, `IDENTIDAD`), `retailer`, `raised_at`, `alert_id` |
| TAB-25 `worker_receipt` | Recibos del Worker | `crawl_job_id`, `idempotency_key`, `received_at`, `load_run_id`, `rejected_reason` (origen de un rechazo, DEC-349 10) |
| TAB-26 `worker_heartbeat` (T65) | Último latido aceptado y último rechazado del Worker (lo pide `latido` de CTR-25) | `accepted` (clave), `phase`, `seen_at`; **sin** equipo ni IP |

Índices: `crawl_job(state, priority, next_attempt_at)`, `crawl_log(retailer, at)`. Rol `oip_ingesta` (login, `CONNECTION LIMIT 3`): lo que necesita el cargador más `INSERT, UPDATE` en TAB-21 a TAB-25; `oip_avisos` recibe `SELECT, UPDATE` en TAB-24; `oip_lector`, `SELECT` en TAB-21 a TAB-23 (para un bloque de tablero posterior).

### 8. Configuración (CTR-23; DEC-349 2 y 12)

```yaml
schemaVersion: "3"
retailers:                                   # PAR-02 ampliado
  homedepot: {chain: homedepot, domains: [homedepot.com], amazon_listing: false,
              active: false, terms_reviewed_on: null, robots_exception: null,
              access_mode: browser, stealth: false}
  amazon:    {chain: amazon, domains: [amazon.com], amazon_listing: true,
              active: false, terms_reviewed_on: null, robots_exception: null,
              access_mode: browser, stealth: false}
acquisition:                                 # PAR-17 [RN-010 v3]
  phase: 1                                   # [DEC-348]
  authorized_host: null                      # nombre de equipo (fase 1) o IP pública (fase 2)
  rate: {per_minute: 6, delay_s: [10, 15], concurrent: 1, timeout_s: {http: 30, browser: 60}}
  cache_hours: {automatic: 6, request: 1}
  retry_minutes: [1, 5, 15]
  block: {window_minutes: 60, min_requests: 10, max_blocked_pct: 20, steps_hours: [24, 48],
          escalation_days: 7, phase1_first_step_until_authorized: true}
  phase1: {daily_cap: 300, hours: "08:00-22:00"}
  tracking: {every_hours: 24, max_listings: 300}
  amazon: {every_hours: 6}
  worker_silence_minutes: 30
  recheck_timeout_s: 300
  discovery:
    homedepot: {categories: [tools, home_lighting], prefilter_min_discount_pct: 40, urls: {}}
```

`active: false` en los dos comercios: Jesús los activa en la configuración tras la PoC-A y la revisión de términos (G5 si hace falta una excepción de robots.txt). `stealth: true` se rechaza si no hay un `stealth_g5` con fecha y motivo.

### 9. Contratos

| ID | Contrato | Forma |
|---|---|---|
| CTR-23 | Configuración "3" | §8 |
| CTR-24 | API de `oip-ingesta` v1 (spec en los dos repos, DEC-174) | `Authorization: Bearer <token>`; `POST /v1/trabajos/tomar` → `200 {crawlJobId, kind, retailer, target, storeCode, prefilter, deadlineAt, accessMode}` o `204` (`crawlJobId` es el UUID del trabajo como texto; `accessMode`, el escalón del comercio, o `null`); `POST /v1/resultados` `{crawlJobId, outcome, durationMs, accessMode, errorCode?, observations: [contrato 3.1], candidates: [url]}` → `200 {accepted, rejected: [{idempotencyKey, reason}]}`; `POST /v1/latido {phase, host}` → `200` o `409 IDENTIDAD` (A6 b). Enteros JSON sin `.0` (DEC-248); montos como texto decimal. *(T66)* Otros códigos: `401` sin cuerpo, `404` trabajo desconocido, `413` cuerpo de más de 4 MiB, `422 {error, field}` cuerpo fuera del contrato (campos de más incluidos), `503` sin configuración activa o sin base. Un resultado para un trabajo que ya no está `TOMADO` ni `PENDIENTE` es una repetición: responde lo mismo, con los recibos de TAB-25, sin contar otra consulta. Los `errorCode` sin consulta (`ROBOTS_PROHIBE`, `COMERCIO_DESCONOCIDO`, `ACCESO_NO_PERMITIDO`, `SIN_EXTRACTOR`, `SIN_URL`, `URL_FUERA_DE_DOMINIO`) van solo con `ERROR`, quedan en la bitácora y no cuentan en la tasa ni en el tope diario ni se reintentan |
| CTR-25 | `RepositorioAdquisicion` (Protocol) | `tomar(retailer, ahora)`, `crear_trabajos`, `cerrar(job, outcome, ahora)`, `reintentar`, `barrer(ahora)`, `consultas_ultima_hora(retailer, ahora)`, `pausas(retailer)`, `guardar_pausa`, `autorizar`, `ultimo_dato(listing)`, `latido`, `avisos_pendientes`; misma batería para memoria y PostgreSQL |
| CTR-26 | Tablas TAB-21 a TAB-25 | §7 |
| CTR-27 | CLI | `oip ingesta servir`; `oip adquisicion tick --ahora <ISO>`; `oip adquisicion autorizar <comercio>`; `oip adquisicion estado` |
| CTR-28 | CLI del Worker | `oip-worker correr` (ciclo), `oip-worker poc-a`, `oip-worker probar --pagina <archivo>` (extrae de una página guardada, sin red) |

### 10. Seguridad

| Tema | Medida |
|---|---|
| Quién consulta | Solo el Worker; el Core sigue con el gate de egress sin cambios en lo que prohíbe; `oip-ingesta` sin salida a Internet. Claude no consulta comercios (DEC-194): las pruebas usan páginas sintéticas o guardadas por la PoC-A en la PC de Jesús, fuera del repo |
| Identidad del Worker | Latido con `phase` y `host`; el Core responde `409` si no coinciden con `acquisition` y no entrega trabajos; el Worker, además, se niega a arrancar si su propia configuración no coincide (A6 b) |
| Token | `podman secret oip_ingesta_token` en Rocky; en la PC, archivo fuera del repo con permisos de solo el usuario. Nunca en logs ni excepciones; comparación en tiempo constante (`hmac.compare_digest`) |
| Datos | Sin cookies persistentes, sin inicio de sesión, sin datos personales; la bitácora no guarda HTML ni IP |
| Navegador | Playwright con imágenes, fuentes y media bloqueadas (arquitectura §3.4); stealth nunca sin G5 |
| FIPS | Rocky en FIPS: `oip-ingesta` solo usa `hmac`/`hashlib.sha256` |

### 11. Estrategia de pruebas

| Nivel | Qué | Dónde |
|---|---|---|
| Unitarias puras | Pausas, reintentos, caché, planificador con los números del REQ y sus límites (exactamente 20%, exactamente 10 consultas, 7 días justos) | `tests/test_t6x_*.py` |
| Escenarios | Un `scenario("A1")`… por escenario y variante (matriz) | Core y Worker |
| Contrato | CTR-24 con `TestClient` (Core) y con un servidor falso (Worker); la misma batería del repositorio en memoria y PostgreSQL | Ambos repos |
| Extracción | Páginas **sintéticas** en el repo; las guardadas por la PoC-A se prueban en la PC de Jesús con `oip-worker probar` | Worker |
| Punta a punta | Worker contra un sitio sintético local (`http.server` en 127.0.0.1) + `oip-ingesta` en memoria: A7, A8, A10, A1 con reloj falso | Worker |
| Host | A6 (a) a (c) con el runbook; primer recorrido real | T71 (Jesús) |

### 12. Tabla de ADR

| ADR | Tema | Este diseño |
|---|---|---|
| ADR-002 | Scrapy | **Precisada** por DEC-352 (T67): el Worker no usa Scrapy; arquitectura v2.4 |
| ADR-003, ADR-016 | Playwright; escalera de acceso; stealth apagado | Respeta |
| ADR-005 | Producto ≠ publicación | Respeta |
| ADR-010 | Scrapyd + cola en Postgres | **Toca:** cola propia en Postgres (respeta); Scrapyd no se usa en la fase 1 (el Worker toma trabajos) |
| ADR-017 | La IP de casa nunca consulta | **Toca:** precisada por DEC-348 (fase 1); se actualiza en la arquitectura v2.3 |
| ADR-020 | `BrowserRenderer` | Respeta (solo Playwright) |
| ADR-022 | Core + Worker remoto, dos repos | **Toca:** el Worker vive en la PC en la fase 1 y en el VPS en la fase 2; dos repos y Core sin spiders se respetan |
| ADR-023 | Consulta responsable | Respeta (con los controles extra de la fase 1) |
| ADR-024 | `modo_red` y firewall en casa | **Toca:** en la fase 1 el Worker sale directo desde la PC; Rocky sigue denegado |
| ADR-027 | Contratos versionados y bandeja | **Toca:** `schedule` pasa a "el Worker toma trabajos"; bandeja de salida en el Worker se respeta |
| ADR-028 | Migraciones | Respeta (MIG-0009 con bajada y prueba) |

Los cambios a ADR-010, 017, 022, 024 y 027 van en la arquitectura **v2.3** en este mismo PR (DEC-349 1).

## Risks / Trade-offs

- **IP de casa (R-A1):** aceptado por Jesús; la primera pausa detiene el comercio hasta que él autorice.
- **Windows:** Playwright y Scrapy corren en Windows; si Twisted da problemas, el Worker usa el reactor `asyncio` (lo comprueba T67).
- **El Worker toma trabajos:** latencia de hasta el intervalo de sondeo (10 s, configurable); a cambio, ningún puerto de entrada en casa ni en el VPS salvo WireGuard.
- **Cambios de página:** la bitácora cuenta errores de extracción por comercio; la PoC-A deja las muestras para reproducir.

## Migration Plan

1. T64 sube la configuración a "3" (la "1" y la "2" se siguen leyendo).
2. T65 escribe MIG-0009 con bajada.
3. T66: Jesús crea `oip_ingesta_token` y arranca `oip-ingesta` en 127.0.0.1:8481.
4. T67/T68: Jesús instala el Worker en su PC, abre el túnel y corre la PoC-A 7 días.
5. T69/T70: Jesús activa `homedepot` y después `amazon` en la configuración.
6. Vuelta atrás: detener el Worker y `oip-ingesta`; bajar MIG-0009; B y C siguen con carga por archivo.

## Open Questions

Ninguna bloquea. Para la fase 2: contratar el VPS (DEC-119, DEC-127) e instalar WireGuard en Rocky.
