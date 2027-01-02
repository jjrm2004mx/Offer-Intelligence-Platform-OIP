# Tasks

Tareas del primer cambio de la parte A del REQ-2026-0001 v2.11 (`req-2026-0001-a-adquisicion`): Home Depot y ficha de Amazon. Desde DEC-355 (2026-12-16), Home Depot va por el esquema mixto de `design.md` §13 (T69, T77, T78). **1 tarea = 1 PR**, de **8 a 16 h** (proceso ligero, DEC-349 7; excepción a DEC-228 solo para la parte A). Cada tarea dice qué construye de `design.md` (`CMP`, `CTR`, `MIG`, `TAB`, `RNF`). Numeración del proyecto: **T64** en adelante, hitos desde **H24**. Las tareas del Worker van en el repo `oip-worker` con `Refs: jjrm2004mx/Offer-Intelligence-Platform-OIP#2` (DEC-174).

## Cómo se implementa una tarea

Cada tarea la implementa Claude en un hilo propio: lee `CLAUDE.md`, la tarea, las secciones de `design.md` que cita y las specs de sus escenarios; trabaja en `tarea/T<NN>-<tema>` desde `main`; deja en verde `ruff check .`, `ruff format --check .`, `pytest` (con integración contra TimescaleDB), `bash scripts/check-egress.sh src` y `openspec validate --all --no-interactive`; abre el PR para G4 de Jesús. **Ninguna prueba consulta un comercio** (DEC-194): páginas sintéticas en el repo; las páginas reales guardadas por la PoC-A solo se usan en la PC de Jesús con `oip-worker probar`. Lo que pasa en Rocky o en la PC de Jesús se corre por Remote Control con su aprobación, sin dejar basura ni usar puertos ocupados.

## Hitos y ruta crítica

| Hito | Resultado comprobable | Tareas |
|---|---|---|
| H24 Reglas y cola en el Core | La configuración "3" carga; pausas, reintentos, caché y prioridad cumplen A2 a A5 minuto a minuto; la cola guarda y barre trabajos | T64, T65 |
| H25 Ingesta | `oip-ingesta` corre en Rocky en 127.0.0.1:8481; un resultado sintético llega al cargador y dispara la evaluación (A8, A9, A11) | T66 |
| H26 Worker y PoC-A | El repo `oip-worker` existe; el Worker se niega a correr fuera de lo autorizado (A6 b); con un sitio sintético respeta el ritmo (A1); la PoC-A corre 7 días desde la PC de Jesús | T67, T68 |
| H27 Home Depot y Amazon | Observaciones reales de Home Depot (por sucursal, esquema mixto de DEC-355) y fichas de Amazon llegan al Core y se evalúan (A7, A8, A10); piloto de 7 días | T69, T77, T78, T70 |
| H28 Punta a punta | La re-consulta de C usa la parte A; pruebas de host A6; primer recorrido real con aviso | T71 |

**Orden:** T64 → T65 → T66 → T67 → T68 → (T69 ∥ T77) → T78 → T70 → T71. T67 puede empezar en paralelo con T65 (solo necesita CTR-24). **T68 se cerró con el hallazgo del 403** (DEC-355): no hubo 7 días de PoC-A. **T69 (Worker) y T77 (Core) van en paralelo** después de G3 de DEC-355; **T78 es el piloto de 7 días** con Home Depot activo; T70 y T71 esperan el piloto. Total: **10 tareas, 122 h** de trabajo más los 7 días del piloto.

**Definition of Done común:** comportamientos con prueba en verde (`scenario("<ID>")` según la matriz); ruff limpio; egress en verde; `openspec validate` en verde; sin secretos ni datos personales; sin `float` en montos; ninguna prueba abre la red hacia afuera de 127.0.0.1; ningún comercio consultado por Claude; commits con `Change: req-2026-0001-a-adquisicion` y `Refs: #2`; PR revisado y fusionado por Jesús (G4).

## 64. T64 — Configuración "3" y reglas puras de consulta responsable

- **Objetivo:** que los parámetros de RN-010 v3 y de la fase 1 salgan de la configuración y que pausas, reintentos, caché y planificador sean funciones puras con los números del REQ.
- **Capacidad:** `consulta-responsable`. **Escenarios:** A2 (a), (b), (c), A3, A4, A5.
- **Construye:** CMP-59, CMP-60, CMP-61, CMP-62, CMP-63, CTR-23 (design §4, §8), RNF-3.
- **Comportamientos esperados:** `schemaVersion` "3" exige `acquisition` y los campos nuevos de `retailers`; "1" y "2" siguen cargando sin ellos. `stealth: true` sin `stealth_g5` → error con la ruta. A2: 8/30 → pausa 24 h (fase 2) y `HASTA_AUTORIZAR` (fase 1); 5/30 → sigue; 2/4 → sigue; 2/10 exactamente 20% → sigue; 3/10 → pausa. A3: lunes 24 h, jueves 48 h, domingo `HASTA_AUTORIZAR`; un bloqueo a 7 días y 1 min de la reanudación vuelve a 24 h. A4: `ERROR` a +1, +5, +15 min y después `FALLIDO`; `BLOQUEADA` sin reintento. A5: 10:00 → a las 13:00 automática vigente, cliente no; `RECHECK` nunca. Planificador: prioridad `REQUEST` > `RECHECK` > `TRACK` > `DISCOVER`; seguimiento a las 24 h; tope de 300 publicaciones; en fase 1, nada fuera del horario y nada pasado el tope diario.
- **Pruebas:** `tests/test_t64_*.py` con `scenario("A2 (a)")`… y los límites.
- **Depende de:** —. **Estimación:** 12 h.

- [x] 64.1 Configuración "3" con sus validaciones y `config/oip-config.yaml` (comercios con `active: false`)
- [x] 64.2 Pausas, reintentos, caché y planificador puros con A2 a A5 en verde

## 65. T65 — MIG-0009, repositorio de adquisición y servicio del planificador

- **Objetivo:** guardar trabajos, bitácora, pausas, avisos y recibos, y que el `tick` planifique, barra y deje los avisos 🛑 que manda `oip-avisos`.
- **Capacidad:** `consulta-responsable`, `salida-de-red`. **Escenarios:** A6 (c) (parte automática: Worker sin latido → aviso, sin trabajos de respaldo).
- **Construye:** CMP-64, CMP-66, MIG-0009, TAB-21 a TAB-25, CTR-25, CTR-26, CTR-27 (`tick`, `autorizar`, `estado`), extensión de `oip.avisos` (mensaje 🛑 de pausa, Worker caído e identidad, guía §10).
- **Comportamientos esperados:** transiciones condicionales (dos tomas simultáneas no toman el mismo trabajo); barrido re-encola `TOMADO` vencido; `autorizar` registra quién y cuándo y reanuda; sin latido en 30 min → un aviso `WORKER_CAIDO` (no se repite mientras siga caído); `oip-avisos` envía los avisos pendientes de TAB-24 y los marca. Bajada de MIG-0009 limpia.
- **Pruebas:** batería del repositorio en memoria y PostgreSQL; servicio con reloj falso; migraciones (subida, bajada, permisos de roles).
- **Depende de:** T64. **Estimación:** 14 h.

- [x] 65.1 MIG-0009 y el repositorio con su batería en memoria y PostgreSQL
- [x] 65.2 Servicio del planificador, CLI y avisos 🛑 por `oip-avisos`

## 66. T66 — Servicio `oip-ingesta` en Rocky

- **Objetivo:** que el Worker tome trabajos y entregue resultados, y que cada observación pase por el cargador de la parte B y dispare la evaluación.
- **Capacidad:** `adquisicion-home-depot`, `ficha-de-amazon`. **Escenarios:** A8, A9 (a), A9 (b), A10 (lado del Core), A11 (regresión de la carga por archivo).
- **Construye:** CMP-65, CMP-73, CTR-24, CTR-27 (`ingesta servir`), RNF-1, RNF-4.
- **Comportamientos esperados:** token inválido → 401 sin detalle; `tomar` respeta pausas y prioridad; `resultados` con `OK` carga las observaciones (A8: `in_stock_confirmed` con carrito, `unconfirmed` sin él; A9 a y b como en el cargador; A10: 300, 9 y 8,500 en `amazon_listing_observation` y reevaluación de lo abierto); `BLOQUEADA` y `ERROR` solo a la bitácora y a CMP-60/61; un rechazo del cargador queda en TAB-25 con `crawlJobId` + `idempotencyKey`; `3.0` en un entero se rechaza (DEC-248); un resultado repetido es idempotente; `latido` con fase o host distintos → 409 y aviso `IDENTIDAD`. Quadlet `oip-ingesta.container` en `127.0.0.1:8481` (revisar con `ss` antes), sin salida a Internet (regla como `oip-salida.sh`), secreto `oip_ingesta_token`, rol `oip_ingesta`; runbook §1.14.
- **Pruebas:** `TestClient` de FastAPI con repositorios en memoria y en PostgreSQL; gate de egress sin cambios; instalación en Rocky por Remote Control (sin basura, puerto libre).
- **Depende de:** T65. **Estimación:** 14 h.

- [x] 66.1 API v1 con sus pruebas de contrato y de escenarios
- [x] 66.2 Quadlet, secreto, rol, regla de salida y runbook; `oip-ingesta` activo en Rocky. Hecho 2026-12-16 (esquema 0009 aplicado con respaldo; 401, 409, salida negada y evidencia sin secretos)

## 67. T67 — Repo `oip-worker`: núcleo, limitador y verificador

- **Objetivo:** crear el Worker con todo lo que no depende de las páginas reales.
- **Capacidad:** `consulta-responsable`, `salida-de-red`. **Escenarios:** A1, A4 (lado del Worker), A6 (b) (parte automática).
- **Construye:** repo `jjrm2004mx/oip-worker` privado (DEC-349 8) con `CLAUDE.md`, gates (ruff, pytest, gate "solo `consulta/` habla con comercios"), spec de CTR-24 y CTR-28; CMP-68, CMP-69.
- **Comportamientos esperados:** sin `worker.toml` o con `phase`/`host` distintos no arranca y avisa por latido (A6 b); limitador: con 300 trabajos y reloj falso, nunca más de 6 por minuto ni 2 a la vez al mismo dominio, ≥ 50 min y ~62.5 min con pausas uniformes de 10 a 15 s (A1); timeout 30/60 s → `ERROR`; 403/429 o página de verificación → `BLOQUEADA`, sin reintento local; robots.txt se lee y respeta (sin excepción en la fase 1); bandeja SQLite reintenta la entrega si el Core no responde; Playwright con imágenes, fuentes y media bloqueadas y sin stealth; funciona en Windows (`py -3`, reactor `asyncio`).
- **Pruebas:** sitio sintético en `127.0.0.1` con `http.server`; servidor falso de `oip-ingesta`.
- **Depende de:** CTR-24 (T66 para la prueba de punta a punta). **Estimación:** 16 h.

- [x] 67.1 Repo, `CLAUDE.md`, gates y contratos
- [x] 67.2 Núcleo, limitador, detector de bloqueo y bandeja con A1 y A6 (b) en verde

## 68. T68 — PoC-A desde la PC de Jesús (7 días)

- **Objetivo:** medir el escalón de acceso y la tasa de bloqueo de Home Depot y Amazon y dejar las páginas de muestra para los spiders (DEC-044, DEC-349 9).
- **Escenarios:** ninguno (experimento). **Construye:** CMP-72, CTR-28 (`poc-a`).
- **Comportamientos esperados:** primero robots.txt (si prohíbe lo necesario, se detiene y lo reporta: G5); `http` y después `browser` sobre ~50 URLs por comercio al día, al ritmo de RN-010 y dentro del tope y el horario; a la primera pausa del Core se detiene hasta que Jesús autorice; guarda las páginas en una carpeta de la PC fuera del repo (sin cookies); informe en `/mnt/project-files/informes/parte-a/poc-a.md`: tasa por escalón y comercio, escalón elegido, URLs de descubrimiento y parámetros de URL canónica (DEC-349 15).
- **Quién:** Claude prepara por Remote Control y **Jesús la arranca** (el `CLAUDE.md` del Worker §2.1 prohíbe a Claude correr el Worker); Jesús deja la PC encendida 7 días. **Depende de:** T66, T67. **Estimación:** 6 h + 7 días.
- **Cierre (2026-12-16, DEC-355):** se cerró **con un hallazgo**, sin los 7 días. En dos pruebas cortas de Jesús (11:30 y 11:54 Tijuana; la 2.ª con las cookies en memoria de DEC-354) robots.txt y `/daily-deals` respondieron bien con `http` y `browser`, y **todas las demás páginas dieron 403 en menos de 1 s** con los dos escalones; el navegador de Jesús en la misma PC e IP sí entra. Ni `http` ni `browser` sirven sin stealth y `browser_stealth` (G5) se descartó (DEC-349 2). Informe fuera del repo: `informes/parte-a/poc-a.md`. URL canónica de Home Depot: `https://www.homedepot.com/p/<item_id>` (DEC-349 15). Amazon no se probó (T70). `access_mode` no se cambió.

- [x] 68.1 PoC-A lista y arrancada en la PC de Jesús (pruebas cortas del 2026-12-16)
- [x] 68.2 Informe con el escalón por comercio y las URLs: cerrado con el hallazgo del 403 (DEC-355); `access_mode` sin cambio

## 69. T69 — Home Depot en el Worker: página local, JSON de descubrimiento y SerpApi (DEC-355)

- **Objetivo:** que lo que Claude in Chrome ve en el navegador de Jesús llegue al Core con un formato fijo, y que el Worker siga cada producto por ID con SerpApi. **Repo:** `oip-worker`.
- **Capacidad:** `adquisicion-home-depot`, `salida-de-red`. **Escenarios:** A8 (equivalente en Home Depot, observación de SerpApi), A6 (b) (la página local verifica identidad).
- **Construye:** CMP-82, CMP-83, CTR-35 (lado del Worker), CTR-24 §13.3 (cliente), CTR-28 (`descubrimiento servir|reanudar|estado`, `probar --serpapi`); `descubrimiento.example.toml`; sección `[serpapi]` de `parametros.toml`; runbook "descubrimiento"; **prompt corto final** para la tarea de Claude in Chrome (abre la página local, abre solo las URLs que le da, entrega un JSON por página, se detiene al primer bloqueo), en el repo y en `informes/parte-a/`.
- **Comportamientos esperados:** página solo en `127.0.0.1` (puerto ocupado → no arranca); `Host`, `Origin` y token del formulario; identidad antes de aceptar; la corrida respeta horario, `activo`, topes por corrida y por día (`max_paginas_dia_total` < 300 o no carga) y robots.txt; documento fuera de la corrida → `FUERA_DE_CORRIDA` sin avanzar `nao`; `VACIA` → `nao` = 0; `ALTO` detiene todo el comercio hasta `reanudar`; campos de más, montos como número, `itemId` mal formado o "From" → rechazo con su código; bandeja y `POST /v1/descubrimientos` con reintento; `TRACK` con SerpApi traduce a 3.1 (§13.4) con `Decimal`, `accessMode: api`, presupuesto diario y mensual (`PRESUPUESTO_AGOTADO` sin llamar), `API_LIMITE`/`API_ERROR`; la llave nunca sale en logs ni errores; gate de red: solo `consulta/` sale (SerpApi incluido).
- **Pruebas:** servidor local y cliente de prueba contra `127.0.0.1`; respuestas de SerpApi **sintéticas** con la forma de las muestras (sin llave ni URLs firmadas); servidor falso de `oip-ingesta`. Ninguna prueba llama a SerpApi ni a Home Depot. En la PC de Jesús, `oip-worker probar --serpapi` con las respuestas guardadas.
- **Depende de:** T68 (cerrada), G3 de DEC-355. **Estimación:** 16 h.

- [ ] 69.1 Página local, `descubrimiento.toml`, validación de CTR-35 y entrega a la bandeja y a `POST /v1/descubrimientos`
- [ ] 69.2 Cliente de SerpApi para `TRACK` con A8 (Home Depot) en verde y prompt corto final de Claude in Chrome

## 70. T70 — Ficha de Amazon por Keepa (DEC-359)

- **Objetivo:** referencia de precio y demanda de Amazon para cada producto confirmado, con historial desde el primer día. **Repos:** `oip-worker` y el Core.
- **Capacidad:** `ficha-de-amazon`. **Escenarios:** A10.
- **Construye:** CMP-71, CTR-24 v1.2 en los dos repos, `acquisition.amazon.source`, `oip keepa borrar`, `[keepa]` en el Worker, `keepa consultar`, `keepa borrar` y `probar --keepa`; design §14.
- **Comportamientos esperados:** búsqueda por ASIN conocido, GTIN y, si no, marca + modelo con coincidencia exacta; A10: "300+", 9 vendedores, ranking 8,500 → 300, 9, 8,500; sin oferta nueva hoy → `buyBoxPrice: null`; sin coincidencia → `OK` sin observación y sin volver a pedirla antes de 6 h; historial de un dato por día que no se duplica; la hora es la del dato de Keepa; la llave nunca sale en logs ni errores; el borrado quita los datos de Keepa y conserva lo demás.
- **Pruebas:** respuestas de Keepa **sintéticas**. Ninguna prueba ni Claude llama a Keepa ni a Amazon. Para 70.2, Jesús corre `oip-worker keepa consultar` en su PC.
- **Depende de:** T77 (productos confirmados). **70.2** depende de que Jesús contrate Keepa y encienda Amazon (G5). **Estimación:** 16 h.

- [x] 70.1 Cliente de Keepa, historial y borrado con A10 en verde (respuestas sintéticas)
- [ ] 70.2 Lectura real de los 13 productos evaluados: qué ficha da cada código de barras y qué tan reciente es el precio; reevaluación

## 71. T71 — Re-consulta real, pruebas de host y primer recorrido completo

- **Objetivo:** cerrar el flujo de punta a punta y dejar la evidencia de A6.
- **Capacidad:** `salida-de-red`; parte C. **Escenarios:** A6 (a), (b), (c) (host); C8 con la re-consulta real (regresión).
- **Construye:** CMP-67; runbook "fase 1" (instalar, túnel, arrancar, autorizar, apagar) y "fase 2" (pendiente de VPS).
- **Comportamientos esperados:** `oip viaje reconsultar` encola `RECHECK` con prioridad y sin caché y usa el resultado; si no llega en `recheck_timeout_s`, "no se pudo confirmar" (C8); A6 (a) desde Rocky y desde el contenedor `oip-ingesta` a homedepot.com: bloqueado y registrado; A6 (b) Worker con otra fase u otro equipo: no consulta y avisa; A6 (c) Worker apagado: aviso y ninguna consulta desde Rocky; un día completo con descubrimiento, seguimiento, Amazon y al menos un aviso real.
- **Depende de:** T69, T70, T77. `RECHECK` de Home Depot va por SerpApi (design §13.5). **Estimación:** 12 h.

- [ ] 71.1 `ReConsultaPorParteA` con C8 en verde
- [ ] 71.2 Pruebas de host A6 con evidencia en el PR y primer día completo

## 77. T77 — Guardar lo descubierto en el Core (DEC-355)

- **Objetivo:** que los productos descubiertos y las fichas de SerpApi queden en el catálogo y se vean en el tablero. **Repo:** el Core.
- **Capacidad:** `adquisicion-home-depot`. **Escenarios:** A7 (filtro previo en el Core), A8 (observación de SerpApi por el cargador).
- **Construye:** CMP-84, CTR-24 §13.3 (servidor: `POST /v1/descubrimientos`, `accessMode: api`, códigos nuevos), TAB-28, TAB-29 y su migración (la siguiente libre), configuración siguiente de CTR-23 (§13.5), aviso 🛑 `DESCUBRIMIENTO_ALTO` (guía de estilo §10), lista "Descubiertos" en el tablero y la API de solo lectura.
- **Comportamientos esperados:** documento válido → página y productos guardados (último precio, veces visto); repetido → misma respuesta; `ALTO` → bitácora y aviso 🛑, sin pausa del comercio; A7: el taladro al 60.3% de marca de la lista pasa a `TRACK` y el del 30% no; `categoria_oip` vacía → se guarda y no pasa a `TRACK`; planificador sin `DISCOVER` para `source: external` y `TRACK` por SerpApi dentro de `daily_cap` y en el orden de §13.5; resultados con `accessMode: api` fuera de la tasa de bloqueo, del tope diario y del horario; la observación de SerpApi pasa por el cargador (identificación por UPC, evaluación) y enlaza el descubierto con su publicación; `PRESUPUESTO_AGOTADO` sin reintento. `access_mode` y `active` de Home Depot **no** los cambia el PR (los cambia Jesús, G5).
- **Pruebas:** `TestClient` con repositorios en memoria y PostgreSQL (TimescaleDB); migración con subida y bajada; planificador con reloj falso; gate de egress sin cambios. Migración en Rocky por Remote Control con respaldo y el OK de Jesús.
- **Depende de:** G3 de DEC-355 (en paralelo con T69). **Estimación:** 16 h.

- [x] 77.1 `POST /v1/descubrimientos`, TAB-28 y TAB-29, filtro previo (A7) y `TRACK` por SerpApi en el planificador
- [x] 77.2 Observación de SerpApi por el cargador (A8), aviso 🛑 `DESCUBRIMIENTO_ALTO` y lista "Descubiertos" en el tablero

## 78. T78 — Piloto de 7 días del esquema mixto (DEC-355)

- **Objetivo:** comprobar con datos reales que el descubrimiento y el seguimiento alcanzan, antes de T70 y T71.
- **Escenarios:** ninguno (piloto). **Quién:** Jesús activa Home Depot en la configuración (`active: true`, `access_mode: api`, G5), programa la tarea de Claude in Chrome con el prompt corto de T69 y la deja correr 7 días; Claude prepara el informe con la bitácora y el catálogo (sin consultar comercios).
- **Se mide:** páginas por día y `ALTO` (con su motivo); productos nuevos y repetidos por categoría; cuántos pasan el filtro previo; búsquedas de SerpApi usadas contra el presupuesto; coincidencia de precio entre descubrimiento y SerpApi; oportunidades y avisos que salieron. Con eso Jesús decide el plan de SerpApi y si suma categorías a PAR-04.
- **Depende de:** T69, T77. **Estimación:** 4 h + 7 días.

- [ ] 78.1 Home Depot activo y la tarea de Claude in Chrome programada (Jesús)
- [ ] 78.2 Informe de 7 días en `informes/parte-a/piloto.md` con la recomendación de plan y categorías

## 81. T81 — Target, Walmart y Best Buy listos y apagados (DEC-365)

- **Objetivo:** que encender un comercio más sea una decisión de Jesús y no un desarrollo. **Repos:** `oip-worker` y el Core.
- **Construye:** lectores de SerpApi en el Worker, `serpapi muestras`, `discovery.<c>.source: serpapi`, CTR-35 con el ID de cada comercio, MIG-0015 y la configuración apagada; design §15.
- **Comportamientos esperados:** apagados, no se crea ningún trabajo ni aparecen en Inicio; encendido, un `DISCOVER` al día por categoría dentro de `daily_cap` y sin tocar la reserva; lo descubierto pasa a `TRACK` como en Home Depot.
- **Pruebas:** respuestas **sintéticas**. Ninguna prueba ni Claude llama a SerpApi ni a los comercios. Las muestras de 81.3 se corrieron una vez en la PC de Jesús, con su permiso (DEC-368).
- **Depende de:** T77. **81.4** es G5 de Jesús. **Estimación:** 16 h.

- [x] 81.1 Conexiones en el Worker, con respuestas sintéticas
- [x] 81.2 Core: planificador, recepción, MIG-0015 y configuración apagada
- [x] 81.3 Muestras reales (2026-12-23): lectores corregidos, Best Buy con la tienda 188, y GameStop y Nintendo Store sin preparar (DEC-368)
- [ ] 81.4 Encender el primero (G5): términos, plan de SerpApi, tope del Worker y Configuración › Comercios (DEC-367)

## 94. T94 — Target por su tarea de Chrome, con SerpApi de respaldo (DEC-379)

- **Objetivo:** que Target se descubra igual que Home Depot y no dependa de una sola fuente. **Repos:** `oip-worker` y el Core.
- **Construye:** design §16; en el Worker, página local por comercio, `descubrimiento-target.toml` y la tarea con su lector.
- **Comportamientos esperados:** una página de Chrome cubre su categoría del día; lo que falte a la hora fijada lo busca SerpApi una vez, dentro del tope; un `ALTO` de Target no detiene Home Depot; un artículo no pierde su categoría.
- **Pruebas:** `tests/test_t94_target_chrome.py` en los dos repos, con páginas **sintéticas**. El lector se corrió además, sin red, con la página que guardó Jesús (24 artículos de 30 tarjetas; 6 patrocinadas fuera).
- **Depende de:** T69, T77, T81. **Estimación:** 12 h.

- [x] 94.1 Worker: página local por comercio, lector y tarea de Chrome
- [x] 94.2 Core: respaldo por categoría y categoría conservada
- [x] 94.3 Instalar (runbook §1.30) y crear la tarea de Chrome (Jesús) — 2026-12-27; primera corrida: 70 artículos aceptados, 0 rechazados
- [x] 94.4 Primera corrida real revisada, incluida la segunda página (`Nao=24`) — 2026-12-28; 113 ofertas en 5 páginas, 3 de ellas la segunda

## 95. T95 — Best Buy por su tarea de Chrome, con SerpApi de respaldo (DEC-380)

- **Objetivo:** que Best Buy se descubra igual que Target. **Repos:** `oip-worker` y el Core.
- **Construye:** design §17; en el Worker, el paginado por número de página, `descubrimiento-bestbuy.toml` y la tarea con su lector.
- **Comportamientos esperados:** los de T94, y la URL avanza con `cp` hasta la página 5 (DEC-381) y vuelve a la primera.
- **Pruebas:** `tests/test_t95_bestbuy_chrome.py` en `oip-worker` y `tests/test_t94_target_chrome.py` en el Core, con páginas **sintéticas**. El lector se corrió además, sin red, con las páginas que guardó Jesús (página 2: 13 artículos de 18 tarjetas).
- **Depende de:** T94. **Estimación:** 8 h.

- [x] 95.1 Worker: paginado, lector y tarea de Chrome
- [x] 95.2 Core: configuración
- [x] 95.3 robots.txt de Best Buy permite las direcciones — 2026-12-28: páginas 1 a 5 sí; 6 a 20 no
- [x] 95.4 Instalar (runbook §1.31), crear la tarea de Chrome y encender Best Buy (Jesús) — 2026-12-28
- [x] 95.5 Primera corrida real revisada, incluida la segunda página (`cp=2`) — 2026-12-28: 77 artículos en 5 páginas, 0 rechazados; segunda página: 66 artículos en 4 listas, 3 repetidos de la primera

## 96. T96 — Best Buy hasta la página 5 y Descubiertos por comercio (DEC-381)

- **Objetivo:** que Best Buy no se quede sin páginas y que ningún comercio desaparezca de Descubiertos. **Repos:** `oip-worker` y el Core.
- **Construye:** en el Worker, `nao_max` de Best Buy y los pasos de país y de red en su tarea; en el Core, el tope de Descubiertos por comercio.
- **Pruebas:** `tests/test_t95_bestbuy_chrome.py` en `oip-worker` y `tests/test_t77_descubiertos.py` en el Core.
- **Depende de:** T95. **Estimación:** 2 h.

- [x] 96.1 Worker: última página y tarea de Chrome
- [x] 96.2 Core: tope por comercio
- [x] 96.3 Instalar en Rocky (`oip-web`) y en la PC, y pegar el texto nuevo de la tarea (Jesús) — 2026-12-28

## 97. T97 — Solo ofertas con descuento (DEC-382)

- **Objetivo:** que OIP siga y muestre solo lo que llega al descuento mínimo de cada comercio, menos lo que piden los clientes. **Repos:** el Core y `oip-worker`.
- **Construye:** en el Core, el filtro sin categoría, la categoría de omisión, MIG-0020, Descubiertos filtrado y Artículos por origen; en el Worker, la categoría de la ficha en Target y Best Buy.
- **Pruebas:** `tests/test_t97_solo_ofertas.py` en el Core y `tests/test_t81_comercios.py` en `oip-worker`.
- **Depende de:** T96. **Estimación:** 1 día.

- [x] 97.1 Core: filtro, planificador, migración, configuración y pantallas
- [x] 97.2 Worker: categoría de la ficha
- [ ] 97.3 Instalar en Rocky y en la PC (runbook §1.32), con permiso de Jesús
- [ ] 97.4 Páginas de Herramientas, Electrónica, Consolas y Relojes en la tarea de Target: faltan sus direcciones

## 98. T98 — Primero lo que más dólares ahorra (DEC-383)

- **Objetivo:** que las consultas de SerpApi se gasten primero en los artículos que más dólares ahorran, sin importar el comercio. **Repo:** el Core.
- **Construye:** el orden del planificador y su lugar en la cola.
- **Pruebas:** `tests/test_t98_ahorro_primero.py`.
- **Depende de:** T97. **Estimación:** 2 h.

- [x] 98.1 Planificador y cola
- [ ] 98.2 Instalar en Rocky (`oip-ingesta`), con permiso de Jesús

## 99. T99 — Precio mínimo y máximo por comercio (DEC-384)

- **Objetivo:** que Jesús decida entre qué precios se confirma lo descubierto en cada comercio. **Repo:** el Core.
- **Construye:** los dos parámetros, el filtro previo y sus campos en el tablero.
- **Pruebas:** `tests/test_t99_rango_de_precio.py`.
- **Depende de:** T98. **Estimación:** 2 h.

- [x] 99.1 Configuración, filtro y tablero
- [ ] 99.2 Instalar en Rocky (`oip-web` y `oip-ingesta`), con permiso de Jesús

## 100. T100 — Ofertas que ya no aparecen, a histórico (DEC-385)

- **Objetivo:** que las listas muestren solo lo que sigue en las páginas de ofertas. **Repo:** el Core.
- **Construye:** el cálculo de histórico, sus filtros, la pestaña y el plazo en el tablero.
- **Pruebas:** `tests/test_t100_historico.py`.
- **Depende de:** T99. **Estimación:** 3 h.

- [x] 100.1 Cálculo, lecturas, cola y tablero
- [ ] 100.2 Instalar en Rocky (`oip-web` y `oip-ingesta`), con permiso de Jesús

## 101. T101 — Ofertas del día, a histórico al día siguiente (DEC-388)

- **Objetivo:** que una oferta del día no siga activa después de vencer. **Repo:** el Core.
- **Construye:** la regla por página en el cálculo de histórico.
- **Pruebas:** `tests/test_t100_historico.py`.
- **Depende de:** T100. **Estimación:** 1 h.

- [x] 101.1 Cálculo, lecturas y cola
- [ ] 101.2 Instalar en Rocky (`oip-web`, `oip-ingesta` y `oip-avisos`), con permiso de Jesús

## 103. T103 — Folleto semanal de Target los domingos (DEC-392)

- **Objetivo:** descubrir las ofertas del folleto semanal de Target. **Repo:** `oip-worker`; en el Core, solo documentos.
- **Construye:** `dias` por categoría en `descubrimiento.toml` y el lector del panel en el prompt de Target.
- **Pruebas:** `tests/test_t94_target_chrome.py` del Worker.
- **Depende de:** T94. **Estimación:** 3 h.

- [x] 103.1 Días por categoría, lector y contrato
- [ ] 103.2 Instalar en la PC (Worker, `descubrimiento-target.toml` y prompt), con permiso de Jesús
- [ ] 103.3 Revisar la primera lectura de un domingo

## 104. T104 — Walmart por su tarea de Chrome (DEC-393)

- **Objetivo:** descubrir las liquidaciones de Walmart con envío a 91911. **Repos:** `oip-worker` y Core (configuración y documentos).
- **Construye:** `descubrimiento-walmart.toml`, el lector y el prompt de Walmart; `discovery.walmart.source: external`.
- **Pruebas:** `tests/test_t104_walmart_chrome.py` del Worker; `tests/test_t81_otros_comercios.py` y `tests/test_t94_target_chrome.py` del Core.
- **Depende de:** T95. **Estimación:** 3 h.

- [x] 104.1 Lector, archivo de ejemplo, contrato y configuración
- [ ] 104.2 Instalar en Rocky (configuración) y en la PC (Worker, `descubrimiento-walmart.toml` y tarea), con permiso de Jesús
- [ ] 104.3 Comprobar la primera corrida con envío a 91911 y cuántos son de vendedores externos

## Matriz de cobertura

| Escenario | Capacidad | Requisito | Tarea | RN |
|---|---|---|---|---|
| A1 | consulta-responsable | Ritmo de consulta por comercio | T67 | RN-010 v3 |
| A2 (a) | consulta-responsable | Pausa por bloqueo escalonada | T64 | RN-010 v3; S-19 |
| A2 (b) | consulta-responsable | Pausa por bloqueo escalonada | T64 | RN-010 v3 |
| A2 (c) | consulta-responsable | Pausa por bloqueo escalonada | T64 | RN-010 v3 |
| A3 | consulta-responsable | Pausa por bloqueo escalonada | T64 | RN-010 v3; S-20 |
| A4 | consulta-responsable | Reintentos ante error temporal | T64, T67 | RN-010 v3; S-19 |
| A5 | consulta-responsable | Caché y prioridad del cliente | T64 | RN-010 v3 |
| A6 (a) | salida-de-red | Solo el Worker autorizado consulta comercios | T71 (host) | RN-010 v3 §4.5 |
| A6 (b) | salida-de-red | Solo el Worker autorizado consulta comercios | T66, T67, T69, T71 (host) | RN-010 v4 §4.5 |
| A6 (c) | salida-de-red | Solo el Worker autorizado consulta comercios | T65, T71 (host) | RN-010 v3 §4.5 |
| A7 | adquisicion-home-depot | Descubrimiento con filtro previo | T77 (Core, DEC-355) | RN-003 v2; S-04 |
| A8 | adquisicion-home-depot | Observación completa y disparo de la evaluación | T66, T69, T77 | RN-007 v2; RN-013 v1 |
| A9 (a) | adquisicion-home-depot | Identificación del producto | T66 | RN-013 v1 |
| A9 (b) | adquisicion-home-depot | Identificación del producto | T66 | RN-013 v1 |
| A10 | ficha-de-amazon | Observación de la ficha de Amazon | T66, T70 | RN-004 v2 |
| A11 | adquisicion-home-depot | Captura de particular | T66 | RN-014 v1; S-13 |
