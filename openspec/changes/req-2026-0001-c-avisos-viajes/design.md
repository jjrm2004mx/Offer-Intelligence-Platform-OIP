# Design

## Context

Segundo cambio de la parte C del REQ-2026-0001 v2.10 (DEC-335). Lo que ya está en `main`: la parte B (motor, cargador, capturas `store_visit` y `actual_result`, tablas TAB-01 a TAB-12) y el primer cambio de C (`req-2026-0001-c-tablero`: lectura, API, acceso, pantallas). Decisiones de este cambio, de Jesús, el 2026-12-06: **DEC-343** (bot con botones como último hito), **DEC-344** (km de un viaje con varias tiendas) y **DEC-345** (lote de 21 decisiones menores, citadas aquí como "DEC-345 n"). Las tareas las implementa GitHub Copilot en VS Code, una por una, en un solo clon de Windows; cada tarea de `tasks.md` es autosuficiente.

## Goals / Non-Goals

**Goals**
- Cumplir C1 a C11, C14 (a) y (b) y C15 con (b) a (d), con pruebas automatizadas.
- Toda regla en funciones **puras** (sin reloj, sin red, sin base), probadas minuto a minuto con instantes explícitos; el servicio solo orquesta.
- Una sola salida de red nueva, hacia Telegram, en un solo módulo.
- El motor de la parte B sigue siendo reproducible con el tope levantado y la demanda recalibrada.

**Non-Goals**
- La consulta real a la tienda de la re-consulta (parte A).
- "Ya no disponible" (parte A).
- Escritura desde el tablero web: sigue de solo lectura (DEC-339). Lo que escribe Jesús entra por archivo o por el bot.
- Cambiar el contrato de ingesta 3.1 o las capturas de la parte B.

## Decisions

### 1. Componentes y límites entre módulos

| Reutiliza sin cambiar | Extiende | Crea |
|---|---|---|
| `oip.dinero` (`redondear`, `formatear_monto`), `oip.catalogos`, `oip.lectura.formato` y `oip.lectura.textos` (formato y etiquetas), `oip.evaluacion.identificacion.confianza_disponibilidad` (confianza RN-007 §4.1 a un instante), `oip.persistencia.vigente.consulta_vigentes` (CMP-25), `oip.entradas.capturas.ResultadoVisita`, `conexion.url_de_conexion` y `traducir_error` | `oip.configuracion` (`schemaVersion` "2"), `config/oip-config.yaml`, `oip.evaluacion` (contexto, rentabilidad, demanda local, entrada canónica), `oip.persistencia.ensamblador` (llena el contexto nuevo), `oip.lectura` y `oip.web` (bloques nuevos), `oip.cli`, `scripts/check-egress.sh`, `deploy/`, runbook | `oip.viajes`, `oip.registros`, `oip.avisos`, `oip.persistencia.avisos`, `MIG-0007`, `MIG-0008` |

| ID | Módulo | Responsabilidad | Prohibido | Depende de |
|---|---|---|---|---|
| CMP-43 | `oip/configuracion.py` (extiende) | `schemaVersion` `"1"` o `"2"`; con `"2"` exige `trips`, `alerts` y `records` (CTR-16) y acepta en `stores` los campos de distancia; con `"1"` esas secciones no existen y todo sigue igual (las evaluaciones viejas se recalculan con su entrada) | Valores por defecto en el código | — |
| CMP-44 | `oip/viajes/costos.py` | `zona(km_garita, trips)`, `costo_viaje(tiendas, trips, traslados)` y `ganancia_viaje(ganancias, costo)`: RN-008 §4.1 y §4.2 con DEC-344; redondeo una vez por fórmula | Reloj, I/O | CMP-43, `oip.dinero` |
| CMP-45 | `oip/viajes/rutas.py` | `armar_viajes(candidatas, sucursales, trips, traslados) -> PlanDeViajes`: combinaciones de hasta `max_stores` tiendas, gana la de mayor ganancia que alcanza el mínimo de su zona (empate: menos km, después la tienda más cercana, después el código); repite con las que quedan (DEC-345 15); `recomendacion(...)` ir / en espera / no ir; `llamar(ganancia, confianza, trips)` | Reloj, I/O | CMP-44 |
| CMP-46 | `oip/registros/historial.py` | `historial_efectivo(visitas, records)` (S-15), `ajustar_por_historial(confianza, visitas, records)` (RN-007 §4.1), `precios_distintos(visitas, records) -> bool` (RN-007 §11), `confirmada_por_llamada(visitas, tienda, producto, instante, trips)` | Reloj, I/O | CMP-43 |
| CMP-47 | `oip/viajes/confianza.py` | `confianza_del_viaje(observacion, reconsulta, visitas, instante, configuracion) -> ConfianzaDelViaje` (DEC-345 16): confianza RN-007 a `instante` con el dato más nuevo (observación o re-consulta exitosa), bajada por historial, subida a Alta por llamada confirmada; marca "no se pudo confirmar" si la última re-consulta falló | Reloj, I/O | `identificacion`, CMP-46 |
| CMP-48 | `oip/registros/ventas.py` y cambios en `oip/evaluacion` | `dias_de_venta(resultado)`, `dias_por_unidad_recalibrados(dias, records)` (mediana, mitad hacia arriba a días enteros, DEC-345 12), `nivel_recalibrado(dias, records)` (S-26). En el motor: el tope de primera compra no aplica si `producto_vendido`; la demanda local de la categoría usa los días recalibrados con 5 o más ventas (C10) | I/O en el motor | CMP-43 |
| CMP-49 | `oip/avisos/decision.py` | `decidir_aviso(oportunidad, previo, configuracion) -> DecisionAviso`: tipo (inmediato, resumen, solo tablero, ya no recomendado, no se avisa por repetición, no se avisa por disponibilidad en línea), clave de cadena (producto + cadena), regla de no repetir (C5), filtro de DEC-345 1, compuerta del viaje (S-17, C4) | Reloj, I/O | CMP-43 |
| CMP-50 | `oip/avisos/ventana.py` | Máquina de estados de S-29 y S-32: `Ventana` inmutable con `decidir`, `primer_intento`, `entregado`, `fallo`, `vencidos`, `liberar_acumulados`, `cuenta(t)` y `proximo_evento(t)` | Reloj, I/O | CMP-43 |
| CMP-51 | `oip/avisos/mensajes.py` | HTML de Telegram de la guía §10: aviso inmediato (con sucursales y viaje), agrupado, resumen, aviso de tienda, prefijo 🧪 | Montos sin `formatear_monto` | `oip.lectura.formato`, `textos` |
| CMP-52 | `oip/avisos/telegram.py` | Único módulo con red: `EmisorTelegram.enviar(html, botones) -> Envio` y `recibir(desde, espera)` (bot) con `urllib.request` hacia `https://api.telegram.org` fijo; `EmisorFalso` para pruebas | Cualquier otro host; registrar el token o el texto | stdlib |
| CMP-53 | `oip/persistencia/avisos/` (`tablas.py`, `postgres.py`, `memoria.py`) | `RepositorioAvisos` (CTR-18): avisos, intentos, viajes, re-consultas y avisos de tienda; mismas pruebas para los dos adaptadores | SQL en `oip.avisos` | MIG-0007 |
| CMP-54 | `oip/avisos/servicio.py` | `Servicio.tick(ahora)`: lee lo nuevo, arma viajes, decide, envía, reintenta, libera acumulados, resumen, esperas vencidas, avisos de tienda; `correr(reloj, pausa)` | Reglas propias (solo llama a CMP-45 a CMP-51) | CMP-45 a CMP-53 |
| CMP-55 | `oip/viajes/reconsulta.py` | Puerto `ReConsulta.consultar(tienda, publicacion) -> ResultadoReConsulta`; `ReConsultaSinParteA` siempre falla (DEC-345 8) | Clientes HTTP | — |
| CMP-56 | `oip/lectura` y `oip/web` (extiende) | Bloques "en espera", "aviso no entregado", Viajes, Avisos de tienda y "canal distinto" (CTR-19) | Escribir | CMP-53 |
| CMP-57 | `oip/avisos/bot.py` (último hito) | Sondeo largo, filtro de `chat_id`, botones, acciones como capturas `store_visit` y re-consultas | Webhook, puertos de entrada | CMP-52, CMP-53, CMP-55 |
| CMP-58 | `deploy/` y runbook | `oip-avisos.container`, secreto `oip_telegram_token`, regla de firewall a `api.telegram.org`, prueba de host del primer aviso | — | CMP-54 |
| MIG-0007 | `migrations/versions/0007_avisos_y_viajes.py` | TAB-13 a TAB-19 (CTR-17), rol `oip_avisos` y lectura de esas tablas para `oip_lector` | Tocar TAB-01 a TAB-12 | MIG-0006 |
| MIG-0008 | `migrations/versions/0008_bitacora_bot.py` | TAB-20 (bitácora del bot) | — | MIG-0007 |

**Límites:** `oip.viajes`, `oip.registros` y `oip.avisos` (salvo `servicio.py`, `telegram.py` y `bot.py`) no importan `sqlalchemy`, `urllib`, `fastapi` ni `datetime.now`. Solo `oip/avisos/telegram.py` importa `urllib.request` (lo verifica el gate, §16).

### 2. Flujos

```mermaid
flowchart LR
    B["Parte B: evaluación guardada"] --> S["CMP-54 tick(ahora)"]
    V["store_visit / actual_result (archivo o bot)"] --> S
    S --> R["CMP-45 viajes"]
    R --> C["CMP-47 confianza del viaje"]
    S --> D["CMP-49 decisión"]
    D --> W["CMP-50 ventana"]
    W --> M["CMP-51 mensajes"] --> T["CMP-52 Telegram"]
    S --> P[("CMP-53 TAB-13 a TAB-19")]
    P --> L["Tablero (CMP-56)"]
```

**Un `tick(ahora)`**, en este orden, dentro de una transacción por paso:

1. **Viajes.** Arma el plan con las oportunidades vigentes a `ahora` (CMP-25, `NIVEL_ASIGNADO`) de tienda física y recoger en tienda (§4 y §5). Guarda los cambios de recomendación (TAB-15 y TAB-16).
2. **Decisiones.** Toma las evaluaciones vigentes `NIVEL_ASIGNADO` sin decisión y las reevaluaciones `no_longer_recommended` (§6), en orden de `evaluated_at` y después `id`, y las oportunidades de tienda cuyo viaje pasó a "ir" en el paso 1. Una por una: `decidir_aviso` y, si es inmediata, `Ventana.decidir(ahora)` (aparta o acumula).
3. **Envíos.** Para cada aviso apartado sin primer intento y cada reintento vencido (`proximo_intento ≤ ahora`): arma el HTML, envía, registra el intento (TAB-17) y actualiza la ventana (`entregado` o `fallo`).
4. **Acumulados.** Si hay acumulados y `cuenta(ahora) < max_per_window`, arma **un** agrupado con todos, lo aparta y lo envía en el mismo tick.
5. **Resumen.** Si `ahora` pasó una hora de `alerts.digest_times` (zona PAR-01) y ese resumen no salió, lo arma y lo envía (no cuenta en la ventana).
6. **Tiendas.** Levanta o limpia los avisos de tienda (precios distintos, sin distancia; TAB-19) y envía los de precios distintos (DEC-345 10).

El proceso `oip avisos correr` llama a `tick(reloj())` cada `OIP_AVISOS_PAUSA_S` (30 s, CTR-20). Con una pausa de 30 s el primer intento sale en menos de 1 min (RNF-2). Las pruebas llaman a `tick` con instantes explícitos y un `EmisorFalso`.

### 3. Reloj e instantes

- Todo instante es `datetime` con zona, guardado en UTC; las horas del resumen se leen en `general.timezone` (PAR-01). Un `datetime` sin zona levanta `TypeError` en toda función pública.
- Las funciones puras reciben `ahora`; nadie llama a `datetime.now()` fuera de `servicio.correr` y `bot.correr`.
- La decisión de un aviso ocurre en el `tick` que la procesa (en producción, menos de 30 s después de la evaluación). Las pruebas de C7 y C15 usan la máquina de la ventana (CMP-50) con los instantes del REQ: decisión a la hora de evaluación, envío a la hora que dice el escenario.

### 4. Viajes (RN-008; DEC-344; DEC-345 15)

**Sucursal** (PAR-03 con `schemaVersion` "2", CTR-16): `garita_km` (km en línea de manejo desde la garita más cercana, para la zona), `trip_km` (km de ida y vuelta desde Tijuana) y `trip_drive_hours` (horas de manejo de ida y vuelta). Una sucursal sin `garita_km`, `trip_km` o `trip_drive_hours`, o una `storeCode` que no está en PAR-03, es una **tienda sin distancia** (C14 b, DEC-345 3).

**Fórmulas** (montos `Decimal`; `redondear` una vez al final de cada fórmula; horas y km sin redondear):

```
zona(t)            = ZONA_1 si garita_km ≤ trips.zones.zone1_max_km; ZONA_2 si ≤ zone2_max_km; LEJOS si no
km del viaje       = max(trip_km de sus tiendas) + trips.extra_store_km × (tiendas − 1)          (DEC-344)
manejo del viaje   = max(trip_drive_hours) + trips.extra_store_hours × (tiendas − 1)               (DEC-344)
horas del viaje    = manejo del viaje + trips.border_wait_hours + trips.hours_per_store × tiendas
costo del viaje    = redondear(km × transport.cost_per_km + horas × transport.hour_value + transport.fixed_costs)
ganancia del viaje = redondear(Σ total_profit del canal elegido de cada oportunidad − costo del viaje)
mínimo             = trips.zone_min_profit[zona más lejana de la ruta]
```

`transport` es `local_sale.transport` (PAR-12): la misma tarifa de RN-008 §4.3 (DEC-142, DEC-148). `total_profit` es el de `evaluation_channel` del `chosen_channel` (ya redondeado por la parte B).

**Comprobación con el REQ:** Zona 1 típica (`trip_km` 50, `trip_drive_hours` 1, 1 tienda): 50 × 0.20 + (1 + 1.5 + 0.5) × 15 = **$55**. Los Ángeles (`trip_km` 400, 6 h): 80 + 8 × 15 = **$200**. RN-008 ejemplo C con DEC-344 no se usa como escenario (sus 60 km y 1.2 h eran datos dados).

**Candidatas:** oportunidades vigentes `NIVEL_ASIGNADO` con `purchase_mode` `tienda` o `recoleccion`, con tienda con distancia y con confianza del viaje (§5) Alta o Media. Sin distancia → `NO_IR` con motivo `SIN_DISTANCIA` y aviso de tienda (C14 b). Confianza Baja → `NO_IR` con motivo `CONFIANZA_BAJA`.

**Armado** (`armar_viajes`): agrupa las candidatas por tienda (ganancia de la tienda = suma de sus `total_profit`); toma como máximo `trips.max_candidate_stores` tiendas (las de mayor ganancia, empate por `garita_km` y después código); prueba todas las combinaciones de 1 a `trips.max_stores` tiendas; una combinación **paga** si su ganancia del viaje ≥ su mínimo. Gana la de mayor ganancia del viaje; empate: menos km del viaje, después menor `garita_km` máximo, después los códigos ordenados. Sus oportunidades quedan **`IR`**. Se repite con las tiendas restantes hasta que ninguna combinación pague. Las candidatas que quedan fuera quedan **`EN_ESPERA`** hasta `primera_espera + trips.wait_days.normal` (o `clearance` si `is_clearance` de la oferta es verdadero); al vencer, **`NO_IR`** con motivo `ESPERA_VENCIDA` (RN-008 §11). Más de 4 tiendas que pagan se reparten en viajes distintos por construcción (RN-008 §11).

**Llamar** (RN-007 §4.1): `ganancia del viaje ≥ trips.call.min_profit`, o `confianza Media y ganancia ≥ trips.call.min_profit_medium`, con la confianza más baja entre las oportunidades del viaje.

**Re-consulta antes de salir** (C8; CMP-55): `oip viaje reconsultar --tienda <código>` (y el botón del bot) llama al puerto para cada publicación de esa tienda en un viaje `IR`; guarda el resultado en TAB-18 `availability_check` (CTR-17). Con éxito, el dato de la re-consulta pasa a ser el dato de disponibilidad de la confianza del viaje (instante = el de la re-consulta) y el siguiente `tick` recalcula: Media → se recomienda llamar; Baja → sale de la ruta (`NO_IR`, `CONFIANZA_BAJA`) y el viaje se recalcula sin ella. Con falla, la confianza no cambia y el viaje lleva la marca **"no se pudo confirmar"** (RN-007 §11).

### 5. Confianza del viaje (RN-007; DEC-345 9 y 16)

`confianza_del_viaje(...)`:

1. **Dato de disponibilidad:** el más nuevo entre la observación de la oferta y la última re-consulta exitosa de esa publicación (`availability_check.ok`).
2. **Base:** `confianza_disponibilidad(dato, ahora, levels.confidence)` de la parte B (S-25: recoger en tienda con `in_stock_confirmed` = Alta).
3. **Historial de la tienda** (solo tienda física): `ajustar_por_historial` baja un nivel si, en el historial efectivo, hay al menos `records.store_history.min_visits` visitas y al menos `failures_to_downgrade` `not_found` entre las últimas `last_n`.
4. **Llamada:** con una visita `confirmed_by_call` de esa tienda y ese producto (o esa evaluación) con `visited_at` en `[ahora − trips.call_confirmation_hours, ahora]`, la confianza es **Alta** (RN-007 §4.1).

**Historial efectivo** (S-15): las visitas de la tienda con `result` en `found`, `not_found` o `different_price`, en orden de `visited_at` (empate por `id`). Si en ellas hay `records.store_history.hits_to_recover` `found` seguidos, el historial efectivo empieza **después** de la última racha completa; antes de eso, son todas. `confirmed_by_call` no entra al historial (es una llamada, no una visita al anaquel). C9: `not_found, not_found, found, found` + "4 disponibles" hace 3 h → base Alta, 4 visitas y 2 fallas → **Media**; con un `found` más, la racha de 3 vacía el historial → Alta.

**Precios distintos** (C14 a; RN-007 §11): con al menos `records.store_history.price_mismatch_to_alert` `different_price` entre las últimas `last_n` visitas del historial **completo** de la tienda, la tienda tiene aviso de precios distintos. Se envía una vez cuando aparece y se limpia cuando deja de cumplirse (DEC-345 10).

### 6. Decisión del aviso (RN-009 §4.3 y §4.4; S-16, S-17, S-33; DEC-345 1, 17 y 18)

`decidir_aviso(oportunidad, previo, configuracion)` sobre la evaluación vigente:

| Orden | Condición | Decisión |
|---|---|---|
| 1 | Reevaluación con `no_longer_recommended` cuya evaluación anterior tuvo un aviso **entregado** | `YA_NO_RECOMENDADO` (va al resumen, sin aviso inmediato) |
| 2 | `result` ≠ `NIVEL_ASIGNADO` o `alert_level` nulo | `SOLO_TABLERO` |
| 3 | `alert_level` = `VIGILAR` | `SOLO_TABLERO` |
| 4 | Envío o recoger en tienda cuyo estado de disponibilidad no es `in_stock_confirmed` | `NO_AVISA_DISPONIBILIDAD` (DEC-345 1; solo tablero) |
| 5 | Tienda física o recoger en tienda sin recomendación `IR` | `EN_ESPERA` o `NO_IR` (solo tablero; S-17) |
| 6 | Hay un aviso entregado de la misma **clave** (producto + cadena) hace menos de `alerts.no_repeat_hours`, con nivel ≥ y precio > `previo × (1 − price_drop_pct/100)` | `REPETIDO` (no se avisa) |
| 7 | `alert_level` con `alert: immediate` en PAR-13 | `INMEDIATO` |
| 8 | `alert_level` con `alert: digest` | `RESUMEN` |

- **Nivel del aviso:** `evaluation.alert_level` (S-33, ya calculado por la parte B). El cuerpo muestra aparte el canal con mejor ganancia total y el de mejor nivel (de `evaluation_channel`).
- **Un aviso por cadena** (C6): un aviso inmediato o una línea del resumen lleva **todas** las oportunidades vigentes de su clave que en ese momento también serían `INMEDIATO` (o `RESUMEN`), con las sucursales ordenadas por `garita_km` (sin distancia al final) y su confianza del viaje. Las de la misma clave ya incluidas quedan con la misma decisión y el mismo aviso.
- **Precio para no repetir:** `price_observation.price` de la oferta; la baja se mide contra el precio del último aviso entregado de la clave (C5: $29 → $27 = 6.9% ≥ 5% → se avisa).
- **Decisiones que cambian:** `EN_ESPERA` y `NO_AVISA_DISPONIBILIDAD` no son finales: cada `tick` las vuelve a decidir mientras la evaluación siga vigente (el viaje puede pasar a `IR` o la disponibilidad a `in_stock_confirmed`). Las demás decisiones son finales para esa evaluación; una evaluación nueva de la misma publicación se decide de nuevo.
- **Retiros** (S-16): sin dato de retiros del mercado (el Inc. 1 no tiene ese dato), todo aviso de oportunidad dice "revisar retiros antes de comprar".

### 7. Ventana de agrupación y reintentos (S-29, S-32)

`Ventana` (CMP-50) es un valor inmutable con los avisos que **cuentan** (inmediatos y agrupados; el resumen y los avisos de tienda no) y los acumulados en espera. Cada aviso tiene: `decidido_en`, `primer_intento` (opcional), `entregado_en` (opcional), `no_entregado_en` (opcional).

```
ocupa(a, t)  = a decidido en ≤ t y (no entregado ni no_entregado todavía)        # lugar apartado
             o (a.entregado_en ≤ t y a.entregado_en > t − window_minutes)          # cuenta por la entrega real
cuenta(t)    = número de avisos a con ocupa(a, t)
```

- `decidir(oportunidad, t)`: si `cuenta(t) < max_per_window` aparta un lugar (aviso individual); si no, la acumula.
- `entregado(aviso, t)` y `fallo(aviso, t)`: los intentos van en `primer_intento + retry_minutes[i]` (1, 5 y 15 min); si falla el último, `no_entregado_en = t` y el lugar se libera en `t` (S-32).
- `liberar_acumulados(t)`: si hay acumulados y `cuenta(t) < max_per_window`, devuelve **un** agrupado con todos (en orden de decisión), que aparta su lugar en `t`.
- `proximo_evento(t)`: el menor instante > t en que cambia la cuenta (una entrega que sale de la ventana en `entregado_en + window_minutes`, un reintento vencido). Lo usan las pruebas y el servicio para no perder el instante exacto.
- El límite es exclusivo: un envío de las 10:02 ya no cuenta a las 11:02 (`(t − 60 min, t]`).

**Las pruebas de C7, C11 y C15** (T55) recorren la máquina con los instantes del REQ: decisiones a la hora de evaluación y entregas o fallas según el escenario (individual a +2 min; agrupado al liberarse). C15 (c): R3 entregado a las 10:07 cuenta desde 10:07 y sale a las 11:07.

### 8. Mensajes (guía §10; DEC-345 20)

HTML de Telegram (`parse_mode=HTML`), con `html.escape` en todo texto variable; montos con `formatear_monto` y porcentajes con 1 decimal (DEC-060); orden fijo de la guía §10.2. Botones solo con el bot (T63). Ejemplos de las pruebas, con las cifras de B1 (no inventadas):

```
✅ <b>Muy recomendable</b> · Amazon
<b>{marca} {modelo}</b>
Home Depot · Chula Vista (Zona 1) · Confianza Alta · hace 2 h
Home Depot · National City (Zona 1) · Confianza Media · hace 5 h
Viaje: ir · ganancia <code>$79.19</code> · costo <code>$55.00</code>
Mejor ganancia: Amazon <code>$134.19</code> · Mejor nivel: Amazon
⚠️ Revisar retiros antes de comprar
<a href="…">Abrir en OIP</a>
```

- **Agrupado:** encabezado `⚡ {n} oportunidades en la última hora` y una línea por oportunidad (nivel, producto, cadena, ganancia).
- **Resumen:** `👍 <b>Resumen {hora}</b>`, recomendables ordenadas por rendimiento mensual, después "Ya no recomendado" y "Registra la distancia de {tienda}" (DEC-345 11).
- **Aviso de tienda:** `🏬 {tienda}: 2 de las últimas 5 visitas con precio distinto al de la página`.
- **Modo desarrollo:** si `OIP_AVISOS_MODO=desarrollo`, todo mensaje empieza con `🧪 <b>MODO DESARROLLO</b> — datos de prueba`.
- **Prohibido:** URL de comercios en el texto (solo `href`), datos de clientes, tokens, IP, `chat_id`.
- El enlace "Abrir en OIP" usa `OIP_AVISOS_URL_TABLERO` (CTR-20) + `/evaluaciones/{id}`.

### 9. Telegram (CMP-52; DEC-345 5)

- `EmisorTelegram(token, chat_id, tiempo_limite=10)`: `POST https://api.telegram.org/bot{token}/sendMessage` con JSON (`chat_id`, `text`, `parse_mode`, `disable_web_page_preview`, `reply_markup` opcional) por `urllib.request.urlopen` con `ssl.create_default_context()`. Respuesta `ok: true` → entregado (instante del reloj inyectado al volver); cualquier excepción, tiempo agotado, estado HTTP ≠ 200 u `ok: false` → **falla** con un código corto (`TIEMPO`, `HTTP_429`, `HTTP_5XX`, `RED`, `RESPUESTA`), sin el texto de la respuesta.
- La URL base es una constante del módulo; el token se lee de `/run/secrets/oip_telegram_token` y nunca se registra (el `repr` del emisor lo oculta). `chat_id` sale de `alerts.telegram.chat_id` (REQ §6; DEC-211).
- `EmisorFalso(guion)`: entrega o falla según un guion por intento; lo usan todas las pruebas. Ninguna prueba abre la red.
- `recibir(desplazamiento, espera_s)` (bot, T62): `getUpdates` con sondeo largo (`timeout` 50 s).

### 10. Modelo de datos (MIG-0007, MIG-0008; CTR-17)

| Tabla | Qué guarda | Columnas clave |
|---|---|---|
| TAB-13 `alert` | Un mensaje: inmediato, agrupado, resumen o de tienda | `id`, `kind` (`INMEDIATO`, `AGRUPADO`, `RESUMEN`, `TIENDA`), `decided_at`, `first_attempt_at`, `next_attempt_at`, `delivered_at`, `undelivered_at`, `attempts`, `body` (HTML enviado), `digest_slot` (fecha y hora del resumen, único) |
| TAB-14 `alert_decision` | La decisión de cada oportunidad (una por evaluación) | `evaluation_id` (único), `product_id`, `chain`, `decided_at`, `decision` (§6), `alert_level`, `price`, `alert_id` (nulo si no va en un mensaje o si está acumulada), `accumulated` |
| TAB-15 `trip_state` | La recomendación de viaje vigente de cada oportunidad de tienda | `evaluation_id` (único), `store_code`, `recommendation` (`IR`, `EN_ESPERA`, `NO_IR`), `reason`, `first_waiting_at`, `wait_until`, `trip_id`, `confidence`, `unconfirmed`, `updated_at` |
| TAB-16 `trip` | Un viaje `IR` | `id`, `computed_at`, `stores` (texto[]), `zone`, `km`, `hours`, `cost`, `opportunities_profit`, `trip_profit`, `call`, `config_version_id` |
| TAB-17 `alert_attempt` | Cada intento | `alert_id`, `attempted_at`, `ok`, `error_code` |
| TAB-18 `availability_check` | Cada re-consulta | `id`, `store_code`, `listing_id`, `checked_at`, `ok`, `state`, `quantity`, `error_code` |
| TAB-19 `store_notice` | Avisos de tienda | `store_code`, `kind` (`PRECIOS_DISTINTOS`, `SIN_DISTANCIA`), `raised_at`, `cleared_at`, `alert_id` |
| TAB-20 `bot_event` (MIG-0008) | Bitácora del bot | `received_at`, `allowed`, `action`, `store_code`, `evaluation_id`; **sin** texto ni `chat_id` de chats ajenos |

Montos con el tipo `MONTO` de la parte B; códigos con `CHECK` contra sus enums (como `tablas._en`). La ventana se reconstruye desde TAB-13 (`kind` en `INMEDIATO`, `AGRUPADO`) y TAB-14 (`accumulated`). Índices: `alert(delivered_at)`, `alert(next_attempt_at) WHERE delivered_at IS NULL AND undelivered_at IS NULL`, `alert_decision(chain, product_id, decided_at)`.

**Roles** (CTR-21): `oip_avisos` (login, `CONNECTION LIMIT 3`) con `SELECT` en lo que lee `oip_lector` (CTR-15) más `store_visit` y `opportunity_outcome`, e `INSERT, UPDATE` solo en TAB-13 a TAB-19 (y TAB-20 en MIG-0008, más `INSERT` en `store_visit` para el bot); `oip_lector` recibe `SELECT` en TAB-13 a TAB-19. `REVOKE CONNECT, TEMPORARY FROM PUBLIC` ya lo hace MIG-0006.

### 11. Registros y motor (C10; DEC-345 12 a 14; RNF-4)

- **Contexto** (`ContextoEvaluacion`, campos nuevos con valor por omisión vacío): `producto_vendido: bool = False` y `dias_ventas_locales: tuple[int, ...] = ()`.
- **Ensamblador:** `producto_vendido` = hay un `opportunity_outcome` cuya evaluación es del mismo producto y con `sold_on` ≤ el día local del instante; `dias_ventas_locales` = para cada `opportunity_outcome` con `channel = local` cuya evaluación tiene la misma `category` de la oferta y `sold_on` ≤ ese día, `(sold_on − purchased_on).days`, en orden de `sold_on` y después `id`.
- **Motor:** `tope_primera_compra` no se aplica si `producto_vendido` (el tope queda sin límite, y las unidades siguen topadas por ventas, disponibles y límite por cliente). Con `len(dias_ventas_locales) ≥ records.local_recalibration.min_sales`: días por unidad = mediana (con número par, el promedio de los dos del medio), redondeada a entero con `ROUND_HALF_UP`, mínimo 1; nivel de demanda = S-26 con `high_max_days` y `medium_max_days`; después aplica la competencia de RN-017 (baja un nivel), y si el nivel final es baja el canal local no es viable. C10: 5, 8, 10, 12, 20 → **10** días → alta; 30 ÷ 10 = 3 ventas al mes.
- **Entrada canónica** (`_canonico`): los dos campos nuevos se guardan en `input_snapshot` solo si no están vacíos, así la entrada de las evaluaciones viejas no cambia y `oip evaluacion recalcular` sigue dando lo mismo (RNF-4).
- **Canal distinto** (RN-018 §8): la lectura compara `opportunity_outcome.channel` con `evaluation.chosen_channel` y lo muestra (CTR-19).

### 12. Configuración (CTR-16; DEC-345 19)

`schemaVersion: "2"`. Secciones nuevas (valores del REQ y las RN; los marcados [DEC-344] los decidió Jesús):

```yaml
stores:                               # PAR-03, con distancia
  hd-chula-vista: {retailer: homedepot, garita_km: 12, trip_km: 50, trip_drive_hours: 1}   # ejemplo de prueba
trips:                                # PAR-14 [RN-008 §4]
  border_wait_hours: 1.5
  hours_per_store: 0.5
  zones: {zone1_max_km: 20, zone2_max_km: 40}
  zone_min_profit: {ZONA_1: 50.00, ZONA_2: 75.00, LEJOS: 150.00}
  wait_days: {normal: 2, clearance: 1}
  max_stores: 4
  max_candidate_stores: 12            # [DEC-345 15]
  extra_store_km: 10                  # [DEC-344]
  extra_store_hours: 0.25             # [DEC-344]
  call: {min_profit: 100.00, min_profit_medium: 50.00}     # [RN-007 §4.1]
  call_confirmation_hours: 2          # [RN-007 §4.1]
alerts:                               # PAR-15 [RN-009 §4.4; S-29; S-32]
  digest_times: ["08:00", "18:00"]
  no_repeat_hours: 24
  price_drop_pct: 5
  grouping: {max_per_window: 10, window_minutes: 60}
  retry_minutes: [1, 5, 15]
  telegram: {chat_id: 0}              # se carga con el chat_id real de Jesús (DEC-211)
records:                              # PAR-16 [RN-007 §4.1, §11; RN-017 §4; S-26]
  store_history: {min_visits: 3, last_n: 5, failures_to_downgrade: 2, hits_to_recover: 3, price_mismatch_to_alert: 2}
  local_recalibration: {min_sales: 5, high_max_days: 10, medium_max_days: 21}
```

En `config/oip-config.yaml` las sucursales reales las carga Jesús (`stores` sigue vacío hasta entonces; los ejemplos viven en `tests/fixtures/`). `chat_id: 0` deja `oip-avisos` sin arrancar (CTR-20) hasta que Jesús lo cambie.

### 13. Contratos

| ID | Contrato | Forma |
|---|---|---|
| CTR-16 | Configuración `schemaVersion` "2" | §12; con "1" no hay `trips`, `alerts` ni `records` y `oip-avisos` no arranca |
| CTR-17 | Tablas TAB-13 a TAB-20 | §10 |
| CTR-18 | `RepositorioAvisos` (Protocol) | `vigentes_para_avisos(ahora)`, `decisiones_pendientes()`, `guardar_decision`, `guardar_aviso`, `guardar_intento`, `ventana(ahora)`, `estados_de_viaje()`, `guardar_estado_de_viaje`, `guardar_viaje`, `guardar_reconsulta`, `ultima_reconsulta(listing)`, `visitas(tienda)`, `avisos_de_tienda()`, `guardar_aviso_de_tienda`, `resumen_enviado(slot)`; misma batería para memoria y PostgreSQL |
| CTR-19 | Lectura y API | `GET /api/v1/viajes`, `GET /api/v1/avisos?estado=no_entregado`, `GET /api/v1/tiendas/avisos`; las filas de evaluación agregan `viaje` (recomendación, motivo, espera hasta) y `aviso` (decisión, estado); bloques del tablero "En espera", "Aviso no entregado", "Viajes", "Tiendas" |
| CTR-20 | Variables de entorno de `oip-avisos` | `OIP_DATABASE_URL` (rol `oip_avisos`) y `/run/secrets/oip_avisos_password`; `/run/secrets/oip_telegram_token`; `OIP_CONFIG`; `OIP_AVISOS_PAUSA_S` (30); `OIP_AVISOS_MODO` (`real` o `desarrollo`); `OIP_AVISOS_URL_TABLERO`; `OIP_AVISOS_DESDE` (instante ISO: las evaluaciones anteriores no se avisan, para no vaciar el historial de B en el primer arranque) |
| CTR-21 | Roles | §10 |
| CTR-22 | CLI | `oip avisos correr`; `oip avisos tick --ahora <ISO>` (una vuelta, para el runbook); `oip avisos prueba` (manda un mensaje de prueba con 🧪); `oip viaje reconsultar --tienda <código>`; `oip bot correr` (T62) |

### 14. Dinero (RNF-8)

Solo dos fórmulas nuevas de dinero: costo del viaje y ganancia del viaje (§4), cada una con un solo `redondear` al final. La suma de `total_profit` usa los montos ya redondeados de la parte B. Comparaciones (mínimo de zona, llamada, baja de precio) sin redondear de nuevo. `float` levanta `TypeError` en toda función de `oip.viajes`. El cambio del motor (§11) no agrega fórmulas de dinero: cambia unidades y días. **Revisión independiente:** T50 (costos del viaje) y T52 (motor).

### 15. Estrategia de pruebas

| Nivel | Qué | Dónde |
|---|---|---|
| Unitarias puras | Cada fórmula y regla con los números del REQ; límites (exactamente el mínimo, 4 tiendas, la ventana a t − 60 min, el tercer reintento) | `tests/test_t5x_*.py` |
| Escenarios | Un `@pytest.mark.scenario("C1")` por escenario y variante, con sus números | Matriz de cobertura |
| Contrato del repositorio | La misma batería para memoria y PostgreSQL (`integracion`) | `tests/test_avisos_repositorio.py` |
| Servicio | `tick` con reloj falso y `EmisorFalso`: C1 de punta a punta, C11, resumen, reinicio a mitad de reintentos | `tests/test_t59_servicio.py` |
| Parte B | Toda la suite de B sigue en verde; recalcular evaluaciones viejas da lo mismo | `tests/test_t52_*.py` y la suite |
| Estáticas | Gate de egress con `urllib` solo en `telegram.py`; ningún módulo puro importa `datetime.now` | `tests/test_t58_*.py` |
| Host | Primer aviso real a Telegram y regla de firewall (Jesús, runbook) | T61 |

### 16. Seguridad

| Tema | Medida |
|---|---|
| Egress | `scripts/check-egress.sh` falla si `urllib.request`, `http.client`, `socket` o `ssl` se importan fuera de `src/oip/avisos/telegram.py`, o si aparece un host distinto de `api.telegram.org` en ese archivo. El firewall del servidor permite la salida de `oip-avisos` solo a `api.telegram.org:443` (runbook) |
| Token | `podman secret` `oip_telegram_token`; nunca en logs, excepciones ni `repr`; las excepciones de `urllib` se convierten en códigos cortos |
| Bot | Solo `alerts.telegram.chat_id`; los demás se ignoran y quedan en TAB-20 sin texto ni `chat_id`; sin webhook ni puerto de entrada (DEC-178); cada acción queda registrada |
| Base | Rol `oip_avisos` con permisos mínimos (CTR-21); el tablero sigue con `oip_lector` |
| HTML | `html.escape` en todo texto variable de los mensajes |
| FIPS | Rocky corre en modo FIPS: este cambio no usa `scrypt`, `md5` ni algoritmos fuera de FIPS (solo `ssl` del sistema) |
| Datos personales | Sin datos de clientes; de particulares solo la publicación (R-20) |

### 17. Tabla de ADR

| ADR | Tema | Este diseño |
|---|---|---|
| ADR-001 | Python / FastAPI | Respeta |
| ADR-005 | Producto ≠ publicación | Respeta (clave del aviso = producto + cadena; viaje por publicación y tienda) |
| ADR-006, ADR-018 | Oportunidad por margen y por canal | Respeta (el viaje usa el canal elegido; el motor solo cambia unidades y días por C10) |
| ADR-009, ADR-019 | Tienda física, viaje, confianza | Respeta (los implementa) |
| ADR-012 | Telegram + tablero, guía de estilo | Respeta (formato de la guía §10) |
| ADR-013 | PostgreSQL + TimescaleDB | Respeta (tablas normales, sin hypertables) |
| ADR-014, ADR-025 | Podman rootless + Quadlets | Respeta (`oip-avisos.container`) |
| ADR-017, ADR-022, ADR-024 | La casa nunca consulta comercios; Core sin spiders; firewall | Respeta (Telegram es destino permitido de la arquitectura §9; gate ampliado) |
| ADR-027 | Contratos versionados | Respeta (no cambia el contrato de ingesta ni las capturas) |
| ADR-028 | Migraciones versionadas | Respeta (MIG-0007 y MIG-0008 con reversión y prueba) |
| Los demás | Adquisición, referencias, cola, IA | No aplican |

**Ningún ADR se toca.** La arquitectura (§9, `oip-api` con el notificador) se actualiza después, solo si hace falta, como DEC-336 hizo con el tablero: `oip-avisos` es un contenedor propio (DEC-345 6).

## Risks / Trade-offs

- **Volumen de combinaciones:** con 12 tiendas candidatas y rutas de hasta 4 son 793 combinaciones por `tick`: trivial. Por eso el tope `max_candidate_stores`.
- **La ventana vive en la base:** si el servicio se reinicia a mitad de reintentos, el siguiente `tick` reconstruye la ventana y sigue (prueba de T59).
- **Datos viejos en el Inc. 1:** sin parte A habrá pocos avisos de tienda física (R-V1 de la propuesta).
- **Mediana redondeada:** con número par de ventas se redondea a días enteros (DEC-345 12); la configuración guarda días enteros.

## Migration Plan

1. T49 sube la configuración a `schemaVersion` "2" (la "1" se sigue leyendo).
2. T57 escribe MIG-0007; T62 MIG-0008. Cada una con su bajada y su prueba (la batería de migraciones de B).
3. T61: Jesús crea el secreto, aplica la regla de firewall, carga el `chat_id` y las sucursales, y arranca `oip-avisos` con `OIP_AVISOS_DESDE` = el momento de la instalación.
4. Vuelta atrás: detener `oip-avisos`; bajar MIG-0008 y MIG-0007; la parte B y el tablero no dependen de ellas (los bloques nuevos muestran vacío).

## Open Questions

Ninguna bloquea. Pendientes del experto (registro §10): DEC-295 (mientras, DEC-345 1) y DEC-268 (mientras, DEC-345 2).
