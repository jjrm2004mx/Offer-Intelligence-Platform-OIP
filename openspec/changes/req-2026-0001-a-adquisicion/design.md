# Design

## Context

Primer cambio de la parte A del REQ-2026-0001 **v2.11** (DEC-347): adquisición de **Home Depot** (en línea y por sucursal) y de la **ficha de Amazon**. Lo que ya está en `main`: la parte B completa (contrato de ingesta 3.1, cargador con validación, identificación, idempotencia y evaluación al final de la carga; TAB-01 a TAB-12) y la parte C (tablero, API, viajes, avisos con `oip-avisos` en Rocky, puerto `ReConsulta` con `ReConsultaSinParteA`).

Decisiones de Jesús del 2026-12-15: **DEC-347** (alcance), **DEC-348** (fase 1: el Worker corre en su máquina personal y consulta con la IP de casa; fase 2: VPS) y **DEC-349** (lote de 16, citado aquí como "DEC-349 n"). Proceso ligero (DEC-349 7): tareas de 8 a 16 h, 1 tarea = 1 PR; las implementa Claude en un hilo por tarea, con autorrevisión y PR para G4 (proceso del 2026-12-14).

**Actualización del 2026-12-16 (DEC-355, §13):** la PoC-A (T68) se cerró con un hallazgo: Home Depot responde 403 al Worker después de la primera página, con `http` y con `browser`. Para Home Depot en la fase 1 manda el **esquema mixto** de §13 (descubrimiento con Claude in Chrome en el navegador de Jesús hacia una página local del Worker, seguimiento por ID con SerpApi); la consulta directa del Worker queda en espera. Lo que §1, §3, §5 y el CMP-70 dicen del descubrimiento y la ficha de Home Depot por consulta directa queda **en espera**, sin borrarse.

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
| CMP-82 | `oip-worker/oip_worker/descubrimiento/` *(DEC-355, T69)* | Página local en `127.0.0.1` (CTR-35 §2), `descubrimiento.toml`, estado de la corrida (`nao`, páginas de hoy, `ALTO`) en SQLite, validación del JSON y paso a la bandeja; entrega con `POST /v1/descubrimientos` | Consultar comercios (salvo robots.txt por `consulta/robots.py`); escuchar fuera de `127.0.0.1`; guardar HTML o cookies | CMP-68 |
| CMP-83 | `oip-worker/oip_worker/consulta/serpapi.py` *(DEC-355, T69)* | `TRACK` de Home Depot por `item_id` con `home_depot_product` y `store_id`; traduce a contrato 3.1 (§13.4); presupuesto diario y mensual; llave en un archivo de la PC fuera del repo | Llave en código, logs o pruebas; `float` en montos; pasar del presupuesto | CMP-68, CMP-69 |
| CMP-84 | `oip/ingesta/descubrimientos.py` y `oip/persistencia/descubrimiento/` *(DEC-355, T77)* | `POST /v1/descubrimientos`: guarda páginas y productos descubiertos (TAB-28, TAB-29), aplica el filtro previo (A7) y crea los `TRACK` dentro del tope de SerpApi; aviso 🛑 `DESCUBRIMIENTO_ALTO`; lectura para el tablero | Clientes HTTP; evaluar sin observación | CMP-64, CMP-66 |
| CMP-65 | `oip/ingesta/app.py` | Servicio FastAPI `oip-ingesta` (CTR-24): token por servicio, tomar trabajo, entregar resultado; un resultado `ok` va a `cargar(...)` como un JSON Lines de un renglón con `recordType: observation`; `blocked`/`error` solo a la bitácora; aplica CMP-60 y CMP-61 al recibir | Clientes HTTP; consultar comercios | CMP-64, cargador |
| CMP-66 | `oip/adquisicion/servicio.py` | `tick(ahora)`: planifica, barre lo atascado, revisa pausas, detecta Worker caído (sin latido en `worker_silence_minutes`) y deja avisos 🛑 para `oip-avisos` | Reglas propias | CMP-60 a CMP-64 |
| CMP-67 | `oip/viajes/reconsulta.py` (extiende) | `ReConsultaPorParteA`: encola un `RECHECK` sin caché, con prioridad, y espera su resultado hasta `recheck_timeout_s`; si no llega, `ResultadoReConsulta` fallido (C8 sigue igual) | Clientes HTTP | CMP-64 |
| CMP-68 | `oip-worker/oip_worker/nucleo/` | Verificador de identidad por fase (A6 b), cliente de ingesta (`urllib`), bandeja de salida en SQLite `PENDIENTE → ENTREGADO` (DEC-175), latido, ciclo "tomar → consultar → entregar" | Consultar sin verificar; guardar cookies | CTR-24 |
| CMP-69 | `oip-worker/oip_worker/consulta/` | Limitador por dominio (6/min, 1 a la vez, 10-15 s; A1), timeouts 30/60 s, robots.txt, detector de bloqueo (S-19), `BrowserRenderer` con Playwright (stealth nunca) | Stealth, CAPTCHA | CMP-68 |
| CMP-70 | `oip-worker/oip_worker/spiders/homedepot.py` | **En espera (DEC-355).** Descubrimiento y ficha de Home Depot por consulta directa. En la fase 1 lo reemplazan CMP-82 y CMP-83 (§13) | Decidir identidad u oportunidad | CMP-69 |
| CMP-71 | `oip-worker/oip_worker/consulta/keepa.py` *(DEC-359; antes `spiders/amazon.py`)* | Ficha de Amazon por la API de Keepa: por ASIN, GTIN o marca + modelo, con historial (A10; §14) | Abrir páginas de Amazon, comprar, iniciar sesión | CMP-69 |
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

*(DEC-359: la ficha sale de la API de Keepa, no de abrir la página; el detalle está en §14.)*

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
  amazon: {every_hours: 6}   # DEC-359: + source {via: keepa, history_days: 90} (§14)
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
| CTR-24 | API de `oip-ingesta` v1 (spec en los dos repos, DEC-174) | `Authorization: Bearer <token>`; `POST /v1/trabajos/tomar` → `200 {crawlJobId, kind, retailer, target, storeCode, prefilter, deadlineAt, accessMode}` o `204` (`crawlJobId` es el UUID del trabajo como texto; `accessMode`, el escalón del comercio, o `null`); `POST /v1/resultados` `{crawlJobId, outcome, durationMs, accessMode, errorCode?, observations: [contrato 3.1], candidates: [url]}` → `200 {accepted, rejected: [{idempotencyKey, reason}]}`; `POST /v1/latido {phase, host}` → `200` o `409 IDENTIDAD` (A6 b). Enteros JSON sin `.0` (DEC-248); montos como texto decimal. *(T66)* Otros códigos: `401` sin cuerpo, `404` trabajo desconocido, `413` cuerpo de más de 4 MiB, `422 {error, field}` cuerpo fuera del contrato (campos de más incluidos), `503` sin configuración activa o sin base. Un resultado para un trabajo que ya no está `TOMADO` ni `PENDIENTE` es una repetición: responde lo mismo, con los recibos de TAB-25, sin contar otra consulta. Los `errorCode` sin consulta (`ROBOTS_PROHIBE`, `COMERCIO_DESCONOCIDO`, `ACCESO_NO_PERMITIDO`, `SIN_EXTRACTOR`, `SIN_URL`, `URL_FUERA_DE_DOMINIO`) van solo con `ERROR`, quedan en la bitácora y no cuentan en la tasa ni en el tope diario ni se reintentan. *(DEC-355, T77)* Agrega, sin romper la v1: `POST /v1/descubrimientos`, `accessMode: "api"` en `resultados` y los códigos de SerpApi (§13.3). *(DEC-359, T70)* v1.2: `product` e `historyDays` en `tomar` (§14.2) |
| CTR-25 | `RepositorioAdquisicion` (Protocol) | `tomar(retailer, ahora)`, `crear_trabajos`, `cerrar(job, outcome, ahora)`, `reintentar`, `barrer(ahora)`, `consultas_ultima_hora(retailer, ahora)`, `pausas(retailer)`, `guardar_pausa`, `autorizar`, `ultimo_dato(listing)`, `latido`, `avisos_pendientes`; misma batería para memoria y PostgreSQL |
| CTR-26 | Tablas TAB-21 a TAB-25 | §7 |
| CTR-27 | CLI | `oip ingesta servir`; `oip adquisicion tick --ahora <ISO>`; `oip adquisicion autorizar <comercio>`; `oip adquisicion estado`. *(DEC-359, T70)* `oip keepa borrar [--confirmar]` (§14.4) |
| CTR-28 | CLI del Worker | `oip-worker correr` (ciclo), `oip-worker poc-a`, `oip-worker probar --pagina <archivo>` (extrae de una página guardada, sin red). *(DEC-355, T69)* `oip-worker descubrimiento servir` (página local), `oip-worker descubrimiento reanudar --por <nombre>` (quita un `ALTO`), `oip-worker descubrimiento estado` (JSON) y `oip-worker probar --serpapi <respuesta.json>` (traduce una respuesta guardada de SerpApi, sin red). *(DEC-359, T70)* `oip-worker keepa consultar --codigo <GTIN>` (qué ficha da Keepa por código; no entrega nada), `oip-worker keepa borrar [--confirmar]` (lo de Keepa en la bandeja) y `oip-worker probar --keepa <respuesta.json>` (sin red) |
| CTR-35 *(DEC-355)* | Descubrimiento v1: JSON de formato fijo y página local (spec en los dos repos, DEC-174) | `docs/contratos/ctr-35-descubrimiento-v1.md`; resumen en §13.2 |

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

### 13. Esquema mixto para Home Depot en la fase 1 (DEC-355)

#### 13.1 Topología

```mermaid
flowchart LR
    subgraph PC["PC de Jesús (fase 1)"]
        CH["Claude in Chrome<br/>(tarea programada de Jesús)"]
        PL["Página local del Worker<br/>127.0.0.1:8491 (CMP-82)"]
        W["oip-worker<br/>bandeja + ciclo"]
        SA["Cliente SerpApi (CMP-83)"]
    end
    HD["homedepot.com<br/>(páginas de ofertas)"]
    SAPI["serpapi.com"]
    subgraph ROCKY["Rocky (Core)"]
        I["oip-ingesta<br/>/v1/descubrimientos, /v1/trabajos, /v1/resultados"]
        Q[("oip-db<br/>TAB-28/29 descubiertos, cola")]
        B["Cargador + motor (parte B)"]
        T["Tablero"]
    end
    CH -->|"1 página por categoría por hora"| HD
    CH -->|"pide la corrida y entrega JSON (CTR-35)"| PL
    PL --> W
    W -->|"túnel SSH"| I
    I --> Q
    I -->|"TRACK"| W
    W --> SA -->|"home_depot_product, store_id 1034"| SAPI
    SA -->|"observación 3.1"| W
    I --> B
    Q --> T
```

1. **Descubrir:** a cada hora, Claude in Chrome abre `GET /descubrimiento` (o `corrida.json`), abre solo las URLs que le da, lee las tarjetas y manda **un documento por página** (`POST /descubrimiento/pagina`). Al primer bloqueo manda `ALTO` y termina.
2. **Entregar:** el Worker valida (CTR-35), guarda en la bandeja y entrega con `POST /v1/descubrimientos`.
3. **Guardar y elegir:** el Core guarda la página y los productos (catálogo de descubiertos, visibles en el tablero), aplica el **filtro previo** (A7: descuento anunciado ≥ `prefilter_min_discount_pct`, marca de la lista cuando exista, `categoria_oip` acordada) y crea `TRACK` para los que pasan, dentro del tope diario de SerpApi.
4. **Seguir:** el Worker toma el `TRACK`, consulta SerpApi y entrega con `POST /v1/resultados` una observación 3.1 por tienda (§13.4). El cargador de la parte B identifica (UPC → RN-013) y evalúa, como cualquier observación.

#### 13.2 Descubrimiento (CTR-35; CMP-82)

- El JSON tiene formato fijo y **no depende de la fuente** (`fuente: navegador | api`).
- El Worker lleva el estado (no la fuente): `nao` por categoría, páginas por corrida y por día, `ALTO`. La fuente solo abre lo que la página le dice.
- Ritmo inicial (en `descubrimiento.toml`, lo edita Jesús): 9 a 21 h, 1 página por categoría por corrida, 30 s entre páginas, 20 por corrida, 130 al día en total (**< 300**, tope de la fase 1).
- robots.txt: el Worker lo lee una vez al día y solo ofrece URLs permitidas.
- `ALTO` (CAPTCHA, acceso negado, página en blanco, error, tienda distinta) detiene **todo** el descubrimiento del comercio hasta `oip-worker descubrimiento reanudar --por <nombre>`, y el Core avisa 🛑.
- Productos de categorías sin `category` de OIP (`categoria_oip = ""`) se guardan y se ven, pero **no** pasan a `TRACK` ni se evalúan (registro §10).

#### 13.3 Cambios a CTR-24 (v1, sin romper; T77 en el Core, T69 en el Worker)

- **`POST /v1/descubrimientos`**: cuerpo = el documento de CTR-35 más, por producto, `urlCanonica` (`https://www.homedepot.com/p/<itemId>`) y, por página, `categoriaOip` (texto o `null`) e `idempotencyKey` = `<comercio>|<pagina.url>|<vistoEn al minuto>`. Respuesta `200 {"aceptados": N, "nuevos": N, "aTrack": N, "rejected": [{"itemId", "reason"}]}`. Repetido → misma respuesta, sin volver a contar. Mismos `401`/`413`/`422`/`503` que `resultados`. Un `ALTO` deja una fila en la bitácora (`outcome: BLOQUEADA`, `access_mode: navegador`, sin trabajo) y un aviso 🛑 `DESCUBRIMIENTO_ALTO`; **no** abre pausa del comercio (el `TRACK` por SerpApi no pasa por la IP de casa).
- **`accessMode: "api"`** en `resultados` para los `TRACK` resueltos con SerpApi (`extractionMethod: "serpapi:home_depot_product"`). Esas consultas **no** cuentan en la tasa de bloqueo, el tope diario ni el horario de la fase 1 (RN-010 v4 §4.6); sí en la bitácora.
- **`errorCode` nuevos:** `API_LIMITE` (SerpApi 429 o cuenta sin búsquedas; `ERROR`, consulta hecha), `API_ERROR` (respuesta de error o 5xx de SerpApi; `ERROR`), `PRESUPUESTO_AGOTADO` (el Worker no llamó; `ERROR`, **sin consulta**: no se reintenta, el planificador lo vuelve a crear al día siguiente). `NO_ENCONTRADA` sigue igual (producto que ya no existe: `OK` sin observaciones).
- `tomar` no cambia. El Core **no** crea `DISCOVER` para un comercio con descubrimiento por fuente externa (configuración, §13.5).

#### 13.4 Seguimiento con SerpApi (CMP-83)

Una llamada `engine=home_depot_product`, `product_id=<itemId>`, `store_id=<storeCode del trabajo>`, `delivery_zip` de la tienda. La respuesta se lee con `parse_float=Decimal` (SerpApi manda `449.0` como número) y se traduce a contrato 3.1:

| Contrato 3.1 | Desde SerpApi (`product_results`) |
|---|---|
| `retailerCode`, `storeCode` | `homedepot`, el `storeCode` del trabajo (`1034`) |
| `productUrl` | URL canónica `https://www.homedepot.com/p/<product_id>` |
| `title`, `brand`, `model`, `gtin` | `title`, `brand.name`, `model_number`, `upc` (el cargador valida el dígito verificador) |
| `category` | La `categoria_oip` que el Core mandó en el `target` del trabajo |
| `price.current`, `price.was` | `price`; `promotion.original` (o `null`), como texto decimal con 2 decimales |
| `isClearance` | `true` si `promotion.type` es de liquidación (`Clearance`); `Special-Buy` y `New-Lower-Price` quedan en `evidence.promotionType` |
| `availability` | Por tienda (`purchaseMode: tienda`): `stock_information.store_stock` > 0 → `in_stock` con `quantity` y `scope: store`; 0 → `out_of_stock`; sin dato → `unconfirmed` |
| `seller`, `condition`, `blocked`, `extractedAt` | `comercio`, `new`, `false`, la hora de la respuesta |

Presupuesto en `parametros.toml` del Worker (`[serpapi] mensual = 250`, `diario = 8`): al llegar al tope del día o del mes no llama y entrega `PRESUPUESTO_AGOTADO`. Ritmo: el limitador de CMP-69 con el dominio `serpapi.com`. La llave en `%USERPROFILE%\oip-worker\serpapi.key` (solo el usuario), ruta en `worker.toml`; nunca en logs, pruebas ni el repo. Las pruebas usan las respuestas guardadas en `informes/parte-a/muestras/` (fuera del repo) copiadas como fixtures **sintéticos recortados**, sin la llave ni los `search_metadata` con URLs firmadas.

#### 13.5 Lado del Core (T77; CMP-84)

- **TAB-28 `discovery_page`** (página vista: comercio, categoría, URL, `nao`, tienda, `seen_at`, estado, motivo, fuente, `idempotency_key`) y **TAB-29 `discovered_item`** (comercio, `item_id`, modelo, nombre, precio anterior y actual de la última vez, categoría, `categoria_oip`, tienda, primera y última vez visto, veces visto, `listing` cuando ya tiene observación). Migración: **la siguiente libre** al implementar T77 (si T72 de la parte D aún no entró, T77 toma la 0010 y D se renumera, como DEC-352). Sin HTML, cookies ni IP.
- **Configuración** (versión siguiente de CTR-23; la cambia el PR de T77, y `access_mode`/`active` los cambia **solo Jesús**, DEC-195): `acquisition.discovery.homedepot.source: external` (el planificador no crea `DISCOVER`), `acquisition.tracking.homedepot: {via: serpapi, daily_cap: 8, store_codes: ["1034"]}` y `retailers.homedepot.access_mode: api` (G5 de Jesús al activar).
- **Planificador:** `TRACK` por SerpApi en este orden y hasta `daily_cap`: (1) descubiertos nuevos que pasan el filtro previo y no tienen observación; (2) publicaciones con oportunidad abierta cuyo último dato tiene 24 h o más; (3) las demás seguidas, de la más vieja a la más nueva. `RECHECK` de la parte C también va por SerpApi, sin caché y por encima del tope diario de `TRACK` (pero dentro del presupuesto del Worker).
- **Tablero:** una lista de "Descubiertos" (los que llegan al descuento mínimo vigente, hasta 500 **de cada comercio**, DEC-381 y DEC-382; descuento anunciado, si ya tiene seguimiento) por la API de solo lectura.

#### 13.6 Qué no cambia

El cargador de la parte B, la identificación (RN-013) y la evaluación; la cola, las pausas y el latido; A6 (solo el Worker en la PC autorizada entrega; la página local verifica identidad); RN-010 §4.1 a §4.4 para la consulta directa, cuando se retome.

## Risks / Trade-offs

- **IP de casa (R-A1):** aceptado por Jesús; la primera pausa detiene el comercio hasta que él autorice.
- **Windows:** Playwright y Scrapy corren en Windows; si Twisted da problemas, el Worker usa el reactor `asyncio` (lo comprueba T67).
- **El Worker toma trabajos:** latencia de hasta el intervalo de sondeo (10 s, configurable); a cambio, ningún puerto de entrada en casa ni en el VPS salvo WireGuard.
- **Cambios de página:** la bitácora cuenta errores de extracción por comercio; la PoC-A deja las muestras para reproducir.
- **Esquema mixto (DEC-355):** depende de que Jesús deje la PC y Chrome abiertos en el horario; si Chrome falla, no hay descubrimiento pero sí seguimiento. SerpApi Free (250 al mes) cubre solo unos 8 productos al día; subir de plan es de Jesús. SerpApi es un tercero: sus términos se revisan como los de un comercio (RN-010 §4.4) y un cambio de su formato se detecta con `oip-worker probar --serpapi`.

## Migration Plan

1. T64 sube la configuración a "3" (la "1" y la "2" se siguen leyendo).
2. T65 escribe MIG-0009 con bajada.
3. T66: Jesús crea `oip_ingesta_token` y arranca `oip-ingesta` en 127.0.0.1:8481.
4. T67/T68: Jesús instala el Worker en su PC, abre el túnel y corre la PoC-A 7 días.
5. T69/T70: Jesús activa `homedepot` y después `amazon` en la configuración.
6. Vuelta atrás: detener el Worker y `oip-ingesta`; bajar MIG-0009; B y C siguen con carga por archivo.

## Open Questions

Ninguna bloquea. Para la fase 2: contratar el VPS (DEC-119, DEC-127) e instalar WireGuard en Rocky.

### 14. Ficha de Amazon por Keepa (DEC-359; T70)

**Flujo.** El planificador crea un `AMAZON` por producto confirmado cada 6 h; el Worker lo toma, le pregunta a Keepa y entrega la ficha de hoy y, si hace falta, el historial; el cargador de la parte B los guarda y reevalúa las oportunidades abiertas (§3.2.5). El Core no sale a Internet.

#### 14.1 Configuración

`acquisition.amazon.source: {via: keepa, history_days: 90}` (opcional; `history_days: null` = sin historial). Con ella, `amazon` activo exige `access_mode: api`, y `api` en `amazon` exige la fuente. Como toda API de terceros, no usa el horario ni el tope de la fase 1 (RN-010 v4 §4.6). 90 días = los 60 del precio habitual más los 30 de la tendencia (RN-002, RN-004). No hay tope diario propio: lo limitan los tokens del plan.

Un producto con un `AMAZON` creado en las últimas `every_hours` no recibe otro, aunque siga sin ficha: sin coincidencia, o con un dato viejo de Keepa, el planificador lo pediría en cada vuelta.

#### 14.2 CTR-24 v1.2 (compatible con v1.1)

`POST /v1/trabajos/tomar` agrega dos campos, `null` salvo en `AMAZON`:

- `product`: `{gtins: [texto], brand, model, category, listingUrl}`. `listingUrl` es la ficha ya conocida del producto, o `null`.
- `historyDays`: los días de historial que faltan: `history_days` si el producto nunca se leyó por Keepa; los días sin lectura si la última es de antier o antes; si no, `null`.

La respuesta usa `POST /v1/resultados` sin cambios.

#### 14.3 Qué ficha y qué datos

1. Con `listingUrl`, por su ASIN; si ya no es válida o no hay, por GTIN; si nada coincide, por marca + modelo con coincidencia exacta de los dos. Por GTIN se descartan las fichas padre, las de otra marca y los paquetes (salvo con el modelo exacto); entre varias gana la del modelo exacto y después la que más se vende. Sin coincidencia: `OK` con `NO_ENCONTRADA` y sin observación.
2. **Hoy** (`extractionMethod: keepa:product`): `buyBoxPrice` es el botón de compra nuevo, sin envío; sin oferta o con un usado, `null`. `extractedAt` es la hora en que Keepa vio ese precio.
3. **Historial** (`keepa:history`): una observación por día calendario de Tijuana, con lo vigente al cierre del día. El motor solo usa la última de cada día (RN-002 v3).
4. La observación lleva el GTIN, la marca y el modelo **del producto de OIP**, para que el cargador la una al producto que la pidió.

#### 14.4 Borrado al cancelar

`oip keepa borrar` cuenta, y con `--confirmar` borra en una transacción: observaciones y recibos de `keepa:*`, las publicaciones que se quedan vacías y la copia de esas observaciones en `evaluation.input_snapshot`. Conserva las evaluaciones con sus referencias y canales calculados; `oip evaluacion recalcular` ya no coincide en las que usaron esos datos. Corre como dueño de la base: ningún rol de servicio gana permisos. Sin migración. En la PC, `oip-worker keepa borrar` hace lo mismo con la bandeja de salida.

### 15. Target, Walmart y Best Buy por SerpApi (DEC-365; T81)

**Flujo.** Igual que Home Depot, salvo el descubrimiento: no hay tarea de Chrome. El planificador crea un `DISCOVER` al día por categoría; el Worker lo resuelve con una búsqueda de SerpApi y entrega los productos por `POST /v1/descubrimientos` (CTR-35, `fuente: "api"`). De ahí en adelante, filtro previo, `TRACK` por ID y evaluación no cambian. El Core no sale a Internet.

- **Configuración:** `discovery.<c>.source: serpapi` (exige `tracking.sources.<c>`). Target, Walmart y Best Buy quedan con su tienda, 12 búsquedas al día y 4 reservadas para clientes; `active: false` y `access_mode: http` no cambian. Best Buy usa la 188 y no dice existencia: `unconfirmed` (DEC-368).
- **Tope:** cada `DISCOVER` gasta una búsqueda de `daily_cap`, antes que los `TRACK`, y nunca toca `client_reserve`. Va a la primera tienda de `store_codes`.
- **ID:** 9 dígitos en Home Depot y de 5 a 15 en los demás; en Target el enlace termina en `A-<itemId>`. MIG-0015 amplía el `CHECK` de TAB-29.
- **CTR-24 v1.3** (en el Worker): `DISCOVER` lleva `storeCode`; sin campos nuevos.
- **Encender uno** (G5 de Jesús): términos revisados, plan de SerpApi, `parametros.toml` del Worker con más presupuesto, y Configuración › Comercios (DEC-367). Pasos en el runbook, §1.21 y §1.22.

### 16. Target por su tarea de Chrome, con SerpApi de respaldo (DEC-379; T94)

**Flujo.** Una tarea de Chrome aparte lee las liquidaciones de Target y las entrega por `/descubrimiento/target` del Worker (CTR-35), con su archivo, su tienda, su `ALTO` y sus topes. SerpApi ratifica precios y cubre lo que la tarea no leyó.

- **Configuración:** `discovery.target.source: external` y `backup_from_hour` (0 a 23, opcional; exige `external` y `tracking.sources.<c>`). Se cambia en Configuración › Búsqueda automática.
- **Respaldo, por categoría** *(quitado en Target y Best Buy por DEC-382, §18; el código lo conserva como opción)*: desde esa hora local, el planificador crea un `DISCOVER` por cada categoría acordada de la que hoy no llegó una página `OK` leída por el navegador. Cubre dos casos: la tarea no corrió, o Target no tiene página de liquidación de esa categoría. Un `ALTO` y una página de SerpApi no cuentan como leídas.
- **Tope:** antes de esa hora, las búsquedas de esas categorías se apartan de `daily_cap`, para que los `TRACK` de la madrugada no las gasten; al llegar la página quedan libres.
- **Categoría:** una página sin `categoriaOip` no se la quita a un producto que ya la tenía en TAB-29; se filtra con la que tenía. Vale para todos los comercios.
- Sin migración, sin rutas nuevas en `oip-ingesta` y sin permisos nuevos.

### 17. Best Buy por su tarea de Chrome, con SerpApi de respaldo (DEC-380; T95)

Mismo flujo, respaldo y tope que Target (§16): `discovery.bestbuy.source: external` y `backup_from_hour: 12`, sin código, migración ni permisos nuevos en el Core. Lo propio está en el Worker:

- **Paginado:** Best Buy numera páginas (`cp=2`), no artículos. `nao` sigue contando artículos ya pasados (de 18 en 18, hasta la página 5: robots.txt prohíbe de la 6 a la 20, DEC-381) y `parametro_pagina` dice cómo se escribe la URL (CTR-35 §4).
- **URL:** `searchpage.jsp` con el código de la lista. La dirección del menú no cambia al pasar de página.
- **Qué queda fuera:** patrocinado, Open-Box, reacondicionado y lo que no se puede agregar al carrito. La tarjeta no dice el vendedor.
- **robots.txt:** si no permite esas direcciones o no se puede leer, el Worker no da páginas y queda SerpApi.

### 18. Solo ofertas con descuento (DEC-382; T97)

- **Filtro previo:** `anunciado > 0` y `anunciado >= discovery.<c>.prefilter_min_discount_pct`, sin mirar la categoría. El planificador y Descubiertos lo calculan con la configuración activa, no con el `passes_prefilter` guardado; ese campo queda como dato de cuando se vio.
- **Categoría de omisión:** `discovery.<c>.default_category`, opcional. Sin ella ni `categoriaOip`, el artículo se muestra en Descubiertos y no se crea su `TRACK`.
- **SerpApi:** sin `backup_from_hour` el planificador no crea `DISCOVER` para un comercio con `source: external`.
- **MIG-0020:** quita el `CHECK` que pedía categoría para pasar el filtro y da a `oip_lector` lectura de `worker_receipt` (para saber qué artículos vienen de un `REQUEST`). Sin tablas nuevas.
- **Artículos:** "De tus clientes" es lo que entregó un `REQUEST` y no se ha visto en una página de ofertas. API: `GET /articulos?origen=ofertas|clientes`; sin él, todos.

### 19. Primero lo que más dólares ahorra (DEC-383; T98)

- **Orden:** reemplaza el del punto (1) de §13.5. Los descubiertos sin observación salen de mayor a menor `price_was - price_current` y, a igual ahorro, de mayor a menor porcentaje. Los topes por comercio se aplican antes, sin cambios.
- **Entre comercios:** `planificar` junta los `TRACK` de descubiertos de todos los comercios en ese orden. Los demás `TRACK` (§13.5, puntos 2 y 3) van después.
- **La cola lo conserva:** los trabajos de una vuelta tienen el mismo `created_at` y el empate lo decidía el `id`, al azar. Ahora nacen con `next_attempt_at` un microsegundo aparte, siempre antes de `created_at`.
- Sin migración, configuración ni permisos nuevos.

### 20. Precio mínimo y máximo por comercio (DEC-384; T99)

- **Configuración:** `discovery.<c>.min_price` y `max_price`, montos en USD, opcionales; el mínimo no pasa del máximo. Se escriben en Configuración › Búsqueda automática; vacío = sin límite.
- **Filtro previo:** `cumple_filtro_previo` pide además que el precio actual esté en el rango. Lo usan la recepción, el planificador, Descubiertos y la vista previa. Lo ya confirmado se sigue como antes.
- Sin migración ni permisos nuevos. Una imagen anterior no lee una configuración que traiga estos valores: para volver atrás, antes se dejan vacíos.

### 21. Ofertas que ya no aparecen (DEC-385; T100)

- **Regla:** `persistencia/historico.py`. La vuelta de una categoría es la más atrasada de las últimas lecturas `OK` de cada `nao` en 14 días (TAB-28). Un descubierto es histórico si `last_seen_at` tiene más de `acquisition.offer_expiry_days` (vacío: 3) y es anterior a la vuelta, o si tiene más de 14 días.
- **Publicaciones:** pasan a histórico si todos sus descubiertos lo son y no tienen precio leído en esos días. Salen de las vigentes del tablero y de revisión manual; el historial las conserva.
- **Sin migración.** Una imagen anterior no lee una configuración con este valor: para volver atrás, antes se deja vacío.

### 22. Ofertas del día (DEC-388; T101)

- **Regla:** `PAGINAS_DEL_DIA` en `persistencia/historico.py`. Lo visto en una de esas páginas es histórico si `last_seen_at` no es de hoy en `general.timezone`. Un precio leído hoy mantiene activa su publicación.
- **Sin migración ni cambio de configuración:** la imagen anterior sirve para volver atrás.

### 23. Walmart por su tarea de Chrome (DEC-393; T104)

- **Worker:** igual que Best Buy (§17). La URL avanza con `page` (`nao_paso` 56, `nao_max` 560). El lector devuelve el código postal de la barra de entrega como tienda (`ZIP 91911`) y la última página de la lista.
- **Core:** `discovery.walmart` pasa a `source: external`, con `default_category` y mínimo de 25 %. Sin código, migración ni permisos nuevos.
