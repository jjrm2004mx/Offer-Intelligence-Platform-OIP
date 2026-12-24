# Mapa de pantallas de la UI de OIP (borrador)

**Qué es:** el borrador de las pantallas de la primera interfaz propia de OIP, para la sesión de
diseño del **7 de diciembre de 2026**. Solo lectura y solo con datos que el motor **ya guarda**.
No es un REQ ni una spec. El proceso formal (REQ, inspección, OpenSpec) está congelado para
los incrementos: lo que se decida entra como una nota de alcance con pruebas en
`docs/incrementos/`, como el Inc. 1 (issue #71).
**Estado:** BORRADOR · 2026-12-01 · issue #71. Queda como el razonamiento de qué dato lleva cada
pantalla y de dónde sale; las de hoy están en la tabla que sigue.
**Fuentes leídas:** `src/oip/catalogos.py` (códigos), `src/oip/persistencia/tablas.py` y
`migrations/versions/0001` a `0005` (tablas; `head` = `0005_tab12_por_observacion`),
`demo/sql/reporting.sql` (vistas y etiquetas de la demo del Inc. 1, en el PR #72), las RN-001 a
RN-018, la [guía de estilo](guia-de-estilo.md) (DEC-184 a DEC-190) y la arquitectura §9.2 y §12.

Documentos hermanos: [htmx-vs-react.md](htmx-vs-react.md),
[api-de-lectura.md](api-de-lectura.md) y [preguntas-para-jesus.md](preguntas-para-jesus.md).

---

## Las pantallas de hoy (2026-12-23, DEC-360 y DEC-361)

Donde este documento difiera, mandan la [guía de estilo](guia-de-estilo.md) v1.5 (menú, componentes,
teléfono) y el `design.md` del cambio `req-2026-0001-c-tablero` (§17).

| Menú | Pantalla | Ruta | Pregunta que responde |
|---|---|---|---|
| — | **Inicio** | `/` | ¿Qué hay hoy, cuánto dejaría y qué me toca? |
| | **Comercios en pausa** (sin menú: se llega desde Inicio, Configuración › Comercios y el aviso 🛑) | `/pausas` | ¿Por qué no se consulta un comercio y qué pasa si lo reanudo? |
| Decidir | **Oportunidades** y su **Detalle** | `/oportunidades`, `/evaluaciones/{id}` | ¿Qué conviene comprar, qué no y por qué? |
| | **Artículos** y su ficha | `/articulos`, `/articulos/{id}` | ¿Cómo se ha movido el precio de este artículo en cada comercio? |
| | **Viajes** | `/viajes` | ¿A qué tienda conviene ir y cuánto deja el viaje? |
| | **Tiendas** | `/tiendas` | ¿Qué tan confiable es lo que dice cada tienda? |
| Buscar | **Descubiertos** | `/descubiertos` | ¿Qué descuentos encontró la búsqueda y cuáles faltan por evaluar? |
| | **Solicitudes**, su detalle y **Nueva búsqueda** | `/solicitudes`, `/solicitudes/{id}`, `/solicitudes/nueva` | ¿Qué le puedo ofrecer a cada cliente? ¿Qué me pidió y dónde se va a buscar? |
| Controlar | **Compras** (compras y ventas) | `/compras`, `/compras/nueva`, `/compras/{id}` | ¿Cuánto gané de verdad y se cumplió lo que calculó OIP? |
| | **Revisión manual** | `/revision-manual` | ¿Qué falta para decidir y qué hago yo? |
| | **Cargas** y su detalle | `/cargas`, `/cargas/{id}` | ¿Entraron los datos? ¿Qué se rechazó y por qué? |
| | **Configuración** y su historial | `/configuracion`, `/configuracion/{seccion}`, `/configuracion/historial` | ¿Con qué valores decide el sistema y qué pasa si los cambio? |

---

## 0. Qué hace la persona en la UI

| Verbo | Pantalla | Pregunta que responde |
|---|---|---|
| **Descubrir** | [Oportunidades](#2-oportunidades-descubrir) | ¿Qué conviene comprar hoy, dónde y para venderlo por qué canal? |
| **Analizar** | [Detalle "cómo se evaluó"](#3-detalle-cómo-se-evaluó-analizar) | ¿Por qué el sistema dijo eso? ¿Con qué datos y con qué números? |
| **Monitorear** | [Artículos](#4-artículos-monitorear) | ¿Cómo se han movido el precio y la disponibilidad de este artículo en cada comercio? |
| Atender | [Revisión manual](#5-revisión-manual-atender) | ¿Qué le faltó al sistema para decidir y qué me toca revisar? |
| Vigilar la operación | [Cargas y rechazos](#6-cargas-y-rechazos-vigilar-la-operación) | ¿Entraron los datos? ¿Qué se rechazó y por qué? |

**Fuera del MVP:** el seguimiento (vista, descartada, notas; comprada y vendida ya se registran en
**Compras**, DEC-370), las capturas
desde la UI (salvo los precios de **Venta local** de un artículo, DEC-374), re-consultar una tienda, los avisos de Telegram y los viajes (RN-008). Ninguna
pantalla escribe en la base.

## 1. Reglas comunes

1. **La UI no decide ni calcula reglas de negocio.** Muestra lo que el motor guardó en cada
   evaluación (TAB-10 `evaluation` y TAB-11 `evaluation_channel`). No recalcula medianas,
   descuentos, márgenes ni niveles. Si un dato no está guardado, se ve `—` y queda anotado en
   la [§7](#7-datos-que-faltan).
2. **Cifras** (guía §11; DEC-060, DEC-207, DEC-222): USD con `$`, comas y 2 decimales;
   porcentajes con 1 decimal. Los montos llegan del motor ya redondeados y los porcentajes sin
   redondear: la UI solo da formato. Nunca `float`.
3. **Dos ejes a la vez, sin mezclarse** (DEC-131, DEC-186): el **nivel de reventa** (RN-009)
   como insignia monocroma y la **calidad del precio** (RN-012) como insignia de color.
4. **Códigos en la base, etiquetas en pantalla** (DEC-199): la base guarda `COMPRAR_YA`,
   `MERCADO YA BARATO` o `homedepot`; la UI muestra "Comprar ya", "Mercado ya barato" o
   "Home Depot", desde un solo archivo de textos (guía §11). Las etiquetas de
   `demo/sql/reporting.sql` son el punto de partida.
5. **El estado nunca solo con color** (E-3) y **`—` para la ausencia** de un dato, nunca `0`.
6. **Hora de Tijuana**, con antigüedad relativa ("hace 3 h") y la hora exacta en `title`.
7. **Sin datos personales** (R-20, DEC-150): clientes solo por alias y, de un particular, solo
   la publicación. Un renglón rechazado no guarda su contenido (DEC-181, DEC-250): la UI no
   puede mostrarlo, y está bien.
8. **Nada consulta comercios** (DEC-041, DEC-122, DEC-194; RN-010): la UI solo lee la base de
   OIP. "Ver en el comercio" es un enlace que abre la persona en su navegador, como en los avisos
   (guía §10.2), con `rel="noopener noreferrer"` para no mandarle al comercio la dirección de
   OIP. Con datos sintéticos el enlace se muestra sin activar.
9. **Barra de aviso** (guía §6) fija cuando la base es de muestra (`oip_demo`) o en
   `modo_red: desarrollo`.
10. **A un instante.** Las lecturas del repositorio ya aceptan un `instante` (CMP-20): por
    omisión es "ahora", pero cualquier pantalla puede verse como estaba en una fecha. Lo
    "vigente" se calcula a ese instante: una reevaluación posterior no lo cambia.

### Lo que el REQ pide al tablero

El REQ-2026-0001 v2.9 (§3.3 punto 5, escenario C12) pide un tablero que hoy es Metabase
(DEC-024). La postura de Jesús es que la UI propia lo reemplace y que Metabase quede como puente
hasta la UI v1 (borrador DEC-299, decisión 4 de [preguntas-para-jesus.md](preguntas-para-jesus.md)).
La UI debe cubrir esto:

| Lo que pide el REQ | Pantalla | ¿El motor ya da el dato? |
|---|---|---|
| Evaluaciones con filtros por resultado, nivel, canal, comercio, calidad del precio, motivo y fechas | Oportunidades (vigentes e historial) | Sí |
| Dentro de cada nivel, orden por rendimiento mensual | Oportunidades | Sí |
| Los dos canales con sus números | Detalle (y columnas opcionales en la lista) | Sí |
| Cola de revisión manual, con su nivel calculado | Revisión manual | Sí, con la evaluación vigente de §7 punto 1 |
| Solo referencia | Oportunidades, pestaña "No convienen" (DEC-360) | Sí, con la evaluación vigente de §7 punto 1 |
| "Ya no recomendado" | Oportunidades, bloque | Sí |
| Oportunidades **en espera** (el viaje no paga, C3) | Oportunidades, bloque | No: el viaje es de la parte C |
| **"Ya no disponible"** | Oportunidades, bloque | No: pasa a la pista de datos (scraper) y no bloquea la UI (§7 punto 11) |
| "Aviso no entregado" (C11) | Oportunidades, marca | No: los avisos son de la parte C |
| Exportación a CSV con los mismos filtros | Toda lista | Sí (la da la API de lectura) |

### Navegación

```
+------------------------------------------------------------------------------------+
| OIP    Oportunidades   Artículos   Revisión manual (2)   Cargas          [Tema]   |
+------------------------------------------------------------------------------------+
| i  DATOS DE MUESTRA: base oip_demo. No son ofertas reales.                         |  <- barra de aviso
+------------------------------------------------------------------------------------+
```

El detalle "cómo se evaluó" no está en el menú: se abre desde cualquier lista. En el teléfono,
el menú se vuelve un botón y cada tabla, tarjetas (guía §8).

---

## 2. Oportunidades (descubrir)

**Para qué sirve.** Ver de un vistazo lo que hoy conviene comprar para revender, con lo que más
rinde arriba. Es la pantalla de inicio.

**Qué ve la persona.**

- Arriba, el **embudo** de lo cargado hasta ahora: registros cargados → renglones rechazados →
  ofertas evaluadas → oportunidades abiertas (como `reporting.embudo`) y la hora del último
  dato.
- Una **tabla densa** (guía §6) con una fila por **oportunidad abierta**: la evaluación vigente
  de cada publicación cuando su resultado es "Oportunidad" (`open_opportunity`, TAB-12).
- El **nivel** es el del aviso: el más alto entre los canales con nivel, aunque se elija vender
  por el otro canal (S-33, DEC-219). Si no coinciden, la fila lo dice ("nivel en Venta local").
- Un bloque **"Ya no recomendadas"**: reevaluaciones que perdieron su nivel con aviso. Salen en
  el tablero y en el resumen, sin aviso inmediato (REQ §3.2.5, DEC-204).
- Las de **"Solo referencia"**: ofertas con descuento real de 20 % a menos de 25 %, que según
  RN-003 solo se ven en el tablero (necesita un dato que falta, §7 punto 1). Tuvieron su pestaña;
  desde DEC-360 van en "No convienen", con las descartadas y las que no llegan a ningún nivel.
- Cuando existan sus datos: los bloques **"En espera"** (el viaje no alcanza el mínimo de su
  zona, C3; parte C) y **"Ya no disponible"** (pista de datos), y la marca **"aviso no
  entregado"** (C11; parte C).
- Un cambio de vista: **Vigentes** (por omisión: la evaluación vigente de cada publicación) o
  **Historial** (todas las evaluaciones en un rango de fechas), como pide el REQ §3.3 punto 5.
- Sin oportunidades: el estado vacío "Sin oportunidades hoy", dicho con calma (guía §6).

**Filtros y orden.**

- Chips (guía §5): resultado (por omisión "Oportunidad"), nivel, canal elegido, comercio,
  categoría, calidad del precio, confianza y motivo; en Historial, además, las fechas.
- Orden por omisión: **nivel y, dentro de cada nivel, rendimiento mensual de mayor a menor**
  (RN-009 §4.3 con RN-005). Otros: ganancia total, margen ajustado %, descuento real y lo más
  reciente.
- Los filtros y el orden viajan en la dirección de la página: un enlace guardado o compartido
  abre la misma vista, y el CSV sale con esos mismos filtros.

**Campos del motor.** En "Vigentes" con resultado "Oportunidad", las filas son las oportunidades
abiertas: la vista `open_opportunity` (TAB-12) para "ahora" y, a otro instante, la consulta
temporal de `oportunidades_abiertas(instante)` del repositorio (misma forma que `evaluation`).
En "Historial", salen de `evaluation` con los filtros; con otro resultado, de la evaluación
vigente que falta (§7 punto 1).

| En pantalla | Tabla y columna | Nota |
|---|---|---|
| Producto | `price_observation.title` de la oferta (`evaluation.offer_observation_id`) | `product` no tiene nombre (§7 punto 4) |
| Comercio · sucursal | `listing.retailer_code` · `listing.store_code` | La sucursal es un código, sin nombre ni zona (§7 punto 3) |
| Precio de compra | `price_observation.price` | |
| Precio "antes" | `price_observation.was_price` | Solo informa: el descuento anunciado solo descubre (RN-003) |
| Descuento real | `evaluation.real_discount` | |
| Canal elegido | `evaluation.chosen_channel` | RN-018 |
| Precio de venta | `evaluation_channel.sale_price` del canal elegido | En Amazon sin oferta hoy es una mediana (4 decimales): se muestra con 2 |
| Margen neto | `evaluation_channel.net_margin`, `net_margin_pct` | |
| Margen ajustado | `evaluation_channel.adjusted_margin`, `adjusted_margin_pct` | RN-005 |
| Unidades sugeridas | `evaluation_channel.units` | |
| Ganancia total | `evaluation_channel.total_profit` | La que decide el canal (RN-018) |
| Rendimiento mensual | `evaluation_channel.monthly_yield_pct` | Ordena dentro del nivel |
| Nivel | `evaluation.alert_level` y `alert_channel` | Insignia monocroma (guía §7.1) |
| Calidad del precio | `evaluation.price_quality` | Insignia de color (guía §7.2) |
| Confianza | `evaluation.confidence` | Solo tienda física y algunos estados en línea (RN-007, DEC-268) |
| Hace cuánto | `price_observation.observed_at` de la oferta; `evaluation.evaluated_at` | El dato, no la evaluación, es lo que envejece |
| Marcas | `evaluation.marks` y `evaluation_channel.marks` | Hasta 2 insignias y "+N" |
| Ya no recomendada | `evaluation.no_longer_recommended`, `previous_evaluation_id` | |
| Categoría (filtro) | `product.category` | |
| Embudo | `load_run.loaded`, `load_run.rejected`, `evaluation` (sin rechazos ni reevaluaciones), `open_opportunity` | Igual que `reporting.embudo` |

**Acciones.** Abrir el detalle (toda la fila), abrir el artículo, "Ver en el comercio"
(`listing.canonical_url`), copiar el enlace de la vista y **exportar a CSV** con los mismos
filtros (REQ §3.3 punto 5, C12).

**Boceto (escritorio).** Las cifras son las de la demo sintética del Inc. 1; `…` = dato que la
demo no publica.

```
OPORTUNIDADES                                     Último dato: 30 nov 2026, 09:00 (hace 2 h)
Cargados 21 > Rechazados 4 > Evaluadas 6 > Abiertas 2

(Vigentes) Historial    Pestañas: [Oportunidades] [Solo referencia]               [Exportar CSV]
[Resultado v] [Nivel v] [Canal v] [Comercio v] [Categoría v] [Calidad v] [Confianza v] [Motivo v]
                                                                    Orden: Nivel > Rinde v

PRODUCTO                     COMERCIO·SUC.  PRECIO  DESC.REAL  CANAL     MARGEN AJ.  RINDE/MES  U.  NIVEL              CALIDAD  CONF.  HACE
Sierra circular 7-1/4 (demo) Home Depot·…   $22.00    81.5 %   Amazon      $52.27        …       3  [Comprar ya]       […]      …      2 h
Perfume EDP 100 ml (demo)    Target·…       $25.00    72.8 %   V. local       …          …       2  [Muy recomendable] […]      …      2 h

YA NO RECOMENDADAS (últimas 24 h)                                           ninguna
```

**Boceto (teléfono, una tarjeta por fila).**

```
+-----------------------------------+
| Sierra circular 7-1/4 (demo)      |
| [Comprar ya]  [calidad]           |
| Margen aj. $52.27 . Rinde …/mes   |
| Home Depot . conf. … . hace 2 h   |
| [ Ver cómo se evaluó ]            |
+-----------------------------------+
```

**Datos que faltan:** nombre, zona y distancia de la sucursal; nombre del artículo; la
evaluación vigente para "Solo referencia"; "en espera" y el estado de los avisos (parte C) y
"ya no disponible" (pista de datos). Ver §7.

---

## 3. Detalle "cómo se evaluó" (analizar)

**Para qué sirve.** Que Jesús pueda confiar en la decisión o detectar un error: el veredicto, los
motivos, las referencias de precio, los números de cada canal y los datos que usó el motor,
**como estaban en ese momento**.

**Qué ve la persona, de arriba abajo.**

1. **Encabezado:** producto, comercio y sucursal, precio de compra y hace cuánto; resultado con
   su nivel o su motivo principal; calidad del precio; confianza; canal elegido, solo con
   `NIVEL_ASIGNADO` o `SIN_NIVEL` (una descartada, de solo referencia o en revisión manual no
   muestra canal elegido, DEC-306); "Ver en el comercio".
2. **En una frase** (como el "Por qué" de `reporting.oportunidades`): "Precio habitual $119.00
   y hoy $22.00: 81.5 % abajo de verdad. En Amazon a $119.00 ganas $52.27 por unidad".
   Se arma con cifras guardadas; no calcula nada. La ganancia es el margen ajustado, la misma cifra
   que "Ganas por unidad" (DEC-360).
3. **Motivos y marcas:** el motivo principal, todos los motivos en el orden de precedencia
   (REQ §3.2.3) con el resultado al que llevan, y las marcas, que solo informan.
4. **Eje 1, el precio:** precio de oferta; precio "antes" y descuento anunciado (solo descubren,
   RN-003); precio habitual con su fuente y, si hay liquidación, su episodio con el valor
   congelado; descuento real; precio de mercado hoy; MSRP (solo se muestra, DEC-218); mínimo de
   60 días en Amazon; precio de venta en Amazon; valor de referencia de usados; calidad del
   precio (RN-012).
5. **Eje 2, los canales lado a lado** (RN-018 pide mostrar los dos): estado (disponible,
   cerrado con sus causas o por revisar con sus causas), precio de venta, costo de venta, margen
   neto, devoluciones, castigo por baja, margen ajustado, unidades, días para recuperar,
   rendimiento mensual, nivel calculado y nivel, ganancia total y marcas. El elegido, si lo
   hay (DEC-306), va marcado y la regla se dice en palabras: "gana la mayor ganancia total; si
   difieren menos de 10 %, el de mayor rendimiento" (el porcentaje sale de la configuración de
   esa evaluación). Si el nivel del aviso viene del otro canal (S-33), se muestran por separado
   el canal con mejor ganancia total y el canal con mejor nivel, como pide el REQ para los
   avisos (§3.3 punto 4).
6. **Desglose del margen** (componente "Desglose de cifras", guía §6): precio de venta − costo de
   venta − costo de compra = margen neto; − devoluciones − castigo = margen ajustado. Hoy solo se
   guardan los totales; la propuesta es recalcular los componentes al leer (§7 punto 2,
   decisión 3 de las preguntas).
7. **Datos usados:** las observaciones usadas con su fecha (`observations_used`) y, de cada una,
   precio, tienda, vendedor y disponibilidad; las fichas de Amazon (ranking, vendedores nuevos,
   botón de compra); comparables, estimados, MSRP y demanda local; la versión de la
   configuración (versión, huella y fecha) y la versión de cada RN.
8. **Historia:** la evaluación anterior, las referencias que cambiaron y si quedó "ya no
   recomendada", con enlace a cada versión.
9. **Reproducible:** "esta evaluación se repite igual con su entrada y su configuración" (RNF-3),
   con la acción "Descargar entrada (JSON)".

Un **rechazo de validación** (`RECHAZADA_VALIDACION`) solo muestra su motivo, la carga y el
renglón: no guarda nada del renglón (DEC-250).

**Campos del motor.**

| Bloque | Tabla y columna |
|---|---|
| Veredicto | `evaluation.result`, `main_reason`, `reasons`, `rejection_reason`, `alert_level`, `alert_channel`, `chosen_channel` (nulo fuera de `NIVEL_ASIGNADO` y `SIN_NIVEL`, DEC-306; una fila guardada antes de T31 se lee igual, nula), `evaluated_at` |
| Marcas | `evaluation.marks`, `evaluation_channel.marks` |
| Eje 1 | `evaluation.advertised_discount`, `real_discount`, `price_quality`, `identification`, `confidence`, `purchase_cost`; `evaluation.references` (`precio_habitual`, `fuente_precio_habitual`, `episodio.inicio`, `episodio.valor_congelado`, `precio_mercado_hoy`, `msrp`, `minimo_60_dias_amazon`, `precio_venta_amazon`, `valor_referencia_usados`) |
| Oferta | `price_observation` de `offer_observation_id`: `title`, `price`, `was_price`, `seller`, `condition`, `purchase_mode`, `is_clearance`, `shipping_to_me`, `observed_at`; `listing.retailer_code`, `store_code`, `canonical_url` |
| Eje 2 | `evaluation_channel`: `state`, `closed_causes`, `review_causes`, `sale_price`, `selling_cost`, `net_margin`, `net_margin_pct`, `returns_cost`, `drop_penalty`, `adjusted_margin`, `adjusted_margin_pct`, `units`, `days_to_recover`, `monthly_yield_pct`, `calculated_level`, `level`, `total_profit` |
| Datos usados | `evaluation.observations_used` (`id`, `fecha`); `evaluation.input_snapshot` (`oferta`, `historial`, `fichas_amazon`, `comparables`, `estimados`, `msrp`, `demanda_local`, `configuracion`); `config_version.version`, `sha256`, `loaded_at`; `evaluation.rn_versions` |
| Historia | `evaluation.previous_evaluation_id`, `changed_references`, `no_longer_recommended`, `load_run_id` |

**Acciones.** Ver el artículo, la evaluación anterior o la siguiente, la carga de origen;
descargar la entrada; "Ver en el comercio".

**Boceto.**

```
< Oportunidades
SIERRA CIRCULAR 7-1/4 PULG. (DEMO)                    Home Depot . … . $22.00 . hace 2 h
[Comprar ya]  [calidad …]  Confianza …  Canal elegido: Amazon         [Ver en el comercio]

EN UNA FRASE
Precio habitual $119.00 y hoy $22.00: 81.5 % abajo de verdad. En Amazon a $119.00 ganas
$52.27 por unidad.

MOTIVOS Y MARCAS      Ninguno: pasa todas las reglas.   Marcas: …

PRECIO (EJE 1)                            CANALES (EJE 2)        AMAZON *elegido   VENTA LOCAL
Precio de oferta         $22.00           Estado                 Disponible        Cerrado:
Precio "antes"          $129.00                                                    demanda local baja
Descuento anunciado          …            Precio de venta          $119.00             —
Precio habitual         $119.00           Margen neto               $61.44             —
  fuente: historial propio                Margen ajustado       $52.27 (…)             —
Descuento real            81.5 %          Unidades                       3             —
Mercado hoy                  …            Ganancia total               …               —
MSRP (solo informa)          …            Rendimiento mensual          …               —
                                          Nivel                 Comprar ya             —

+ Desglose del margen        + Datos usados (…)        + Historia y versión
```

**Datos que faltan:** el desglose de los costos de compra y de venta (§7 punto 2); cuánto le
faltó a una revisión manual (§7 punto 5).

---

## 4. Artículos (monitorear)

**Para qué sirve.** Seguir un artículo en el tiempo: cómo se han movido su precio y su
disponibilidad en cada comercio y cómo lo ha evaluado el motor. Es la memoria de OIP.

**Qué ve la persona.**

- **Lista de artículos:** nombre (marca y modelo, o el título de la última observación),
  categoría, identificadores, en cuántos comercios se ha visto, el precio más bajo de hoy y en
  qué comercio, la última disponibilidad, la última evaluación (resultado y nivel) y hace cuánto
  se vio.
- **Ficha del artículo:**
  - Identificadores (código de barras, modelo y marca, SKU del comercio, ASIN) e
    identificación confirmada o no (RN-013).
  - **Gráfica de precio por comercio**, con una serie por publicación y, encima, las referencias
    de la última evaluación (precio habitual, mercado hoy, mínimo de 60 días en Amazon) como
    líneas punteadas. No se recalcula ninguna mediana.
  - **Tabla por publicación:** comercio, sucursal, vendedor, condición, último precio, precio
    "antes", liquidación, envío, disponibilidad (estado, cantidad, alcance y si se puede agregar
    al carrito), hace cuánto y enlace.
  - **Disponibilidad en el tiempo:** una franja por publicación con el estado de cada fecha.
  - **Amazon:** botón de compra, ranking, vendedores nuevos, reseñas y comprados el último mes.
  - **Venta local:** comparables (condición, precio pedido, moneda, precio en USD, ciudad, fecha,
    vendido), estimados de Jesús, MSRP capturado y demanda local de la categoría.
  - **Evaluaciones del artículo**, de la más reciente a la más vieja, con resultado, nivel y
    motivo; cada una abre su detalle.

**Filtros y orden.** Lista: búsqueda por marca, modelo o código; categoría; comercio; "con
oportunidad abierta"; "en revisión manual". Orden: lo visto más recientemente, nombre o mejor
descuento real. Ficha: rango de 7, 30, 60 o 90 días y comercio.

**Campos del motor.**

| En pantalla | Tabla y columna |
|---|---|
| Artículo | `product.brand`, `model`, `content`, `category`; `product_identifier.kind`, `value` |
| Publicaciones | `listing.retailer_code`, `store_code`, `canonical_url`, `platform`, `pickup_location`, `first_seen_at` |
| Precio en el tiempo | `price_observation.observed_at`, `price`, `was_price`, `seller`, `condition`, `is_clearance`, `shipping_to_me`, `identification` (hypertable, índice por publicación y fecha) |
| Disponibilidad | `availability_observation.observed_at`, `state`, `quantity`, `scope`, `add_to_cart`, `store_code` |
| Amazon | `amazon_listing_observation.buy_box_price`, `rank_main`, `rank_sub`, `sellers_new`, `reviews`, `bought_last_month` |
| Venta local y MSRP | `local_comparable`, `local_estimate`, `msrp_capture`, `local_demand` (por categoría) |
| Referencias | `evaluation.references` de la evaluación más reciente de cada publicación |
| Evaluaciones | `evaluation` por `product_id` (índice `ix_evaluation_product_id_result`) |

**Acciones.** Abrir una evaluación, "Ver en el comercio", cambiar el rango, filtrar por
comercio.

**Boceto (ficha).**

```
< Artículos
SIERRA CIRCULAR 7-1/4 PULG. (DEMO)              Herramientas . Identificación: …
GTIN …   Modelo y marca …   ASIN …

PRECIO POR COMERCIO (60 días)                  [7] [30] [60] [90]   [Todos los comercios v]
 $229 |                                  o Walmart "antes"
 $129 |  .  .  .  .  .  .  .  .  .  .  . o Home Depot "antes"
 $119 |- - - - - - - - - - - - - - - - - - precio habitual (última evaluación)
 $112 |                                  * Walmart
  $22 |                                  * Home Depot (liquidación)
      +----------------------------------------------- 1 nov .......... 30 nov

PUBLICACIONES       VENDEDOR  CONDICIÓN  PRECIO  ANTES    DISPONIBILIDAD       HACE   EVALUACIÓN
Home Depot · …      comercio  nuevo      $22.00  $129.00  …                    2 h    Comprar ya
Walmart · …         comercio  nuevo     $112.00  $229.00  …                    2 h    Descartada: mercado ya barato
Amazon (ficha)      —         —         $119.00  —        —                    2 h    (referencia)

DISPONIBILIDAD EN EL TIEMPO (ilustrativo)   Home Depot  [####----]   Walmart [########]
```

**Datos que faltan:** la lista de "artículos que sigo" (hoy aparece todo artículo con
observaciones); el nombre del artículo; la serie del precio habitual (solo existe en cada
evaluación, no por día). Ver §7.

---

## 5. Revisión manual (atender)

**Para qué sirve.** La bandeja de lo que el motor no pudo decidir solo. Por regla, la revisión
manual se ve en el tablero, sin aviso y con su nivel calculado (RN-009 §4.1).

**Qué ve la persona.** Una fila por publicación cuya evaluación vigente es "Revisión manual":
producto, comercio, precio, motivo principal y los demás, el **nivel calculado** de cada canal
(lo que podría valer si se resuelve), el estado de cada canal ("por revisar: …"), desde cuándo
está en revisión y **qué lo resolvería**:

| Motivo | Qué significa (resumen de la RN) | Qué lo resolvería, sin la UI |
|---|---|---|
| Sin historial suficiente | No hay suficientes observaciones válidas **del producto** en los últimos 60 días, entre los comercios que sigue OIP, para calcular el precio habitual (RN-002) | Más observaciones del producto (parte A) |
| Sin referencia de usados | Un usado necesita comparables del mismo estado (RN-014) | Poner anuncios locales del mismo estado (DEC-374) |
| Coincidencia no confirmada | Se identificó solo por el nombre (RN-013) | Confirmar el código de barras o el modelo y la marca |
| Vendedor externo | No lo vende el comercio, sino un tercero (DEC-137) | Revisar al vendedor |
| Particular | Compra a una persona: hay que inspeccionarlo (RN-014, RN-015) | Inspección física |
| Riesgo de procedencia | Riesgo marcado por RN-015 | Comprobante de origen |
| Demanda desconocida | No se pudo medir la demanda en Amazon y ningún otro canal tiene nivel (RN-004, RN-009) | Ficha de Amazon con ranking, o demanda local capturada |

**Filtros y orden.** Motivo, comercio, categoría y canal por revisar. Orden por omisión: el
**nivel calculado más alto** primero (lo que más podría valer) y luego lo más viejo.

**Campos del motor.** `evaluation.result = 'REVISION_MANUAL'`, `main_reason`, `reasons`,
`marks`, `evaluated_at`; `evaluation_channel.state`, `review_causes`, `calculated_level`;
`price_observation.title`, `price`; `listing.*`; la cadena `previous_evaluation_id` para "desde
cuándo".

**Acciones (MVP, solo lectura).** Abrir el detalle, abrir el artículo, "Ver en el comercio".
Marcarla como revisada, con nota, es seguimiento: después del MVP.

**Boceto.**

```
REVISIÓN MANUAL (2)                         [Motivo v] [Comercio v] [Categoría v] [Canal por revisar v]

PRODUCTO                      COMERCIO        PRECIO   MOTIVO PRINCIPAL           NIVEL CALCULADO   DESDE   QUÉ LA RESOLVERÍA
Batidora de pedestal (demo)   Walmart · …     $60.00   Sin historial suficiente   …                 2 h     Más observaciones
DemoGame Consola CX           Particular      $150.00  Sin referencia de usados   …                 2 h     3 comparables locales
```

**Datos que faltan:** la evaluación vigente de cada publicación para cualquier resultado (TAB-12
solo trae oportunidades); cuánto le falta ("3 de 5 observaciones"); quién la revisó y qué
decidió (seguimiento). Ver §7.

---

## 6. Cargas y rechazos (vigilar la operación)

**Para qué sirve.** Confirmar que cada archivo entró completo y entender cada renglón rechazado,
sin ver su contenido.

**Qué ve la persona.**

- **Lista de cargas:** archivo, formato, tipo de registro (en CSV), inicio, fin, duración,
  cargados, rechazados, duplicados y versión de la configuración.
- **Detalle de una carga:** los conteos; los rechazos por motivo; la tabla de renglones
  rechazados (renglón, tipo de registro, motivo con su campo y "qué significa", como
  `reporting.rechazos_de_carga`); las evaluaciones que produjo esa carga, con su resultado.

**Filtros y orden.** Fechas, "con rechazos", formato y motivo de rechazo. Orden: lo más
reciente primero; en el detalle, por renglón.

**Campos del motor.** `load_run.file_name`, `file_sha256`, `format`, `record_type`,
`started_at`, `finished_at`, `loaded`, `rejected`, `duplicates`, `rejected_by_reason`,
`config_version_id`; `load_rejection.line_number`, `record_type`, `reason`, `field`;
`evaluation.load_run_id`, `line_number`, `result`; `config_version.version`.

**Acciones.** Abrir las evaluaciones de la carga, filtrar por motivo, copiar el nombre o la
huella del archivo.

**Boceto.**

```
CARGAS                                                        [Fechas v] [Con rechazos] [Formato v]

ARCHIVO                       FORMATO  INICIO              CARGADOS  RECHAZADOS  DUPLICADOS  CONFIG.
inc1-ver-el-motor.jsonl       jsonl    30 nov 2026, 09:00        21           4           0  …

inc1-ver-el-motor.jsonl: 4 rechazos
RENGLÓN  TIPO DE REGISTRO        MOTIVO                                     QUÉ SIGNIFICA
22       Observación de precio   Precio inválido                            El precio es cero, negativo o no es un número
23       Observación de precio   Dominio no autorizado                      El enlace no es de un sitio autorizado para ese comercio
24       Comparable local        Campo obligatorio faltante (exchangeRate)  Falta un dato obligatorio o su valor no es válido
25       (sin tipo reconocible)  Tipo de registro desconocido               El renglón no es de ningún tipo que OIP conozca
```

**Datos que faltan:** las entregas del Worker (parte A) llegan sin carga
(`ingest_receipt.source = 'worker'`): cuando existan, esta pantalla necesitará un origen
"Worker" con sus conteos. Que no se vea el contenido de un rechazo es a propósito.

---

## 7. Datos que faltan

| # | Dato | Pantallas | Hoy | Propuesta | Qué toca |
|---|---|---|---|---|---|
| 1 | **Evaluación vigente por publicación**, con cualquier resultado | Revisión manual, Artículos, "Solo referencia" | `open_opportunity` y `oportunidades_abiertas(instante)` aplican el orden de DEC-291, pero solo devuelven `NIVEL_ASIGNADO` | Llevar la consulta temporal de `oportunidades_abiertas(instante)` a una sola función con el filtro de resultado como opción; una vista nueva solo serviría para "ahora" | Persistencia, no el motor; dentro de la UI v1 |
| 2 | **Desglose de costos**: impuesto, envío y traslado de la compra; comisión y envío de Amazon; traslado de entrega | Detalle | El motor los calcula con funciones públicas de `oip.evaluacion.canales`, pero solo guarda `purchase_cost` y `selling_cost` | Recalcularlo al leer con esas funciones y la entrada guardada, y mostrarlo solo si suma los totales guardados | Solo la capa de lectura; guardarlo (la alternativa) toca motor y migración: **dinero, revisión independiente** |
| 3 | **Nombre, zona y distancia de la sucursal** | Oportunidades, Artículos | Solo `listing.store_code` | Configuración de tiendas con km, tiempo y zona (es de la parte C) | Configuración |
| 4 | **Nombre del artículo** | Todas | `product` no tiene nombre | Marca y modelo; si no hay, el título de la última observación | Solo la UI |
| 5 | **Cuánto le falta a una revisión manual** (p. ej. observaciones o comparables) | Revisión manual, Detalle | No se guarda | Guardarlo en la evaluación, o mostrar los datos crudos y el parámetro sin afirmar el conteo | Motor |
| 6 | **Si ya se avisó** por Telegram | Oportunidades | No existe | Registro de avisos de la parte C | Parte C |
| 7 | **Seguimiento** (vista, comprada, descartada, vendida, notas) | Todas | No existe; los estados son de la parte C (design.md de la parte B). `opportunity_outcome` (TAB-09) guarda solo la compra **y** la venta completas: exige precio y fecha de venta | Después del MVP: el resultado completo sigue en `opportunity_outcome`; "vista", "comprada (sin vender)" y "descartada" son estados nuevos; motivos de catálogo en lugar de notas libres | Después del MVP. **Comprada y vendida: hechas en T85 (DEC-370)** |
| 8 | **Artículos que sigo** | Artículos | No existe; el seguimiento de publicaciones lo planifica la parte A | Lista de seguimiento | Parte A |
| 9 | **Origen "Worker"** en las cargas | Cargas | Aún no hay entregas del Worker | Conteos por entrega | Parte A |
| 10 | **"En espera"** y **"aviso no entregado"** | Oportunidades | No existen: el viaje (RN-008) y los avisos son de la parte C | Los produce la parte C; la UI solo los muestra | Parte C |
| 11 | **"Ya no disponible"** | Oportunidades | RN-009 §11 ya dice cuándo: la oportunidad se agotó o subió el precio, y se marca en el tablero sin aviso. Falta el mecanismo: qué dato lo dispara | Lo define la pista de datos (scraper), fiel a RN-009 §11; no bloquea la UI | Pista de datos |

Los puntos 2, 5 y 7 son decisiones para el 7 de dic. (decisión 3 y preguntas 8 y 15 de
[preguntas-para-jesus.md](preguntas-para-jesus.md)); el 1 ya está dentro de la UI v1 (falta
decidir cómo, pregunta 7) y el 11 pasó a la pista de datos.

## 8. Etiquetas que la guía de estilo todavía no cubre

El motor produce códigos que la guía (§7) no tiene en su mapa de apariencia. Entran en la UI v1
(pregunta 13 de [preguntas-para-jesus.md](preguntas-para-jesus.md)):

| Código | Etiqueta propuesta | Apariencia propuesta |
|---|---|---|
| `PRECIO_NORMAL` (RN-012) | Precio normal | Neutra, como "Precio competitivo" |
| `NO_APLICA` (usados, DEC-215) | No aplica (usado) | Neutra, sin insignia en la lista |
| `in_stock` | En existencia | `success` sin ícono |
| `listed` (DEC-223) | Publicado (particular) | Neutra |
| `SIN_NIVEL` | Sin nivel | Neutra, solo en filtros e historial |
| `POR_REVISAR` (estado de canal) | Por revisar | `warning`, como la revisión manual |
