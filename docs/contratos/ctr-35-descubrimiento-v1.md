# CTR-35 — Descubrimiento v1: JSON de formato fijo y página local del Worker

Contrato nuevo de DEC-355 (registro §9.35), del change `req-2026-0001-a-adquisicion` (`design.md` §13). Vive en los dos repos (DEC-174): aquí y en `oip-worker/docs/contratos/ctr-35-descubrimiento-v1.md`. Si cambia en uno, cambia en el otro en el mismo ciclo.

**Qué fija:** el documento JSON con lo que se vio en **una página de ofertas** de un comercio, y la página local del Worker que lo recibe. El formato **no depende de la fuente**: hoy lo llena la tarea de Claude in Chrome en el navegador de Jesús (`fuente: "navegador"`); mañana puede llenarlo una API o un servicio de terceros desde el VPS (`fuente: "api"`), sin tocar el Core.

**Lado del Worker:** T69 (página local, `descubrimiento.toml`, validación, bandeja). **Lado del Core:** T77 (`POST /v1/descubrimientos` de CTR-24, catálogo de descubiertos).

## 1. Documento (`oip-descubrimiento/1`)

Una página de ofertas = un documento. UTF-8, sin BOM.

```json
{
  "schema": "oip-descubrimiento/1",
  "fuente": "navegador",
  "comercio": "homedepot",
  "pagina": {
    "categoria": "tool-deals",
    "url": "https://www.homedepot.com/b/Tool-Savings/N-5yc1vZ1z1zuqf?Nao=24",
    "nao": 24,
    "tienda": "1034",
    "vistoEn": "2026-12-17T10:03:00-08:00",
    "estado": "OK",
    "motivo": null
  },
  "productos": [
    {
      "itemId": "317761281",
      "modelo": "GDT550PYRFS",
      "nombre": "24 in. Built-In Tall Tub Top Control Stainless Steel Dishwasher",
      "precioAnterior": "749.00",
      "precioActual": "449.00",
      "url": "https://www.homedepot.com/p/GE-24-in-Built-In-Tall-Tub/317761281"
    }
  ]
}
```

| Campo | Tipo | Obligatorio | Regla |
|---|---|---|---|
| `schema` | texto | Sí | Exactamente `oip-descubrimiento/1` |
| `fuente` | texto | Sí | `navegador` o `api` |
| `comercio` | texto | Sí | Clave del comercio en `descubrimiento.toml` (hoy `homedepot`) o de `descubrimiento-<comercio>.toml` (hoy `target`, DEC-379; `bestbuy`, DEC-380; y `walmart`, DEC-393). Con `fuente: "api"` (T81), un comercio de `[serpapi.comercios]` de `parametros.toml` |
| `pagina.categoria` | texto | Sí | Clave de una categoría de `descubrimiento.toml`; con `fuente: "api"`, la `category` de OIP |
| `pagina.url` | texto | Sí | La URL que la página local dio para esta corrida, **idéntica** (con `Nao` si aplica). `https` y un dominio del comercio |
| `pagina.nao` | entero ≥ 0 | Sí | El desplazamiento que dio la página local (0 si la categoría no tiene paginado) |
| `pagina.tienda` | texto | Sí | La tienda que mostraba la página o, si no nombraba ninguna, la que mostró otra página de la misma corrida (la fuente no cambia de tienda, salvo las tareas de Target, Best Buy y Walmart, que ponen la acordada una vez por corrida; si ninguna la mostró, la página es `OMITIDA`). Debe ser la de `descubrimiento.toml` (Otay Mesa = `1034`; en Target, Chula Vista Broadway = `203`; en Best Buy, Chula Vista = `188`; en Walmart, cuyas listas son de envío, `2150`, y vale si la página mostraba el código postal 91911); si es otra, `estado` = `ALTO` con `motivo` = `TIENDA_DISTINTA` |
| `pagina.vistoEn` | fecha y hora ISO 8601 **con desfase** | Sí | Cuándo se leyó la página. Si va más de 5 minutos adelante del reloj de la PC, el Worker manda al Core la hora en que recibió el documento (el Core rechaza más de 10 minutos en el futuro) |
| `pagina.estado` | texto | Sí | `OK` (con productos), `VACIA` (la página abrió sin productos: fin de la lista), `ALTO` (bloqueo o algo raro; ver §3) u `OMITIDA` (la página abrió bien pero sus tarjetas no se pudieron leer con certeza: se salta en esta hora, sin `ALTO`, sin avanzar `nao` y sin ir al Core) |
| `pagina.motivo` | texto o `null` | Con `ALTO` y `OMITIDA` | Con `ALTO`, uno de §3; con `OMITIDA`, `LECTURA_DUDOSA`. `null` con `OK` y `VACIA` |
| `productos` | lista | Sí | 1 a 48 con `OK`; vacía con `VACIA`, `ALTO` y `OMITIDA` |
| `productos[].itemId` | texto | Sí | Home Depot: 9 dígitos (`^[0-9]{9}$`), el ID del enlace `/p/.../<id>`. Los demás (T81): de 5 a 15 dígitos (TCIN de Target, ID de Walmart, SKU de Best Buy). Sin repetir dentro del documento |
| `productos[].modelo` | texto o `null` | No | El "Model #" tal como aparece |
| `productos[].nombre` | texto | Sí | 1 a 300 caracteres, sin saltos de línea |
| `productos[].precioAnterior` | texto decimal o `null` | No | Precio tachado, sin `$` ni comas, con 2 decimales como máximo (`"749.00"`); `null` si no hay |
| `productos[].precioActual` | texto decimal | Sí | Mayor que 0, 2 decimales como máximo. Si la tarjeta dice "From" o "precio desde", o su precio solo se ve en el carrito ("See Low Price in Cart"), el producto **no se manda**. Con precio por pie cuadrado y por caja (pisos), va el **precio por caja**, y `precioAnterior` en la misma unidad (o `null`); solo con precio por pie cuadrado, no se manda |
| `productos[].url` | texto | Sí | `https`, dominio del comercio y termina en `/<itemId>` (en Target, `/A-<itemId>`; puede llevar parámetros, se ignoran) |
| `productos[].patrocinado` | booleano | No | `true` si la tarjeta es patrocinada o de un carrusel patrocinado: el Worker la rechaza (`PATROCINADO`). Si falta, `false`. No pasa al Core |

Reglas comunes:

- **Montos como texto decimal**, nunca número (`"449.00"`, no `449.0`). Enteros sin `.0` (DEC-248).
- **Campos de más → rechazo** del documento completo (`CAMPO_NO_PERMITIDO`). Así un cambio de fuente no mete datos que nadie revisó.
- **Sin datos personales**, cookies, HTML ni capturas de pantalla. Solo lo de la tabla.
- Los productos patrocinados no se mandan (y si llegan con `patrocinado: true`, se rechazan).
- **Contra precios mezclados entre tarjetas** (2026-12-18), el Worker rechaza un producto: sin `precioActual` (`SIN_PRECIO`); con `precioAnterior` igual o menor que `precioActual` (`PRECIO_ANTERIOR_NO_MAYOR`); y con un `itemId` que aparece más de una vez entre las tarjetas no patrocinadas, **en todas sus copias** (`ITEM_ID_REPETIDO`), porque no se sabe cuál trae su precio.
- La página local acepta las filas de la corrida **en cualquier orden**: cualquier URL de la lista de esta hora vale.
- La URL canónica de un producto de Home Depot es `https://www.homedepot.com/p/<itemId>` (DEC-355; cierra DEC-256 punto 3 para Home Depot). La arma el Worker, no la fuente. Las otras (T81): Target `https://www.target.com/p/-/A-<itemId>`, Walmart `https://www.walmart.com/ip/<itemId>`, y Best Buy el enlace que da la API, sin parámetros.

## 2. Página local del Worker

Servida por `oip-worker descubrimiento servir` (CTR-28), **solo en `127.0.0.1`** (puerto en `worker.toml`, inicial `8491`; si está ocupado, no arranca y lo dice). Nunca en `0.0.0.0`.

| Ruta | Qué hace |
|---|---|
| `GET /descubrimiento` | HTML con: si el descubrimiento está **activo**, la hora local, el horario, la pausa entre páginas y la **lista de la corrida**: una fila por página que toca ahora, con la categoría y la **URL exacta** que hay que abrir (ya con `Nao`). Si no toca nada (fuera de horario, apagado, detenido por un `ALTO`, topes cumplidos), lo dice en una línea y la lista va vacía. Trae un formulario con un cuadro de texto para pegar el JSON y un botón **Enviar** |
| `GET /descubrimiento/corrida.json` | Lo mismo que la lista, en JSON: `{"activo": true, "motivo": null, "pausaSegundos": 30, "paginas": [{"categoria": "...", "url": "...", "nao": 0}]}` |
| `POST /descubrimiento/pagina` | Recibe **un** documento de §1 (del formulario o como `application/json`). Responde `200 {"aceptados": N, "rechazados": [{"itemId": "...", "motivo": "..."}], "siguiente": "<url o null>"}` o `422 {"error": "<código>", "campo": "<ruta>"}` si el documento entero no vale |
| `/descubrimiento/<comercio>`, `/descubrimiento/<comercio>/corrida.json` y `/descubrimiento/<comercio>/pagina` | Las tres rutas anteriores para cada comercio que tiene su `descubrimiento-<comercio>.toml` (hoy `/descubrimiento/target`, DEC-379; `/descubrimiento/bestbuy`, DEC-380; y `/descubrimiento/walmart`, DEC-393). Sin ese archivo, `404`. Cada una solo acepta documentos de su comercio |
| `GET /horario` y `GET /consultas` | `302` al tablero, Configuración › Tu PC (`http://127.0.0.1:8480/configuracion/pc`), donde se cambian desde DEC-378. Ya no aceptan `POST` |

Seguridad de la página:

- Solo acepta `Host: 127.0.0.1:<puerto>` (contra *DNS rebinding*) y, en el `POST`, `Origin` igual a la propia página o ausente con el token del formulario.
- Un token por arranque, incrustado en el formulario, que el `POST` debe traer (contra que otra página abierta en el navegador mande datos).
- Tope de cuerpo: 256 KiB.
- No muestra ni guarda secretos (ni el token de `oip-ingesta` ni la llave de SerpApi).

Antes de aceptar, el Worker **verifica su identidad** (fase y equipo autorizados, A6 b). Si no coincide, no acepta nada (`422 IDENTIDAD`) y manda el latido con la identidad real.

## 3. Ritmo, estado y `ALTO` (los aplica el Worker)

El Worker, no la fuente, lleva el estado: `nao` por categoría (no se reinicia cada día; al llegar al final vuelve a 0), páginas de hoy por categoría y en total, y si el descubrimiento está detenido. La fuente solo abre lo que la página le dice y entrega lo que vio.

- Solo da URLs dentro del **horario** y si `activo = true`.
- Por corrida, a lo más `paginas_por_categoria` de cada categoría activa y `max_paginas_corrida` en total; por día, `max_paginas_dia` por categoría (0 = sin tope) y `max_paginas_dia_total`, que **debe ser menor** que el tope diario de la fase 1 (300; si no, el archivo no carga).
- Solo da URLs que **robots.txt** permite al agente `*` (el Worker lee robots.txt del comercio una vez al día con `consulta/robots.py`; sin copia de los últimos 7 días, no da URLs).
- Un documento para una URL que la página **no dio** en esta corrida, o fuera de horario, se rechaza entero (`FUERA_DE_CORRIDA`) y no avanza el estado.
- Después de la última página que abre el comercio (`nao_max`: 720 en Home Depot, 1176 en Target, 72 en Best Buy, la última que permite su robots.txt; 560 en Walmart, la última que se vio) → `nao` = 0 y la categoría sigue desde el principio.
- `VACIA` → `nao` = 0 y la categoría queda terminada por hoy.
- `OMITIDA` → la página deja la lista en esta hora y las demás de su categoría siguen. Cuenta en `paginas_por_categoria`, `max_paginas_corrida` y `max_paginas_dia_total` (se abrió), pero **no** en `max_paginas_dia` (no se leyó). No avanza `nao`: vuelve en la siguiente corrida, salvo que en la misma hora se lea bien una página posterior de la categoría; entonces la categoría sigue adelante y la omitida vuelve en la siguiente vuelta.
- **`ALTO`** con `motivo` en `CAPTCHA`, `ACCESO_NEGADO`, `PAGINA_EN_BLANCO`, `ERROR_DE_PAGINA`, `TIENDA_DISTINTA` u `OTRO`: el Worker **detiene todo el descubrimiento** de ese comercio (no solo la categoría) hasta que Jesús corra `oip-worker descubrimiento reanudar --por <nombre>` (con `--comercio target`, `--comercio bestbuy` o `--comercio walmart` para los otros); los demás comercios siguen; lo entrega al Core para la bitácora y el aviso 🛑. La fuente `navegador` manda como `OMITIDA` la primera página de una corrida con el error genérico del comercio ("Oops!! Something went wrong") y como `ALTO` con `ERROR_DE_PAGINA` la segunda.

## 4. `descubrimiento.toml`

En la carpeta de configuración del Worker (`~/.oip-worker/descubrimiento.toml`), fuera del repo; el repo trae `descubrimiento.example.toml`. Lo edita Jesús (el horario, desde el tablero: el Worker escribe `hora_inicio` y `hora_fin`, DEC-378); el Worker lo relee en cada `GET` y, si no valida, no da URLs y muestra el error.

```toml
version = "2026-12-17.1"
activo = true
zona = "America/Tijuana"
hora_inicio = 9                 # primera hora en que corre
hora_fin = 21                   # última hora en que corre
paginas_por_categoria = 1
pausa_segundos = 30             # mínimo 10 (RN-010 §4.1)
max_paginas_corrida = 20
max_paginas_dia_total = 130     # < 300 (tope diario de la fase 1)

[tienda]
codigo = "1034"
nombre = "Otay Mesa"
codigo_postal = "92154"

[[categoria]]
clave = "tool-deals"
nombre = "Tool Deals"
url = "https://www.homedepot.com/b/Tool-Savings/N-5yc1vZ1z1zuqf"
activa = true
paginado = true                 # false en Daily Deals y Pro Special Buy: solo la primera página
max_paginas_dia = 0             # 0 = sin tope
categoria_oip = "tools"         # category de OIP (PAR-04) o "" si no tiene: se guarda pero no se evalúa
```

**Días (DEC-392).** Una categoría puede llevar `dias`, una lista con uno o más de `lunes`, `martes`, `miercoles`, `jueves`, `viernes`, `sabado` y `domingo`: solo sale en la lista esos días, con la fecha de `zona`. Sin `dias`, sale todos los días. Hoy la usa el folleto semanal de Target (`weekly-ad`, los domingos). No cambia el documento de §1.

Las 10 categorías iniciales son las del borrador v5 del prompt (fuera del repo, `informes/parte-a/prompt-claude-in-chrome-descubrimiento.md`). Solo `tools` y `home_lighting` tienen `category` de OIP hoy; las demás quedan con `categoria_oip = ""` (registro §10).

**Otro comercio (DEC-379).** Cada comercio más tiene su archivo `descubrimiento-<comercio>.toml` junto al principal, con el mismo formato y dos diferencias: lleva `comercio = "<clave>"` y **no** lleva `hora_inicio` ni `hora_fin` (usa los de `descubrimiento.toml`). Sus topes, su `ALTO`, su tienda y su robots.txt son propios. El repo trae `descubrimiento-target.example.toml`, `descubrimiento-bestbuy.example.toml` y `descubrimiento-walmart.example.toml`. Cada uno lo lee una tarea de Chrome aparte, a otro minuto de la hora. El avance por página (`nao_paso`, `nao_max`) está en `parametros.toml`. `nao` cuenta siempre los artículos ya pasados; con `parametro_pagina` (Best Buy: `cp`; Walmart: `page`), la URL lleva el número de página, `nao / nao_paso + 1`, en lugar de `Nao`.

## 5. Del Worker al Core

El Worker guarda cada documento aceptado en la bandeja de salida (DEC-175) y lo entrega a `oip-ingesta` con `POST /v1/descubrimientos` (CTR-24), con la URL canónica de cada producto y la `categoria_oip`. El Core lo guarda en el catálogo de descubiertos, aplica el filtro previo (A7) y decide qué productos pasan a seguimiento (`TRACK` con SerpApi). Ver CTR-24 y `design.md` §13.

**Con `fuente: "api"` (T81):** el documento lo arma el Worker al resolver un `DISCOVER` por SerpApi; no pasa por la página local (§2 a §4). `pagina.url` es la búsqueda equivalente en el comercio, solo para identificarla, y `nao` = (página - 1) × 24. Nunca es `ALTO`: una falla de la API va en el resultado del trabajo. Deja fuera lo de vendedores externos, lo que no es nuevo y lo patrocinado, salvo que conste que lo vende el propio comercio.

## 6. Versiones

`oip-descubrimiento/1` es la primera. Un cambio que agregue un campo es `/2`; el Worker acepta la versión vigente y la anterior (N-1, ADR-027).
