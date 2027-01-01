# Tasks

Tareas del primer cambio de la parte D del REQ-2026-0001 v2.12 (`req-2026-0001-d-busqueda-articulo`): búsqueda por artículo con Home Depot y la ficha de Amazon. **1 tarea = 1 PR**, de **8 a 16 h** (proceso ligero, DEC-351 1; misma excepción a DEC-228 que la parte A). Cada tarea dice qué construye de `design.md` (`CMP`, `CTR`, `MIG`, `TAB`, `RNF`). Numeración del proyecto: **T72** en adelante, hitos desde **H29**. La tarea del Worker va en el repo `oip-worker` con `Refs: jjrm2004mx/Offer-Intelligence-Platform-OIP#2` (DEC-174).

## Cómo se implementa una tarea

Igual que en la parte A: Claude la implementa en un hilo propio; lee `CLAUDE.md`, la tarea, las secciones de `design.md` que cita y las specs de sus escenarios; trabaja en `tarea/T<NN>-<tema>` desde `main`; deja en verde `ruff check .`, `ruff format --check .`, `pytest` (con integración contra TimescaleDB), `bash scripts/check-egress.sh src` y `openspec validate --all --no-interactive`; abre el PR para G4 de Jesús. **Ninguna prueba consulta un comercio** (DEC-194). Lo que pasa en Rocky o en la PC de Jesús se corre por Remote Control con su aprobación, sin dejar basura ni usar puertos ocupados.

## Hitos y ruta crítica

| Hito | Resultado comprobable | Tareas |
|---|---|---|
| H29 Motor de opciones | Con datos sintéticos, la lista sale como dicen D1 a D6 | T72 |
| H30 Búsqueda en el Core | Una `client_request` cargada crea su búsqueda, pide trabajos `REQUEST` con prioridad, se cierra o queda parcial a la hora y avisa (D7, D8) | T73 |
| H31 Tablero | Solicitudes, detalle, CSV y API | T74 |
| H32 Worker y punta a punta | El Worker busca en Home Depot por GTIN o modelo; una solicitud real llega a 🔎 | T75, T76 |

**Orden y dependencias con la parte A:** T72 solo usa código de B y C y **puede empezar ya**. T73 espera T65 y T66 (cola, `tick` e ingesta). T74 espera T73. T75 espera T69 y T70 (spiders de Home Depot y Amazon). T76 espera T71 y T75. Total: **5 tareas, 62 h**.

**Definition of Done común:** comportamientos con prueba en verde (`scenario("<ID>")` según la matriz); ruff limpio; egress en verde; `openspec validate` en verde; sin secretos ni datos personales (el alias nunca en logs ni avisos); sin `float` en montos; ninguna prueba abre la red hacia afuera de 127.0.0.1; ningún comercio consultado por Claude; commits con `Change: req-2026-0001-d-busqueda-articulo` y `Refs: #2`; PR revisado y fusionado por Jesús (G4).

## 72. T72 — Configuración "4" y motor de opciones

- **Objetivo:** que la lista de RN-011 salga de una función pura con los números del REQ, para cualquier comercio.
- **Capacidad:** `opciones-por-articulo`. **Escenarios:** D1, D2, D3, D4, D5, D6.
- **Construye:** CMP-74, CMP-76, CTR-29 (design §3, §6), RNF-5, RNF-6.
- **Comportamientos esperados:** `schemaVersion` "4" exige `client_search`; "1" a "3" siguen cargando. `leer_captura` toma `default_conditions` de la configuración (DEC-246). D1 completo (grupos, recomendada, ahorro $30.00, $55.00 + $9.50 = $64.50 aparte, las cuatro calidades, Home Depot "sin resultado"); D2 "sin opciones disponibles"; D3 desempate por más reciente (y, si cambian, por envío y por confianza); D4 solo por nombre; D5 par B + C con 11.7% (y un par con 9.9% no se muestra; 10% exacto sí); D6 vendedor externo nunca recomendado aunque sea el más barato. GTIN con dígito verificador válido contra modelo. Impuesto con código postal en la tabla y sin él (7.75%). Cantidad > 1 sin `quantity` → "confirmar N piezas".
- **Guía:** reutiliza `confianza_disponibilidad`, `calidad_del_precio`, `costo_viaje` y la entrega local sin cambiarlos; si alguno necesita otra firma, se envuelve en `oip.busqueda`, no se modifica.
- **Pruebas:** `tests/test_t72_*.py` con `scenario("D1")`… y los límites.
- **Depende de:** —. **Estimación:** 14 h.

- [x] 72.1 Configuración "4" y modelos de la búsqueda (CMP-76)
- [x] 72.2 Motor de opciones con D1 a D6 en verde

## 73. T73 — MIG-0011, servicio de búsqueda y avisos

- **Objetivo:** que cada solicitud cargada se convierta en una búsqueda que pide sus datos a la parte A, se cierre y avise.
- **Capacidad:** `busqueda-por-articulo`. **Escenarios:** D7, D8 (a), D8 (b).
- **Construye:** CMP-75, CMP-77, CMP-78, MIG-0011, TAB-30, TAB-31, CTR-30, CTR-31, CTR-33, RNF-1, RNF-2, RNF-3.
- **Comportamientos esperados:** cargar un archivo con 1 `client_request` crea 1 búsqueda `BUSCANDO`; una observación de 59 min se reutiliza y una de 61 min pide un `REQUEST`; D7: Walmart en pausa → "no consultado (en pausa)" y el `REQUEST` de Target sale antes que el siguiente `TRACK`; comercio con `active: false` → "no consultado (sin adquisición)"; tope agotado → "no consultado (tope diario)"; D8 (a) sin observaciones en ningún comercio → "sin resultados, revisar el modelo"; D8 (b) a los 60 min `PARCIAL` y un 🛑 (no se repite), y al llegar lo que falta `LISTA` y 🔎. Mensajes sin alias. `oip solicitud buscar` crea una búsqueda nueva. MIG-0011 sube y baja limpia.
- **Pruebas:** `tests/test_t73_*.py`; batería del repositorio en memoria y PostgreSQL.
- **Depende de:** T72; T65 y T66 de la parte A. **Estimación:** 16 h.

- [x] 73.1 MIG-0011 y `RepositorioBusqueda` (memoria y PostgreSQL)
- [x] 73.2 Servicio (disparo, planear, cierre, re-armado) y avisos 🔎 y 🛑 con D7 y D8 en verde

## 74. T74 — Tablero: Solicitudes, CSV y API

- **Objetivo:** que Jesús vea y exporte cada búsqueda para responder al cliente.
- **Capacidad:** `busqueda-por-articulo`, `opciones-por-articulo`. **Escenarios:** D1 (presentación del resultado guardado).
- **Construye:** CMP-79, CTR-34, RNF-7.
- **Comportamientos esperados:** menú "Solicitudes"; lista con número, alias, fecha, estado, recomendada y total, con filtros por fecha y estado; detalle con los dos grupos, el par si hay, cada comercio sin opciones con su texto, ahorro, costos aparte e impuesto; enlaces a la ficha; "hace N min"; CSV con las columnas de TAB-31; API JSON con montos como texto; cifras con el formato de la guía §11; estados de la guía §7.3.
- **Pruebas:** `tests/test_t74_*.py` con `TestClient`.
- **Depende de:** T73. **Estimación:** 12 h.

- [x] 74.1 Vistas y plantillas de Solicitudes
- [x] 74.2 CSV y `GET /api/v1/solicitudes`

## 75. T75 — Worker: búsqueda de cliente en Home Depot y Amazon (repo `oip-worker`)

- **Objetivo:** que el Worker atienda los trabajos de cliente con los mismos límites.
- **Capacidad:** `busqueda-por-articulo`. **Escenarios:** D7 (lado del Worker: toma primero el `REQUEST`).
- **Construye:** CMP-80, CMP-81, CTR-32 (CTR-24 v1.1 en los dos repos), `search_url` de Home Depot en PAR-02.
- **Comportamientos esperados:** `REQUEST` con `query` abre el buscador, como máximo 3 candidatas, y entrega en línea + las tiendas de `stores`; `availability.quantity` cuando la página lo trae; `AMAZON` de cliente entrega la ficha y la observación del botón de compra; el limitador, el horario y el tope de A aplican igual; un Worker v1 ignora `query`/`stores` sin fallar. Todo con páginas sintéticas en el repo; las páginas reales de la PoC-A solo con `oip-worker probar` en la PC de Jesús.
- **Pruebas:** sitio sintético local en 127.0.0.1.
- **Depende de:** T69 y T70 de la parte A. **Estimación:** 12 h.

- [x] 75.1 CTR-24 v1.1 en el Core y el Worker
- [x] 75.2 Modo `REQUEST` de Home Depot, por SerpApi (design.md §4, "Ajustes de T75")
- [ ] 75.3 `AMAZON` de cliente (CMP-81): espera una fuente de datos de Amazon (T70); mientras, "no consultado (sin adquisición)"

## 76. T76 — Punta a punta en Rocky y la PC de Jesús

- **Objetivo:** primera solicitud real de punta a punta.
- **Capacidad:** las dos. **Escenarios:** ninguno nuevo (recorrido real con los de T73).
- **Construye:** runbook (§ búsqueda por artículo), actualización de `oip-web`, `oip-ingesta` y `oip-avisos` en Rocky y del Worker en la PC.
- **Comportamientos esperados:** Jesús carga un archivo con una solicitud real (un modelo que Home Depot vende); en menos de 1 h (dentro del horario) llega el 🔎 y el detalle se ve en el tablero; sin basura en Rocky (BD y archivos temporales) ni puertos nuevos.
- **Depende de:** T71 y T75. **Estimación:** 8 h.

- [x] 76.1 Runbook y actualización de los servicios
- [x] 76.2 Recorrido real con evidencia en el PR

## 80. T80 — Nueva búsqueda desde el tablero (DEC-364)

- **Objetivo:** que Jesús pida la búsqueda de un cliente en Solicitudes, sin archivos ni comandos.
- **Capacidad:** `busqueda-por-articulo`. **Escenarios:** ninguno nuevo del REQ; D7 y D8 siguen en verde.
- **Construye (design.md §12):** CMP-98 a CMP-100, CTR-37, MIG-0014, runbook §1.20.
- **Comportamientos esperados:**
  - "Nueva búsqueda" sale en Solicitudes y en Inicio; el formulario sirve en el teléfono y sin scripts.
  - Antes de buscar se ve qué comercios se consultan hoy y cuántas consultas gasta y quedan.
  - Un dato que no sirve sale en su campo, con lo escrito intacto; un correo o un teléfono en el alias se rechaza.
  - Guardar lleva al detalle, que se actualiza hasta que hay resultado; varios clics dejan una sola búsqueda.
  - Un token de la API o un formulario de otro sitio no guardan; el rol no puede leer el alias ni el código postal.
- **Pruebas que escribe:** `tests/test_t80_nueva_busqueda.py`.
- **Depende de:** T74, T79.

- [x] 80.1 Revisar lo escrito y decir qué comercios se consultan hoy
- [x] 80.2 MIG-0014 y `RepositorioAltas`, probados en memoria y en PostgreSQL con el rol `oip_config`
- [x] 80.3 Pantalla, vista previa y botones
- [x] 80.4 Instalar en Rocky (runbook §1.20) y ver una búsqueda real

## 82. T82 — Buscar por nombre y elegir el artículo (DEC-366)

- **Objetivo:** atender a un cliente que pide algo por su nombre, sin que Jesús conozca el modelo.
- **Capacidad:** `opciones-por-articulo`. **Escenarios:** ninguno nuevo del REQ; D1 a D8 siguen en verde.
- **Construye (design.md §13):** resultado `POR_ELEGIR`, "¿Cuál es?" en el detalle y el texto del 🔎.
- **Pruebas que escribe:** `tests/test_t80_nueva_busqueda.py`.
- **Depende de:** T75, T80.

- [x] 82.1 Conservar lo que dio el buscador cuando nada coincide, sin recomendarlo
- [x] 82.2 Elegir en el detalle y buscar el modelo exacto sin gastar otra consulta
- [x] 82.3 Ver una búsqueda real por nombre (2026-12-24, "taladro Milwaukee": tres artículos de Home Depot)
- [x] 82.4 Decir en "¿Cuál es?" si hay existencia y poner primero lo disponible (el más barato de esa búsqueda no la tenía confirmada)

## 84. T84 — Decir antes de buscar que ya no quedan consultas (DEC-369)

- **Objetivo:** que "Nueva búsqueda" no prometa consultas que el Worker ya no tiene, y que el detalle diga la causa.
- **Capacidad:** `busqueda-por-articulo`. **Escenarios:** ninguno nuevo del REQ; D1 a D8 siguen en verde.
- **Construye (design.md §14):** `sin_presupuesto` en el repositorio de la parte A, `ConsultasDeHoy.agotadas` y los avisos.
- **Pruebas que escribe:** en `tests/test_t73_servicio.py`, `tests/test_t79_lectura.py` y `tests/test_t80_nueva_busqueda.py`.
- **Depende de:** T80.

- [x] 84.1 "no consultado (tope diario)" si el Worker devolvió los trabajos sin consultar
- [x] 84.2 El resto del día, avisar en Nueva búsqueda y en Inicio, y no pedirle más búsquedas de clientes
- [x] 84.3 Instalar en Rocky (sin migración)

## 91. T91 — Que nada más gaste las consultas de clientes (DEC-376)

- **Objetivo:** que las muestras de SerpApi y el seguimiento no dejen sin consultas a un cliente. **Repos:** `oip-worker` y el Core.
- **Capacidad:** `opciones-por-articulo`. **Escenarios:** ninguno nuevo del REQ.
- **Construye (design.md §14, punto 4):** `[serpapi] clientes` en el Worker y el código `RESERVADO_CLIENTES` de CTR-24. Los topes de 12 al día y 250 al mes no cambian.
- **Pruebas que escribe:** en el Worker, `tests/test_t69_serpapi.py`, `test_t75_busqueda.py` y `test_t81_comercios.py`; en el Core, `tests/test_t73_servicio.py` y `test_t77_descubiertos.py`.
- **Depende de:** T81, T84.

- [x] 91.1 Reserva en el contador del Worker, también para `serpapi muestras`
- [x] 91.2 `RESERVADO_CLIENTES` en el Core, sin cerrar las búsquedas del día
- [x] 91.3 Instalar: primero `oip-ingesta` en Rocky (sin migración) y después el Worker en la PC

## 92. T92 — Cambiar el tope de SerpApi desde la PC (DEC-377)

- **Objetivo:** que Jesús suba o baje las consultas de SerpApi sin PR ni reinicio. **Repo:** `oip-worker`.
- **Capacidad:** `opciones-por-articulo`. **Escenarios:** ninguno nuevo del REQ.
- **Construye:** `GET` y `POST /consultas` de CTR-35 §2 y los topes guardados en el contador del Worker.
- **Pruebas que escribe:** en el Worker, `tests/test_t92_consultas.py`.
- **Depende de:** T91.

- [x] 92.1 Topes guardados en el contador, fijos o solo por el mes
- [x] 92.2 Página `/consultas` con lo usado y los avisos
- [x] 92.3 Instalar en la PC (2026-12-25; la página la reemplaza T93)

## 102. T102 — Buscar para un cliente aunque se acaben las consultas del día (DEC-389)

- **Objetivo:** que Jesús no tenga que decirle a un cliente "hasta mañana". **Repos:** el Core y `oip-worker`.
- **Capacidad:** `opciones-por-articulo`. **Escenarios:** ninguno nuevo del REQ.
- **Construye (design.md §15):** MIG-0021, la casilla y el botón de consultas extra, y `extra` en CTR-24 v1.5.
- **Pruebas que escribe:** en el Core, `tests/test_t102_consultas_extra.py`; en el Worker, `tests/test_t92_topes.py`, `test_t75_busqueda.py` y `test_t81_comercios.py`.
- **Depende de:** T84, T91, T93.

- [x] 102.1 MIG-0021 y el plan con consultas extra
- [x] 102.2 Nueva búsqueda y detalle de la búsqueda
- [x] 102.3 El Worker respeta solo el tope del mes en esas búsquedas
- [ ] 102.4 Instalar: primero Rocky (runbook §1.33) y después el Worker en la PC

## Matriz de cobertura

| Escenario | Capacidad | Requisito | Tarea | RN |
|---|---|---|---|---|
| D1 | opciones-por-articulo | Opciones disponibles y recomendada; Datos de cada opción, modalidad y costos aparte | T72 (T74 presentación) | RN-011 v2, RN-007 v2, RN-008 v2, RN-012 v1 |
| D2 | opciones-por-articulo | Opciones disponibles y recomendada | T72 | RN-011 v2 |
| D3 | opciones-por-articulo | Opciones disponibles y recomendada | T72 | RN-011 v2 |
| D4 | opciones-por-articulo | Otras opciones con su motivo | T72 | RN-011 v2, RN-013 v1 |
| D5 | opciones-por-articulo | Varias piezas | T72 | RN-011 v2 |
| D6 | opciones-por-articulo | Otras opciones con su motivo | T72 | RN-011 v2, RN-015 v1 |
| D7 | busqueda-por-articulo | Datos de 1 hora o menos con prioridad del cliente | T73 (T75 lado del Worker) | RN-010 v3, RN-011 v2 |
| D8 (a) | busqueda-por-articulo | Búsqueda por cada solicitud capturada | T73 | RN-011 v2 |
| D8 (b) | busqueda-por-articulo | Tiempo de respuesta y registro | T73 | RN-011 v2 |
