# Design

## Context

Primer cambio de la parte D del REQ-2026-0001 **v2.12** (DEC-350): la búsqueda por artículo (F2) con el motor completo de RN-011 v2 y la consulta real en **Home Depot** y la **ficha de Amazon**, que son los comercios que trae la parte A (`req-2026-0001-a-adquisicion`, DEC-347). Lo que ya está en `main` o en camino:

- **Parte B:** la captura `client_request` (`oip.entradas.capturas.SolicitudCliente`, sin notas por DEC-231, `[new]` por defecto por DEC-241) y su tabla; la confianza en tienda (`oip.evaluacion.identificacion.confianza_disponibilidad`), la identificación (RN-013) y la calidad del precio (`oip.evaluacion.descuento.calidad_del_precio`); la entrega local de $9.50.
- **Parte C:** el tablero propio (`oip.web`), la API de solo lectura, `oip-avisos` y el costo del viaje (`oip.viajes.costos.costo_viaje`).
- **Parte A (T64 a T71):** la cola `crawl_job` con el tipo `REQUEST` y la prioridad `REQUEST` > `RECHECK` > `TRACK` > `DISCOVER`, la caché de 1 h para el cliente (CMP-62), las pausas, el tope diario y el horario de la fase 1, `oip-ingesta` y el Worker en la PC de Jesús.

Decisiones de Jesús del 2026-12-16: **DEC-350** (alcance) y **DEC-351** (lote de 22, citado aquí como "DEC-351 n"). Proceso ligero (DEC-351 1): tareas de 8 a 16 h, 1 tarea = 1 PR.

## Goals / Non-Goals

**Goals**
- D1 a D8 con pruebas automatizadas; el motor de opciones es **puro** (sin reloj, sin I/O) y se prueba con datos sintéticos de cualquier comercio, Walmart incluido.
- El motor no depende del comercio: cada comercio nuevo de la parte A entra a la búsqueda solo con su configuración.
- Reutilizar sin cambiarlas las reglas de B y C (confianza, identificación, calidad, viaje, entrega).
- Respetar la consulta responsable de la fase 1: el cliente tiene prioridad, nunca límites distintos.

**Non-Goals**
- Sugerencias (DEC-139), solicitud directa del cliente, búsqueda por necesidad, compra automática, cobro.
- Spiders de Walmart, Target, Best Buy, GameStop y Nintendo Store (cambios de la parte A).
- Cambiar el contrato de ingesta 3.1.

## Decisions

### 1. Flujo

```mermaid
flowchart LR
    F["Archivo con client_request"] --> CG["Cargador (parte B)"]
    CG --> S["Servicio de búsqueda<br/>(oip-ingesta, cada minuto)"]
    S -->|"datos < 1 h"| OBS[("Observaciones")]
    S -->|"lo demás: REQUEST"| Q[("crawl_job")]
    Q --> W["Worker (PC de Jesús)<br/>Home Depot · Amazon"]
    W --> I["oip-ingesta"] --> CG2["Cargador"] --> OBS
    S --> M["Motor de opciones (puro)"]
    M --> R[("client_search_option")]
    R --> T["Tablero: Solicitudes · CSV · API"]
    S --> AV["oip-avisos: 🔎 lista · 🛑 pasa 1 h"]
```

1. **Disparo** (CMP-75): al terminar una carga, por cada `client_request` nuevo se crea una fila en TAB-30 `client_search` en estado `BUSCANDO`, con `started_at` = fin de la carga. `oip solicitud buscar <id>` crea otra búsqueda de la misma solicitud (D2, "repetir más tarde"; DEC-351 4).
2. **Planear** (CMP-76, cada minuto en el `tick` de `oip-ingesta`, junto al planificador de A): para cada comercio de PAR-02 decide su **estado en la búsqueda**: `NO_ACTIVO` (sin adquisición o `active: false`) → "no consultado (sin adquisición)"; en pausa (TAB-23) → "no consultado (en pausa)"; tope diario agotado → "no consultado (tope diario)"; si no, `CONSULTAR`. Para cada comercio a consultar y cada modelo: si hay observaciones de ese producto en ese comercio con `extractedAt` de **menos de 1 h** (en línea y en las tiendas elegidas), se usan; si no, crea un `crawl_job` `REQUEST` con `query` (GTIN o modelo), `retailer` y las tiendas (§4). Un comercio de ficha (Amazon) recibe un `AMAZON` con prioridad de cliente.
3. **Juntar**: cada resultado del Worker entra por `oip-ingesta` y el cargador como hoy; el servicio liga cada observación a la búsqueda por `crawlJobId` (TAB-21 `search_id`).
4. **Armar** (CMP-74): cuando todos los trabajos de la búsqueda están en `HECHO` o `FALLIDO`, el motor arma la lista y la búsqueda pasa a `LISTA`. Un `FALLIDO` deja ese comercio "sin resultado (error de consulta)".
5. **Tiempo**: si a los 60 min (`client_search.response_minutes`) sigue `BUSCANDO`, el motor arma la lista con lo que haya, la búsqueda pasa a `PARCIAL` y se avisa 🛑 una sola vez (D8 b). Cuando llega lo que faltaba, se vuelve a armar y pasa a `LISTA`.
6. **Avisar**: al pasar a `LISTA`, un aviso 🔎 (§7).

### 2. Componentes

| ID | Módulo | Hace | No hace | Depende de |
|---|---|---|---|---|
| CMP-74 | `oip/busqueda/opciones.py` | `armar_opciones(solicitud, datos, cadenas, ahora, cfg) -> ListaDeOpciones`: grupos, orden, desempates, recomendada, ahorro, motivos, varias piezas y par de comercios, modalidad sugerida, impuesto, calidad y costos aparte (D1 a D6) | Reloj, I/O | B: identificación, `confianza_disponibilidad`, `calidad_del_precio`, entrega local; C: `costo_viaje` |
| CMP-75 | `oip/busqueda/servicio.py` | Disparo al cargar, `planear(busqueda, comercios, pausas, cache, ahora, cfg)` puro, cierre a la hora y re-armado (D7, D8) | Consultar comercios | CMP-74, `oip.adquisicion` |
| CMP-76 | `oip/busqueda/modelos.py` | `Item` (`gtin` o `model`, por la regla de DEC-351 5), `EstadoComercio`, `Opcion`, `Grupo`, `Motivo` (texto fijo de DEC-351 19), `ListaDeOpciones` | — | — |
| CMP-77 | `oip/persistencia/busqueda/` | `RepositorioBusqueda` (CTR-30) en memoria y PostgreSQL; MIG-0011 | — | CMP-76 |
| CMP-78 | `oip/avisos/mensajes.py` (extiende) | `mensaje_busqueda_lista(lista, url_tablero=)` 🔎 y `mensaje_busqueda_tarde(numero)` 🛑, sin alias | Enviar (lo hace `oip-avisos`) | CMP-76 |
| CMP-79 | `oip/web/vistas/solicitudes.py` + plantillas | Lista (número, alias, fecha, estado, recomendada, total) y detalle (dos grupos, comercios sin opciones, ahorro, costos aparte); CSV; `GET /api/v1/solicitudes` y `/{id}` | Escribir | CMP-77 |
| CMP-80 | `oip-worker/oip_worker/spiders/homedepot.py` (extiende) | Modo `REQUEST`: buscador por `query`, hasta 3 fichas candidatas, en línea + tiendas del trabajo; observaciones del contrato 3.1 con `availability.quantity` si la página lo trae | Decidir coincidencia u orden | CMP-70 de A |
| CMP-81 | `oip-worker/oip_worker/spiders/amazon.py` (extiende) | `AMAZON` con prioridad de cliente: además de la ficha (`amazonListing`), una observación de origen de compra con el precio del botón de compra, `seller` del botón y `in_stock_confirmed` solo si hay botón | Comprar, iniciar sesión | CMP-71 de A |

### 3. Motor de opciones (CMP-74; RN-011 v2 §4)

Entrada: la solicitud (modelos, cantidad, estados aceptados, modalidad, código postal), las observaciones de la búsqueda (todas de 1 h o menos, salvo las que el escenario declare más viejas para D1 y D2) y el estado de cada comercio. Pasos:

1. **Coincidencia** (RN-013): mismo GTIN o mismo modelo normalizado (mayúsculas, sin espacios ni guiones) → confirmado. Solo por nombre → motivo `SOLO_POR_NOMBRE`. Si un modelo da varios productos confirmados distintos (por ejemplo kit y herramienta sola), cada producto lleva "confirmar el modelo" y se muestra aparte (DEC-351 6).
2. **Disponible** (§4.1): en línea y recoger en tienda, `in_stock_confirmed`; tienda física, `confianza_disponibilidad` Alta o Media con la antigüedad de la observación. Confianza para desempatar: en línea y recoger en tienda confirmada = Alta (S-25).
3. **Grupo**: disponible + confirmado + vendido por el comercio + estado aceptado + piezas suficientes → disponibles; si no, otras, con el **primer** motivo que aplique en este orden: estado no aceptado, solo por nombre, vendedor externo, cuenta especial, membresía, no disponible, confianza Baja o sin dato, solo N piezas. Con `quantity` ausente y cantidad > 1, sigue en su grupo con la marca "confirmar N piezas" (DEC-351 12).
4. **Total** = (precio × cantidad) + envío, en `Decimal`, sin redondeo intermedio (precio y envío ya vienen en centavos).
5. **Orden** por total; empate → menor envío → mayor confianza (Alta > Media > Baja > sin dato) → `extractedAt` más reciente. Recomendada = primera disponible.
6. **Par de comercios** (§4.4; DEC-351 13): con cantidad > 1, todos los pares de opciones disponibles de cadenas distintas cuyas piezas suman la cantidad (la más barata llena primero); se muestra el par más barato si `(mejor_sola − par) / mejor_sola ≥ 0.10`, sin redondear; se muestra con 1 decimal. D5: (300 − 265) / 300 = 11.67% → "11.7%".
7. **Ahorro** = total de la siguiente disponible − total de la recomendada; sin siguiente, no hay ahorro.
8. **Calidad** (RN-012 eje 1): `calidad_del_precio` con comercio = cadena (EXT-032) y, como mercado hoy, las otras cadenas del mismo resultado; sin historial suficiente, como máximo Precio competitivo (D1).
9. **Impuesto estimado** = total × tasa (`client_search.tax_by_postal_code[cp]` o `default_tax_rate_pct` 7.75; S-25), redondeado una vez. Se muestra, no ordena.
10. **Modalidad y costos aparte** (§4.5; DEC-168; DEC-351 17): sugerida por la recomendada. Si la capturada o la sugerida es `buy_and_deliver` y la recomendada es tienda física o recoger en tienda: viaje = `costo_viaje([sucursal], trips, traslados)` de C y entrega = entrega local de B ($9.50); se muestran aparte con su suma y no cambian el orden. D1: $55.00 + $9.50 = $64.50.

Estados del resultado: con opciones disponibles → lista normal; sin disponibles pero con otras → "sin opciones disponibles" + "repetir la búsqueda más tarde" (D2); sin ninguna opción en ningún comercio → "sin resultados, revisar el modelo" (D8 a).

### 4. Búsqueda en los comercios (CMP-75, CMP-80, CMP-81)

- **Tiendas** (RN-011 §4.6): de PAR-03, las del comercio en Zonas 1 y 2 (km a la garita ≤ 40, la función `zona` de C), ordenadas por km y hasta 5 (`client_search.max_stores_per_retailer`).
- **Home Depot** (`REQUEST`): el Worker abre el buscador con `query` (la plantilla de URL va en `acquisition.retailers.homedepot.search_url`, la fija T75 con las páginas de la PoC-A), toma hasta 3 fichas candidatas (`client_search.max_candidates`) y por cada una entrega en línea y las tiendas del trabajo. No decide coincidencia: eso es del Core (paso 1).
- **Amazon** (`AMAZON` con prioridad de cliente): mientras `amazon.active` sea `false` (revisión de términos, R-A2 de A), la búsqueda dice "no consultado (sin adquisición)".
- **Límites**: los trabajos de cliente usan el limitador, el horario y el tope diario de la fase 1 sin excepción (DEC-351 10). Fuera de horario esperan; la hora sigue contando (D8 b).
- **Prioridad** (D7): la da la cola de A (`priority` de `REQUEST`); el planificador de D solo crea los trabajos.

**Ajustes de T75 (2026-12-22):** con la consulta directa en espera (DEC-355), CMP-80 no es un spider: es `consulta/serpapi.py` del Worker (extiende CMP-83). Es una elección de implementación que Jesús puede cambiar; no es una DEC.

- **Buscador:** `engine=home_depot` con `q` = `query` y `store_id`; una respuesta trae modelo, precio, envío y piezas en la tienda, así que cada tienda cuesta **1 búsqueda** (y no una por candidata). El buscador no trae el UPC: con un GTIN se pide además la ficha de la primera candidata (**+1**).
- **Tiendas:** `stores` = las `store_codes` de `tracking.sources` (hoy `1034`, Otay Mesa), hasta `max_stores_per_retailer` y sin las que PAR-03 ponga fuera de las Zonas 1 y 2. Los comercios sin servicio externo siguen con las de PAR-03.
- **Tope de 8 al día:** Core y Worker cuentan las búsquedas reales de cada `REQUEST` (tiendas + 1 si es GTIN), junto con los `TRACK`. Los reintentos por `API_ERROR` (hasta 3) gastan el presupuesto del Worker, igual que en un `TRACK`.
- **Candidatas:** hasta 3, en el orden del buscador; las del modelo exacto pasan delante para que el recorte no las deje fuera. La coincidencia la decide el Core.
- **En línea:** `in_stock_confirmed` solo con envío gratis (`toMeCost` 0.00). Si el envío es de pago, con mínimo o programado, SerpApi no dice el costo: va `in_stock`, sin confirmar, y la opción no se recomienda con un total incompleto. **Tienda:** solo cuentan las piezas con `distance` 0; con otra distancia son de una tienda cercana y sale `unconfirmed`.
- **`category`:** un `REQUEST` no la trae. Por candidata, el Worker toma la primera señal que esté en las tablas de su `parametros.toml` (corregido el 2026-12-22: antes solo la 2, y Home Depot no siempre la manda): 1) departamento de su ficha, si ya se pidió por un GTIN; 2) `taxonomy` de la búsqueda; 3) familia en el nombre de su imagen; 4) filtro "Category", con más de la mitad de los resultados. Si ninguna sirve, `home_kitchen` y un aviso en el log. No gasta búsquedas. En un `TRACK` pedido con `home_kitchen`, manda el departamento de la ficha si está en la tabla. El Core no cambia la `category` de un producto ya guardado.
- **Sin comprobar hasta T76:** que el buscador encuentre por UPC, y qué responde SerpApi si Home Depot lleva un modelo exacto directo a su ficha. Las muestras guardadas son de búsquedas por palabra.
- **Amazon de cliente (CMP-81):** sin fuente (T70); sigue "no consultado (sin adquisición)".

### 5. Modelo de datos (MIG-0011; CTR-31)

| Tabla | Qué guarda | Columnas clave |
|---|---|---|
| TAB-30 `client_search` | Una búsqueda de una solicitud | `id` (número que se muestra), `client_request_id` (FK), `state` (`BUSCANDO`, `PARCIAL`, `LISTA`), `started_at`, `finished_at`, `late_notified_at`, `ready_notified_at`, `outcome` (`CON_OPCIONES`, `SIN_DISPONIBLES`, `SIN_RESULTADOS`), `retailer_states` (JSONB: comercio → estado y texto), `config_version` |
| TAB-31 `client_search_option` | Cada opción (es el `client_request_result` de la arquitectura §7) | `search_id`, `position`, `group` (`DISPONIBLE`, `OTRA`, `PAR`), `recommended`, `item`, `observation_ids` (1 o 2), `retailer`, `store_code`, `seller`, `condition`, `price`, `shipping`, `total`, `tax_estimate`, `availability`, `confidence`, `price_quality`, `extracted_at`, `url`, `reason`, `marks` (por ejemplo "confirmar 3 piezas"), `savings`, `savings_pct`, `trip_cost`, `delivery_cost` |

`crawl_job` (TAB-21) suma `search_id` nulo y `query` nulo. Montos `NUMERIC(12,2)`; porcentajes `NUMERIC` sin escala. `oip_ingesta` recibe `INSERT, UPDATE` en TAB-30 y TAB-31; `oip_lector`, `SELECT`; `oip_avisos`, `SELECT` y `UPDATE (late_notified_at, ready_notified_at)` en TAB-30. Bajada limpia.

**Ajustes de T73 (2026-12-18):** la columna `group` de TAB-31 se llama `option_group` (`GROUP` es palabra reservada de SQL) y `observation_ids` es un arreglo de texto. TAB-30 suma `items` (los modelos o códigos, para el aviso 🔎 sin leer el alias), `planned_at`, `suggested_modality` y `tax_rate_pct`; `config_version_id` es la versión con que se cargó la solicitud. Sin `FOREIGN KEY` entre partes (cada parte tiene su propio esquema, como en A): `client_request_id` y `crawl_job.search_id` no la llevan, y la parte D se baja sin tocar la cola. Permisos: `oip_ingesta` también `DELETE` en TAB-31 (la lista se vuelve a armar) y `SELECT` en `client_request` **por columnas, sin `client_alias`**; `oip_avisos` también `SELECT` en TAB-31 (la recomendada del 🔎). El disparo es en el `tick` de `oip-ingesta` (no en el cargador), solo para solicitudes cargadas con configuración "4" o posterior; la búsqueda corre **antes** que el planificador de A. Home Depot por SerpApi (DEC-355): su tope de 8 al día lo gastan juntos los `TRACK` y los `REQUEST` (el planificador de A también cuenta los `REQUEST`), y si no alcanza para todos los modelos el comercio sale "no consultado (tope diario)"; como el resto de SerpApi, no sigue el horario de la fase 1. Amazon (ficha) sale "no consultado (sin adquisición)" hasta T70/T75. El detalle está en el docstring de `oip.busqueda.servicio`.

**Ajustes de T74 (2026-12-18):** el tablero necesita leer la solicitud (alias, cantidad, estados aceptados, modalidad y código postal), y MIG-0006 no le dio a `oip_lector` nada de `client_request`. **MIG-0012** `0012_lector_solicitudes` le da `SELECT` solo en esas columnas y en `id` (ni `items`, ni la carga, ni la llave de idempotencia); su bajada lo quita. Como dice §9, el alias y el código postal **solo** se ven en las pantallas: `GET /api/v1/solicitudes` y su CSV no los llevan. El CSV trae una fila por opción de TAB-31 con su búsqueda delante y, como los demás CSV del tablero (parte C, CTR-10), las cifras guardadas sin formato (`299.00`); el formato de la guía §11 (`$299.00`, `11.7 %`, "hace 15 min") va en la pantalla y en el `texto` de cada monto del JSON. La tasa de impuesto se muestra tal como está en la configuración (`7.75 %`), sin redondearla a 1 decimal. El detalle enlaza la ficha del artículo en Artículos (el producto de la observación de la opción) y la publicación en el comercio.

### 6. Configuración (CTR-29; PAR-18)

```yaml
schemaVersion: "4"                  # "4" = "3" + client_search (la parte A sigue obligatoria)
client_search:                      # PAR-18 [RN-011 v2]
  max_age_minutes: 60
  default_conditions: [new]         # [DEC-246]
  zones: [ZONA_1, ZONA_2]           # catálogo Zona de la parte C
  max_stores_per_retailer: 5
  max_candidates: 3
  combine: {max_retailers: 2, min_savings_pct: 10}   # 1 = no juntar piezas
  response_minutes: 60
  default_tax_rate_pct: 7.75        # [S-25] en puntos, como el resto de la configuración
  tax_by_postal_code: {}            # "92174": 7.75 (código postal entre comillas) → tasa en puntos; vacío al inicio
```

"1" a "3" se siguen leyendo; `leer_captura` toma `default_conditions` de aquí (cierra DEC-246).

**Ajustes de T72 (2026-12-18):** las tasas van en puntos (`7.75`), como `taxes.fallback_rate_pct`, y no como fracción de texto; `zones` usa el catálogo `Zona`. La plantilla `acquisition.retailers.homedepot.search_url` sale de este esquema: con DEC-355 la consulta directa de Home Depot está en espera y la forma de buscar en Home Depot (por ejemplo, el buscador de SerpApi) se decide antes de T75. La configuración de producción (`config/oip-config.yaml`) sigue en "3" hasta el despliegue de T76, para que Jesús pueda seguir cargando cambios de "3" con la imagen actual. La migración y las tablas de la parte D se renumeraron (MIG-0011, TAB-30 y TAB-31) porque MIG-0010 y TAB-26 a TAB-29 ya las usó la parte A (T65 y T77).

### 7. Avisos (guía de estilo §10; DEC-351 21)

- **🔎 Búsqueda lista** — `🔎 <b>Búsqueda N lista</b>` · modelo · recomendada (comercio y sucursal, total, disponibilidad) · ahorro si hay · costos aparte si aplican · enlace al detalle en el tablero. Sin opciones disponibles: "Sin opciones disponibles: repetir la búsqueda más tarde".
- **🛑 Búsqueda N sin terminar a la hora** — comercios que faltan; enlace al parcial.
- Ninguno lleva el alias. Pasan por la ventana de avisos de C como avisos operativos (no cuentan para el límite de oportunidades).

### 8. Contratos

| ID | Contrato | Forma |
|---|---|---|
| CTR-29 | Configuración "4" | §6 |
| CTR-30 | `RepositorioBusqueda` (Protocol) | `crear(solicitud, ahora)`, `pendientes(ahora)`, `ligar_trabajo(busqueda, job)`, `observaciones(busqueda)`, `guardar_lista(busqueda, lista, estado, ahora)`, `marcar_aviso(busqueda, tipo, ahora)`, `listar(filtros)`, `detalle(id)`; misma batería en memoria y PostgreSQL |
| CTR-31 | Tablas TAB-30 y TAB-31 y columnas nuevas de TAB-21 | §5 |
| CTR-32 | CTR-24 v1.1 (API de `oip-ingesta`) | `POST /v1/trabajos/tomar` agrega `query` (nulo salvo `REQUEST`) y `stores` (lista de `storeCode`). Compatible: un Worker v1 ignora los campos |
| CTR-33 | CLI | `oip solicitud buscar <id>`; `oip solicitud estado <id>` |
| CTR-34 | API y CSV | `GET /api/v1/solicitudes?desde&hasta&estado` y `GET /api/v1/solicitudes/{id}` (JSON, montos como texto); CSV con las columnas de TAB-31 y las cifras con el formato de la guía §11 |

### 9. Seguridad

| Tema | Medida |
|---|---|
| Quién consulta | Solo el Worker; el servicio de búsqueda solo crea trabajos. `scripts/check-egress.sh` sin cambios |
| Datos del cliente | Solo alias (ya en B); no sale en logs, excepciones, avisos ni en el CSV de la API pública; en el tablero sí (es para Jesús). Al escribirlo ahí se rechazan correos y teléfonos (§12) |
| Tablero | Mismo acceso de C (DEC-346); la API sigue de solo lectura. Pedir una búsqueda exige sesión de usuario y usa el rol `oip_config` (§12) |

### 10. Estrategia de pruebas

| Nivel | Qué | Dónde |
|---|---|---|
| Unitarias puras | Motor con los números de D1 a D6 y sus límites (ahorro exactamente 10%, empate con mismo envío y confianza, cantidad sin dato) | `tests/test_t72_*.py` |
| Servicio | `planear` con reloj falso: caché de 59 y 61 min, pausa, sin adquisición, tope; cierre a los 60 min y re-armado (D7, D8) | `tests/test_t73_*.py` |
| Integración | Repositorio en memoria y PostgreSQL + TimescaleDB; MIG-0011 sube y baja | Core |
| Worker | Modo `REQUEST` contra un sitio sintético local (`http.server` en 127.0.0.1): buscador, 3 candidatas, tiendas | `oip-worker` |
| Tablero | Vistas y CSV con `TestClient` | Core |
| Punta a punta | Una solicitud real en la PC de Jesús y Rocky (T76) | Jesús, por Remote Control |

### 11. Tabla de ADR

| ADR | Tema | Este diseño |
|---|---|---|
| ADR-005 | Producto ≠ publicación | Respeta (la coincidencia es por producto; cada opción es una publicación) |
| ADR-010 | Cola en Postgres | Respeta (usa la cola de A) |
| ADR-021 | F1 y F2 sobre un mismo motor de adquisición | Respeta |
| ADR-022 | Core + Worker, dos repos | Respeta |
| ADR-023 | Consulta responsable | Respeta (prioridad sin límites distintos) |
| ADR-027 | Contratos versionados | **Toca:** CTR-24 sube a v1.1 compatible (`query`, `stores`) |
| ADR-028 | Migraciones | Respeta (MIG-0011 con bajada y prueba) |

### 12. Pedir la búsqueda desde el tablero (T80; DEC-364)

| ID | Módulo | Hace | No hace |
|---|---|---|---|
| CMP-98 | `oip/busqueda/alta.py` | Pasa lo escrito a `client_request` con `leer_captura`, con un mensaje por campo, y dice qué pasaría hoy con cada comercio usando `planear`. Puro | Reloj, I/O |
| CMP-99 | `oip/persistencia/busqueda/alta.py` | `RepositorioAltas` (CTR-37) en memoria y PostgreSQL: `load_run`, `client_request` y `client_search` en una transacción | Leer el alias o el código postal |
| CMP-100 | `oip/web/vistas/solicitudes.py` y plantillas | `GET` y `POST /solicitudes/nueva`, y `POST /solicitudes/nueva/vista-previa` | Consultar comercios |

- **CTR-37:** guarda una solicitud y devuelve el número de su búsqueda. La identidad es la huella de la captura (la misma del cargador), con candado por huella: varios clics a la vez dejan una sola búsqueda.
- **MIG-0014** `0014_solicitud_en_tablero`: permisos del rol `oip_config` y el resultado `POR_ELEGIR` de TAB-30 (§13), sin tablas, secretos ni roles nuevos.
- **Respuestas:** 303 al detalle; 422 con lo escrito y el error en su campo; 409 si hoy ningún comercio se puede consultar; 403 con un token o desde otro sitio; 503 si la configuración no trae la parte D.
- **Después de guardar** no hay camino nuevo: `oip-ingesta` planea la búsqueda como cualquier otra. El detalle avisa si el Worker no ha dado señales.

### 13. Buscar por nombre y elegir (T82; DEC-366)

1. El texto va tal cual en `query` del `REQUEST`. El Worker entrega las candidatas del buscador, coincidan o no (CTR-24 sin cambios).
2. `DatoBusqueda.pedido` dice con qué texto salió cada una. `armar_opciones`, si ningún producto es ese modelo, las deja en "otras" sin artículo (`item` nulo, motivo `SOLO_POR_NOMBRE`), y el resultado es `POR_ELEGIR`.
3. `DetalleSolicitud.por_elegir` junta una por producto y `POST /solicitudes/{n}/elegir` guarda la solicitud del modelo exacto con CTR-37.
4. La búsqueda nueva usa lo ya consultado (menos de 1 h, en línea y en cada tienda del pedido). `ya_consultado` deja 5 minutos de margen para que siga vigente cuando `oip-ingesta` la planee.

5. Cada artículo de "¿Cuál es?" dice si hay existencia, con la regla de RN-011 v2 §4.1, y lo disponible va primero (82.4). Home Depot a veces no da existencia de un artículo: se puede elegir, pero no se recomienda.

**Límite:** un comercio cuyo buscador no da modelo ni código de barras no permite elegir. Las candidatas quedan como publicaciones, igual que en T75, y el seguimiento diario las puede consultar.

### 14. Cuando el Worker ya no tiene consultas (T84; DEC-369)

El Worker lleva su propia cuenta de SerpApi, que incluye lo que OIP no pidió (las muestras de `oip-worker serpapi muestras`). Al llegar a su tope entrega `PRESUPUESTO_AGOTADO` sin consultar.

1. `RepositorioAdquisicion.sin_presupuesto(desde, hasta)` da el comercio y el trabajo de cada `PRESUPUESTO_AGOTADO` de TAB-22.
2. Al armar, un comercio cuyos trabajos salieron todos así queda `TOPE_DIARIO`, no `ERROR_CONSULTA`.
3. Con uno en el día de PAR-01, `planear` ya no le pide búsquedas a ese comercio ni a los que usan el mismo servicio (`sin_cupo_externo`), salvo que los datos de hace menos de 1 h alcancen. `Hoy` lo dice con `ConsultasDeHoy.agotadas`.

4. El Worker guarda la misma reserva que `client_reserve` (`[serpapi] clientes`; T91, DEC-376). Cuando solo queda ella, lo que no es de un cliente sale `RESERVADO_CLIENTES`: tampoco es consulta ni se reintenta, pero no cierra las búsquedas del día (punto 3).

**Límites:** el primer `PRESUPUESTO_AGOTADO` del día no se puede prever, porque el latido de CTR-24 no trae la cuenta del Worker. El código es el mismo para el tope del mes: ahí el aviso "Mañana se renuevan" no se cumple y se repite cada día. Subir el tope del Worker a medio día no se nota hasta el siguiente.

### 15. Consultas extra para un cliente (T102; DEC-389)

Cuando a un comercio de un servicio externo no le alcanza el cupo de hoy, Jesús puede buscar de todos modos. Sin pedirlo, nada cambia.

1. **Tablero:** una casilla en Nueva búsqueda y el botón "Buscar de todos modos" en el detalle de una búsqueda terminada que dejó un comercio en `TOPE_DIARIO` (`POST /solicitudes/{n}/extra`). Las dos dicen cuántas consultas extra usa y cuántas quedan en el mes, según el último reporte de la PC (TAB-36). Si no alcanzan, no se ofrece ni se guarda; sin reporte, se deja pedir y decide el Worker.
2. **MIG-0021:** `client_search.extra` (lo pidió) y `crawl_job.extra` (ese `REQUEST` sale del mes).
3. `planear(..., extra=True)` consulta a los comercios sin cupo y marca **solo** los trabajos de esos; los que sí tienen cupo gastan lo del día, como siempre. Las pausas, los comercios apagados y el tope de la fase 1 siguen mandando.
4. Un trabajo marcado no cuenta en el tope del día, ni en el Core ni en el Worker (CTR-24 v1.5, `extra`): no le quita nada al seguimiento ni a otro cliente. El Worker solo revisa que quepa en el mes, y ese tope nunca se rebasa.

**Límite:** lo que se gasta de más un día falta al final del mes si cada día se usa el tope completo.

## Risks / Trade-offs

- **Hora de respuesta contra la IP de casa** (R-D1): los trabajos de cliente no saltan el horario ni el tope; a cambio, la búsqueda puede quedar parcial fuera de horario.
- **Buscador de Home Depot** (R-D2): la coincidencia la decide el Core; si el buscador cambia, la bitácora de A lo muestra y la PoC-A deja muestras.
- **Pocas opciones al principio** (R-D3): aceptado por DEC-350.

## Migration Plan

1. T72 sube la configuración a "4" y deja el motor (sin base de datos).
2. T73 escribe MIG-0011 con bajada y engancha el servicio al `tick` de `oip-ingesta`.
3. T74 y T75 agregan la vista y el modo `REQUEST` del Worker.
4. T76: Jesús actualiza `oip-web`, `oip-ingesta`, `oip-avisos` y el Worker y carga una solicitud real.
5. Vuelta atrás: bajar MIG-0011 y volver a la configuración "3"; la captura `client_request` sigue cargando como hoy.

## Open Questions

Ninguna bloquea.
