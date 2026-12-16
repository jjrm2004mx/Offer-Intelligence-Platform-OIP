# Tasks

Tareas del primer cambio de la parte A del REQ-2026-0001 v2.11 (`req-2026-0001-a-adquisicion`): Home Depot y ficha de Amazon. **1 tarea = 1 PR**, de **8 a 16 h** (proceso ligero, DEC-349 7; excepción a DEC-228 solo para la parte A). Cada tarea dice qué construye de `design.md` (`CMP`, `CTR`, `MIG`, `TAB`, `RNF`). Numeración del proyecto: **T64** en adelante, hitos desde **H24**. Las tareas del Worker van en el repo `oip-worker` con `Refs: jjrm2004mx/Offer-Intelligence-Platform-OIP#2` (DEC-174).

## Cómo se implementa una tarea

Cada tarea la implementa Claude en un hilo propio: lee `CLAUDE.md`, la tarea, las secciones de `design.md` que cita y las specs de sus escenarios; trabaja en `tarea/T<NN>-<tema>` desde `main`; deja en verde `ruff check .`, `ruff format --check .`, `pytest` (con integración contra TimescaleDB), `bash scripts/check-egress.sh src` y `openspec validate --all --no-interactive`; abre el PR para G4 de Jesús. **Ninguna prueba consulta un comercio** (DEC-194): páginas sintéticas en el repo; las páginas reales guardadas por la PoC-A solo se usan en la PC de Jesús con `oip-worker probar`. Lo que pasa en Rocky o en la PC de Jesús se corre por Remote Control con su aprobación, sin dejar basura ni usar puertos ocupados.

## Hitos y ruta crítica

| Hito | Resultado comprobable | Tareas |
|---|---|---|
| H24 Reglas y cola en el Core | La configuración "3" carga; pausas, reintentos, caché y prioridad cumplen A2 a A5 minuto a minuto; la cola guarda y barre trabajos | T64, T65 |
| H25 Ingesta | `oip-ingesta` corre en Rocky en 127.0.0.1:8481; un resultado sintético llega al cargador y dispara la evaluación (A8, A9, A11) | T66 |
| H26 Worker y PoC-A | El repo `oip-worker` existe; el Worker se niega a correr fuera de lo autorizado (A6 b); con un sitio sintético respeta el ritmo (A1); la PoC-A corre 7 días desde la PC de Jesús | T67, T68 |
| H27 Home Depot y Amazon | Observaciones reales de Home Depot (en línea y por sucursal) y fichas de Amazon llegan al Core y se evalúan (A7, A8, A10) | T69, T70 |
| H28 Punta a punta | La re-consulta de C usa la parte A; pruebas de host A6; primer recorrido real con aviso | T71 |

**Orden:** T64 → T65 → T66 → T67 → T68 → T69 → T70 → T71. T67 puede empezar en paralelo con T65 (solo necesita CTR-24). **T68 dura 7 días de calendario** (Jesús deja correr la PoC-A); T69 y T70 esperan sus resultados. Total: **8 tareas, 102 h** de trabajo más los 7 días de la PoC-A.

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
- **Quién:** Claude prepara y arranca por Remote Control; Jesús deja la PC encendida 7 días. **Depende de:** T66, T67. **Estimación:** 6 h + 7 días.

- [ ] 68.1 PoC-A lista y arrancada en la PC de Jesús
- [ ] 68.2 Informe de 7 días con el escalón por comercio y las URLs; `access_mode` lo cambia Jesús (G5)

## 69. T69 — Spider de Home Depot: descubrimiento, ficha y sucursales

- **Objetivo:** observaciones reales de Home Depot en línea y por sucursal.
- **Capacidad:** `adquisicion-home-depot`. **Escenarios:** A7, A8 (equivalente en Home Depot).
- **Construye:** CMP-70.
- **Comportamientos esperados:** A7: el taladro al 60.3% de marca de la lista se investiga y el del 30% no; filtro con los datos que manda el trabajo; ficha a contrato 3.1 con los 8 datos, JSON-LD primero; en línea `in_stock_confirmed` con carrito; por sucursal, una observación por tienda de PAR-03 con `storeCode`, `quantity` y `taxLocation`; enteros sin `.0`; URL canónica con los parámetros de la PoC-A.
- **Pruebas:** páginas sintéticas con la estructura que encontró la PoC-A; en la PC de Jesús, `oip-worker probar` con las páginas guardadas; primer recorrido real corto con `homedepot` activo.
- **Depende de:** T68. **Estimación:** 16 h.

- [ ] 69.1 Descubrimiento y ficha en línea con A7 y A8 en verde
- [ ] 69.2 Inventario por sucursal y primer recorrido real con observaciones evaluadas

## 70. T70 — Spider de la ficha de Amazon

- **Objetivo:** referencia de precio y demanda de Amazon para cada producto confirmado.
- **Capacidad:** `ficha-de-amazon`. **Escenarios:** A10.
- **Construye:** CMP-71.
- **Comportamientos esperados:** búsqueda por GTIN y, si no, por marca + modelo con coincidencia exacta; A10: "300+", 9 vendedores, ranking 8,500 → 300, 9, 8,500; sin oferta nueva hoy → `buyBoxPrice: null`; sin coincidencia → `OK` sin observación; nunca inicia sesión.
- **Pruebas:** páginas sintéticas; `oip-worker probar` en la PC; recorrido real solo después de que Jesús registre `terms_reviewed_on` (R-A2).
- **Depende de:** T68 (T69 para tener productos confirmados). **Estimación:** 12 h.

- [ ] 70.1 Búsqueda y lectura de la ficha con A10 en verde
- [ ] 70.2 Recorrido real con Amazon activo y reevaluación de oportunidades

## 71. T71 — Re-consulta real, pruebas de host y primer recorrido completo

- **Objetivo:** cerrar el flujo de punta a punta y dejar la evidencia de A6.
- **Capacidad:** `salida-de-red`; parte C. **Escenarios:** A6 (a), (b), (c) (host); C8 con la re-consulta real (regresión).
- **Construye:** CMP-67; runbook "fase 1" (instalar, túnel, arrancar, autorizar, apagar) y "fase 2" (pendiente de VPS).
- **Comportamientos esperados:** `oip viaje reconsultar` encola `RECHECK` con prioridad y sin caché y usa el resultado; si no llega en `recheck_timeout_s`, "no se pudo confirmar" (C8); A6 (a) desde Rocky y desde el contenedor `oip-ingesta` a homedepot.com: bloqueado y registrado; A6 (b) Worker con otra fase u otro equipo: no consulta y avisa; A6 (c) Worker apagado: aviso y ninguna consulta desde Rocky; un día completo con descubrimiento, seguimiento, Amazon y al menos un aviso real.
- **Depende de:** T69, T70. **Estimación:** 12 h.

- [ ] 71.1 `ReConsultaPorParteA` con C8 en verde
- [ ] 71.2 Pruebas de host A6 con evidencia en el PR y primer día completo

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
| A6 (b) | salida-de-red | Solo el Worker autorizado consulta comercios | T66, T67, T71 (host) | RN-010 v3 §4.5 |
| A6 (c) | salida-de-red | Solo el Worker autorizado consulta comercios | T65, T71 (host) | RN-010 v3 §4.5 |
| A7 | adquisicion-home-depot | Descubrimiento con filtro previo | T69 | RN-003 v2; S-04 |
| A8 | adquisicion-home-depot | Observación completa y disparo de la evaluación | T66, T69 | RN-007 v2; RN-013 v1 |
| A9 (a) | adquisicion-home-depot | Identificación del producto | T66 | RN-013 v1 |
| A9 (b) | adquisicion-home-depot | Identificación del producto | T66 | RN-013 v1 |
| A10 | ficha-de-amazon | Observación de la ficha de Amazon | T66, T70 | RN-004 v2 |
| A11 | adquisicion-home-depot | Captura de particular | T66 | RN-014 v1; S-13 |
