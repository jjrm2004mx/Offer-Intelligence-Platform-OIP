# API de lectura de OIP (borrador)

**Qué es:** los endpoints de **solo lectura** que necesitan las pantallas de
[mapa-de-pantallas.md](mapa-de-pantallas.md), dentro de la arquitectura hexagonal del Core. Es
insumo para el diseño de la parte C del REQ-2026-0001, que es donde vive la API (§3.3 punto 7,
DEC-218): "da lo mismo que el tablero, con los filtros del punto 5".
**Estado:** BORRADOR · 2026-12-01 · issue #71. Para decidir el 7 de dic.
([preguntas-para-jesus.md](preguntas-para-jesus.md)). Desde DEC-360, las filas y los detalles traen además
`titulo` (como lo publica el comercio) y `categoria`. La API sigue siendo solo de lectura: los valores de
Configuración se cambian desde el tablero, con sesión, nunca con un token (DEC-361).

---

## 1. Principios

1. **Solo `GET`.** Nada escribe: el seguimiento, las capturas y las re-consultas quedan fuera.
2. **El motor no se toca.** `oip.evaluacion` no sabe que la API existe; la API solo lee lo que el
   motor guardó.
3. **Las consultas van detrás de un protocolo** (un puerto), como `Repositorio` (CMP-20): un
   adaptador PostgreSQL y uno en memoria, con la misma batería de contrato (como
   `tests/test_repositorios.py`).
4. **Rol de base de datos de solo lectura** (como DEC-180 para Metabase): la API nunca se
   conecta como el dueño `oip`.
5. **Dinero como texto decimal**, nunca como número de punto flotante. Cada cifra trae su valor
   exacto y su texto ya formateado por `oip.dinero`, el único módulo que redondea.
6. **Códigos y etiquetas:** cada código va con su texto en español (DEC-199), desde un solo
   archivo de textos (guía §11).
7. **A un instante:** toda lista y toda serie acepta `al` (un instante); nada posterior a él entra
   en la respuesta, igual que en `Repositorio` (las rutas por id devuelven un registro que no
   cambia). "Vigente" se calcula **a ese instante**: una reevaluación posterior a `al` no oculta
   la evaluación que estaba vigente en `al`.
8. **Nada consulta comercios** (DEC-041, DEC-173): ni la API ni la UI tienen clientes HTTP; los
   enlaces a comercios salen del dato.

## 2. Dónde vive

```
 Navegador (VPN + usuario)              Otro cliente (VPN + token)
          |                                        |
 +--------v------------------+       +-------------v-------------+
 | oip.web: vistas HTML      |       | oip.web: /api/v1          |   adaptadores de entrada
 | (HTMX, Jinja2)            |       | (JSON y CSV)              |   (FastAPI)
 +--------------+------------+       +-------------+-------------+
                 \___________________  ___________/
                                     \/
                 +------------------------------------------+
                 | oip.lectura (aplicación)                 |
                 |  - ConsultasLectura: el puerto           |
                 |  - modelos de lectura y filtros          |
                 |  - textos: código -> etiqueta            |
                 +--------------------+---------------------+
                                      | lo implementan
                 +--------------------v---------------------+
                 | oip.persistencia.lectura                 |   adaptadores de salida
                 |  - postgres: SQLAlchemy Core, rol lector |
                 |  - memoria: para las pruebas             |
                 +--------------------+---------------------+
                                      |  solo SELECT
                          PostgreSQL + TimescaleDB (TAB-01 a TAB-12)

 oip.evaluacion (motor) y oip.entradas: sin cambios. oip.lectura solo usa sus catálogos y tipos.
```

**Reglas de dependencia:** `oip.web` → `oip.lectura` ← `oip.persistencia.lectura`.
`oip.lectura` no importa FastAPI ni SQLAlchemy; el motor no importa nada de esto.

**Por qué un puerto aparte y no ampliar `Repositorio`:** `Repositorio` es el contrato del
cargador y del ensamblador (lo que el motor necesita); las pantallas piden otra forma (listas con
uniones, filtros y paginación) y otro rol de base de datos. El adaptador PostgreSQL de lectura
**reutiliza** lo que ya existe, sin repetir reglas: los metadatos de `oip.persistencia.tablas`, la
reconstrucción de registros de `_evaluaciones.evaluacion_de_filas` y, sobre todo, la **consulta
temporal** de `RepositorioPostgres.oportunidades_abiertas(instante)`: el orden de DEC-291 hasta un
instante, con las reevaluaciones que existían en ese instante. No se usa la vista fija
`open_opportunity`, que solo dice lo vigente **ahora**. Esa consulta se lleva a una sola función
de `oip.persistencia`, con el filtro de resultado como opción, para que el repositorio y la API
compartan la misma definición de "vigente" (mapa §7 punto 1).

### El puerto `ConsultasLectura`

| Método | Filtros principales | Devuelve | Lee |
|---|---|---|---|
| `resumen(al)` | — | Embudo y hora del último dato | `load_run`, `evaluation` |
| `evaluaciones(filtro, orden, pagina, al)` | vista (vigentes o historial), resultado, nivel, canal, comercio, categoría, calidad, confianza, motivo, fechas, ya no recomendada | Página de filas | `evaluation`, `evaluation_channel`, `listing`, `product`, `price_observation` |
| `evaluacion(id)` | — | Detalle completo (o el de un rechazo) | TAB-10, TAB-11, `config_version`, TAB-05 a TAB-07 |
| `entrada(id)` | — | `input_snapshot` tal cual | `evaluation.input_snapshot` |
| `cadena(id, al)` | — | Evaluaciones anteriores y posteriores, hasta `al` | `evaluation.previous_evaluation_id` |
| `revision_manual(filtro, orden, pagina, al)` | motivo, comercio, categoría, canal por revisar | Página de filas | evaluación vigente a `al` con `REVISION_MANUAL` |
| `articulos(filtro, orden, pagina, al)` | texto, categoría, comercio, con oportunidad, en revisión, origen (ofertas o clientes, DEC-382) | Página de artículos | `product`, `product_identifier`, `listing`, TAB-05, TAB-06 |
| `articulo(id, al)` | — | Ficha | ídem, más `evaluation` |
| `precios(id, desde, hasta, comercio, al)` | — | Serie por publicación | `price_observation` |
| `disponibilidad(id, desde, hasta, comercio, al)` | — | Serie por publicación | `availability_observation` |
| `amazon(id, desde, hasta, al)` | — | Serie | `amazon_listing_observation` |
| `capturas(id, al)` | — | Comparables, estimados, MSRP, demanda local; cuáles se pusieron en el tablero y si falta recalcular (DEC-374) | TAB-09, TAB-35 |
| `cargas(filtro, pagina, al)` | fechas, con rechazos, formato | Página de cargas | `load_run` |
| `carga(id)` | — | Detalle con rechazos y evaluaciones | `load_run`, `load_rejection`, `evaluation` |
| `configuracion(id)` | — | Versión, huella, fecha y versiones de RN | `config_version` |

Reglas del puerto, copiadas en espíritu de `Repositorio`: solo lee; nunca devuelve datos
posteriores a `al` (`observed_at`, `captured_at`, `evaluated_at`, `started_at` o `loaded_at` ≤
`al`; en las series, `hasta` nunca pasa de `al`); un id del tipo equivocado levanta `TypeError`
sin el valor; ningún mensaje lleva SQL, URL, contraseñas ni valores de un registro (RNF-8,
DEC-181); **no decide** nada.

## 3. Convenciones

| Tema | Regla |
|---|---|
| Base | `/api/v1/...`, JSON en UTF-8. Las vistas HTML usan las mismas consultas en `/...` |
| Monto | `{"valor": "61.44", "texto": "$61.44"}`; negativos `"texto": "−$9.21"` (como `reporting.usd`) |
| Porcentaje | `{"valor": "<sin redondear>", "texto": "81.5 %"}`; el texto lo da `oip.dinero.formatear_porcentaje` |
| Código | `{"codigo": "COMPRAR_YA", "texto": "Comprar ya"}` |
| Fecha y hora | ISO 8601 en UTC (`"2026-11-30T17:00:00Z"`) y `"texto"` en hora de Tijuana (`"30 nov 2026, 09:00"`); "hace 2 h" lo calcula la vista |
| Ausencia | `null`; la UI muestra `—` |
| Ids | UUID como texto; la versión de configuración es un entero |
| Filtros con varios valores | Parámetro repetido: `nivel=COMPRAR_YA&nivel=MUY_RECOMENDABLE`. Los códigos cerrados (resultado, nivel, canal, motivo, categoría…) se validan contra `oip.catalogos`; el comercio, contra los comercios de la configuración vigente (PAR-02) más `particular`, porque no es un catálogo cerrado |
| Orden | `orden=nivel,-rendimiento`; solo columnas de una lista permitida (nunca texto libre en el SQL) |
| Paginación | Por cursor: `limite` (50 por omisión, máximo 200) y `despues_de`; la respuesta trae `siguiente` |
| Instante | `al=2026-11-30T09:00:00-08:00` en toda lista y serie (por omisión, ahora); "vigente" y las series se calculan hasta ese instante |
| CSV | `formato=csv` en toda lista: mismas filas y columnas que la pantalla (REQ §3.3 punto 5, C12) |
| Errores | `application/problem+json` con un mensaje en español, sin eco del valor recibido |

## 4. Endpoints

| Ruta | Pantalla | Parámetros |
|---|---|---|
| `GET /api/v1/resumen` | Oportunidades (embudo) | `al` |
| `GET /api/v1/evaluaciones` | Oportunidades, Historial, Solo referencia | `vista`, `resultado`, `nivel`, `canal`, `comercio`, `categoria`, `calidad`, `confianza`, `motivo`, `desde`, `hasta`, `ya_no_recomendada`, `orden`, `limite`, `despues_de`, `al`, `formato` |
| `GET /api/v1/evaluaciones/{id}` | Detalle | — (una evaluación no cambia) |
| `GET /api/v1/evaluaciones/{id}/entrada` | Detalle: "Descargar entrada" | — |
| `GET /api/v1/evaluaciones/{id}/cadena` | Detalle: historia | `al` |
| `GET /api/v1/revision-manual` | Revisión manual | `motivo`, `comercio`, `categoria`, `canal_por_revisar`, `orden`, `limite`, `despues_de`, `al`, `formato` |
| `GET /api/v1/articulos` | Artículos | `q`, `categoria`, `comercio`, `con_oportunidad`, `en_revision`, `origen`, `orden`, `limite`, `despues_de`, `al`, `formato` |
| `GET /api/v1/articulos/{id}` | Ficha del artículo | `al` |
| `GET /api/v1/articulos/{id}/precios` | Ficha: gráfica | `desde`, `hasta`, `comercio`, `al` |
| `GET /api/v1/articulos/{id}/disponibilidad` | Ficha: disponibilidad | `desde`, `hasta`, `comercio`, `al` |
| `GET /api/v1/articulos/{id}/amazon` | Ficha: Amazon | `desde`, `hasta`, `al` |
| `GET /api/v1/articulos/{id}/capturas` | Ficha: venta local | `al` |
| `GET /api/v1/cargas` | Cargas | `desde`, `hasta`, `con_rechazos`, `formato_archivo`, `limite`, `despues_de`, `al`, `formato` |
| `GET /api/v1/cargas/{id}` | Detalle de carga | — |
| `GET /api/v1/cargas/{id}/rechazos` | Detalle de carga | `motivo` (código base, como `CAMPO OBLIGATORIO FALTANTE`, que da todos; o con su campo, `CAMPO OBLIGATORIO FALTANTE (exchangeRate)`, que da solo ese), `formato` |
| `GET /api/v1/configuraciones/{id}` | Detalle: versión | — |
| `GET /api/v1/catalogos` | Filtros de todas | — (códigos y etiquetas) |
| `GET /api/v1/viajes` | Viajes; Oportunidades: "En espera" (T60) | `al` |
| `GET /api/v1/avisos` | Oportunidades: "Aviso no entregado" (T60) | `estado` (hoy solo `no_entregado`, obligatorio), `al` |
| `GET /api/v1/tiendas/avisos` | Tiendas: precios distintos y "registra la distancia" (T60) | `al` |

No hay endpoints sin credenciales: la salud del contenedor se revisa con un comando dentro de él
(`podman healthcheck`), no con una ruta abierta, para que C13 (b) se cumpla sin excepciones.

### Ejemplos de respuesta

Datos **sintéticos** de la demo del Inc. 1 (`demo/README.md`, PR #72); `"…"` = valor que la demo
no publica.

**`GET /api/v1/evaluaciones?vista=vigentes&resultado=NIVEL_ASIGNADO&orden=nivel,-rendimiento`**

```json
{
  "al": "2026-11-30T17:00:00Z",
  "filas": [
    {
      "id": "…",
      "producto": "Sierra circular 7-1/4 pulg. (demo)",
      "comercio": {"codigo": "homedepot", "texto": "Home Depot"},
      "sucursal": null,
      "precio": {"valor": "22.00", "texto": "$22.00"},
      "descuento_real": {"valor": "…", "texto": "81.5 %"},
      "resultado": {"codigo": "NIVEL_ASIGNADO", "texto": "Oportunidad"},
      "nivel": {"codigo": "COMPRAR_YA", "texto": "Comprar ya"},
      "canal_del_nivel": {"codigo": "amazon", "texto": "Amazon"},
      "canal_elegido": {"codigo": "amazon", "texto": "Amazon"},
      "margen_neto": {"valor": "61.44", "texto": "$61.44"},
      "margen_ajustado": {"valor": "52.27", "texto": "$52.27"},
      "unidades": 3,
      "rendimiento_mensual": {"valor": "…", "texto": "…"},
      "calidad_precio": {"codigo": "…", "texto": "…"},
      "confianza": null,
      "ya_no_recomendada": false,
      "observada": {"utc": "…", "texto": "…"},
      "evaluada": {"utc": "2026-11-30T17:00:00Z", "texto": "30 nov 2026, 09:00"},
      "enlace_comercio": "…"
    }
  ],
  "siguiente": null
}
```

**`GET /api/v1/evaluaciones/{id}`** (recortado)

```json
{
  "id": "…",
  "resultado": {"codigo": "NIVEL_ASIGNADO", "texto": "Oportunidad"},
  "motivo_principal": null,
  "motivos": [],
  "marcas": [],
  "en_una_frase": "Precio habitual $119.00 y hoy $22.00: 81.5 % abajo de verdad. En Amazon a $119.00 ganas $52.27 por unidad",
  "precio": {
    "oferta": {"valor": "22.00", "texto": "$22.00"},
    "antes": {"valor": "129.00", "texto": "$129.00"},
    "descuento_anunciado": {"valor": "…", "texto": "…"},
    "precio_habitual": {"valor": "…", "texto": "$119.00", "fuente": "historial_propio", "episodio": null},
    "descuento_real": {"valor": "…", "texto": "81.5 %"},
    "mercado_hoy": {"valor": "…", "texto": "…"},
    "msrp": null,
    "minimo_60_dias_amazon": {"valor": "…", "texto": "…"},
    "precio_venta_amazon": {"valor": "…", "texto": "$119.00"},
    "calidad": {"codigo": "…", "texto": "…"}
  },
  "canales": [
    {
      "canal": {"codigo": "amazon", "texto": "Amazon"},
      "elegido": true,
      "estado": {"codigo": "DISPONIBLE", "texto": "Disponible"},
      "causas": [],
      "precio_venta": {"valor": "119.0000", "texto": "$119.00"},
      "costo_venta": {"valor": "…", "texto": "…"},
      "margen_neto": {"valor": "61.44", "texto": "$61.44"},
      "margen_ajustado": {"valor": "52.27", "texto": "$52.27"},
      "unidades": 3,
      "nivel_calculado": {"codigo": "COMPRAR_YA", "texto": "Comprar ya"},
      "nivel": {"codigo": "COMPRAR_YA", "texto": "Comprar ya"},
      "ganancia_total": {"valor": "…", "texto": "…"}
    },
    {
      "canal": {"codigo": "local", "texto": "Venta local"},
      "elegido": false,
      "estado": {"codigo": "CERRADO", "texto": "Cerrado"},
      "causas": [{"codigo": "DEMANDA LOCAL BAJA", "texto": "Demanda local baja"}],
      "nivel": null
    }
  ],
  "datos_usados": {"observaciones": [{"id": "…", "fecha": "…"}], "configuracion": 1, "versiones_rn": {"RN-009": 2}},
  "historia": {"anterior": null, "referencias_cambiadas": [], "ya_no_recomendada": false}
}
```

En una evaluación **descartada, de solo referencia o en revisión manual** no hay canal elegido
(DEC-306): `canal_elegido` es `null` y ningún canal lleva `"elegido": true`; los canales
conservan sus números, su `nivel_calculado` y su `nivel`. Una fila guardada antes de T31 con
`chosen_channel` en uno de esos resultados se lee igual, sin canal elegido; la fila no se
reescribe (design.md §10 punto 6).

**`GET /api/v1/cargas/{id}/rechazos`**

```json
{
  "carga": {"archivo": "inc1-ver-el-motor.jsonl", "cargados": 21, "rechazados": 4, "duplicados": 0},
  "filas": [
    {"renglon": 22, "tipo": {"codigo": "observation", "texto": "Observación de precio"}, "motivo": {"codigo": "PRECIO INVÁLIDO", "texto": "Precio inválido"}, "campo": null, "que_significa": "El precio es cero, negativo o no es un número"},
    {"renglon": 24, "tipo": {"codigo": "local_comparable", "texto": "Comparable local"}, "motivo": {"codigo": "CAMPO OBLIGATORIO FALTANTE (exchangeRate)", "texto": "Campo obligatorio faltante (exchangeRate)"}, "campo": "exchangeRate", "que_significa": "Falta un dato obligatorio o su valor no es válido"}
  ]
}
```

**Error** (`GET /api/v1/evaluaciones?nivel=URGENTE`)

```json
{"type": "about:blank", "title": "Parámetro inválido", "status": 400, "detail": "nivel: código fuera del catálogo"}
```

## 5. Seguridad

| Tema | Regla | Fuente |
|---|---|---|
| Red | `oip-api` publica solo en `127.0.0.1`; se llega por la VPN del servidor (el túnel SSH solo para desarrollo). Desde internet no hay respuesta | DEC-178; REQ §10; C13 (a) |
| Autenticación | UI: usuario y contraseña con sesión en cookie `HttpOnly` y `SameSite=Strict`. API: token (`Authorization: Bearer`). Hash de la contraseña y del token como `podman secret` | REQ §10 (pide "token para la API"); C13 (b) y (c) |
| Accesos denegados | Se registran: hora, ruta y causa (sin credencial, credencial inválida); nunca el token ni la contraseña | REQ §10; C13; DEC-181 |
| Base de datos | Rol propio de solo lectura (`oip_lector`, nombre por decidir): `SELECT` solo en lo que lee la API, `default_transaction_read_only`, `statement_timeout`, límite de conexiones; nunca el dueño `oip`. Antes, el `REVOKE ... FROM PUBLIC` en `oip` que quedó pendiente en la nota del Inc. 1 | DEC-180; `docs/incrementos/inc1-ver-el-motor.md` |
| Escritura | Solo rutas `GET`, y el rol no puede escribir: dos capas | — |
| HTML | Títulos y enlaces vienen de los comercios: no son confiables. Escape automático; solo enlaces `http`/`https`; `rel="noopener noreferrer"`; `Referrer-Policy: same-origin` (con `no-referrer` el navegador manda `Origin: null` y el formulario de entrada se rechaza; fuera del servicio no sale `Referer` igual); CSP sin `unsafe-inline` | Arquitectura §10 (SSRF y validación de URL) |
| CSV | Una celda que empieza con `=`, `+`, `-`, `@` o tabulador se exporta con un apóstrofo delante (inyección de fórmulas en hojas de cálculo) | — |
| Errores y logs | Sin SQL, sin valores, sin trazas al usuario | RNF-8, DEC-181 |
| Datos personales | Clientes solo por alias (la parte D no entra en el MVP); de un particular, solo la publicación | R-20, DEC-150 |
| Comercios | Sin clientes HTTP; ningún dominio de comercio en el código ni en las plantillas (`check-egress.sh` ampliado) | DEC-041, DEC-173 |

Todo lo de esta tabla es **cambio de seguridad**: lleva revisión independiente. El formato de
cifras toca `oip.dinero`: **cambio de dinero**, también con revisión independiente.

## 6. Rendimiento

- Índices que ya existen y sirven: `ix_evaluation_listing_id_evaluated_at`,
  `ix_evaluation_product_id_result`, `ix_price_observation_listing_id_observed_at`,
  `ix_price_observation_product_id_observed_at`,
  `ix_availability_observation_listing_id_observed_at` e
  `ix_amazon_listing_observation_product_id_observed_at`.
- `open_opportunity` (TAB-12) y la consulta temporal de `oportunidades_abiertas(instante)` usan
  un orden por publicación con subconsultas por evaluación. Con el volumen de la parte A hará
  falta el índice que `tasks.md` (T27) dejó fuera de la parte B; la consulta de la evaluación
  vigente con cualquier resultado (mapa §7 punto 1) tendrá la misma necesidad.
- Paginación por cursor, `limite` máximo 200 y `statement_timeout` en el rol.

## 7. Pruebas

- Batería de contrato del puerto sobre los dos adaptadores (memoria y PostgreSQL), como
  `tests/test_repositorios.py`, con `@pytest.mark.scenario("C12")` para filtros y CSV.
- C13 es prueba de host: la hace Jesús con el runbook (REQ §12).
- Datos sintéticos; ninguna prueba abre una URL ni nombra un comercio fuera de la configuración.
- `httpx` (para el `TestClient`) solo en `[dev]`; `tests/test_t01_tester.py` sigue impidiendo
  clientes HTTP entre las dependencias del Core. Si Jesús aprueba FastAPI (decisión 2 de
  [preguntas-para-jesus.md](preguntas-para-jesus.md)), su lista fija se actualiza en el mismo PR
  de la UI, con la justificación.
- Si se aprueba recalcular el desglose de costos al leer (decisión 3), una prueba por escenario
  de la parte B comprueba que las partes suman exactamente los totales guardados.
