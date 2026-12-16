# Tasks

Tareas del segundo cambio de la parte C del REQ-2026-0001 v2.10 (`req-2026-0001-c-avisos-viajes`): viajes, llamada y re-consulta, avisos por Telegram, registros de Jesús y bot. **1 tarea = 1 PR**, de 4 a 8 h (DEC-228). Cada tarea dice qué construye de `design.md` con sus identificadores (`CMP`, `CTR`, `MIG`, `TAB`, `RNF`). La numeración sigue la del proyecto: **T49** en adelante, hitos desde **H18**. Las tareas van **en orden**, una a la vez, en el mismo clon (decisión de Jesús, 2026-12-06).

## Cómo pasar una tarea a Copilot

Cada tarea tiene su **prompt ya relleno** en `/mnt/project-files/informes/parte-c/avisos-viajes/prompt-copilot-T<NN>.md` (fuera del repo, entregado en el hilo). Es este modelo con el número, la rama y el título de la tarea:

```text
Implementa la tarea T<NN> de openspec/changes/req-2026-0001-c-avisos-viajes/tasks.md.

Antes de escribir código, lee en este orden:
1. CLAUDE.md (reglas que no se negocian).
2. La sección T<NN> completa de tasks.md.
3. Las secciones de openspec/changes/req-2026-0001-c-avisos-viajes/design.md que cita la tarea,
   y la spec de specs/ de cada escenario que cubre.
4. El código existente que la tarea reutiliza o extiende.

Reglas:
- Rama tarea/T<NN>-<tema> creada desde main actualizado.
- Nada fuera del alcance; si el diseño no cuadra con el código, detente y descríbelo.
- No consultes ningún comercio, ni desde una prueba. Ninguna prueba abre la red (Telegram
  incluido: usa EmisorFalso). Datos sintéticos.
- Pruebas por escenario con @pytest.mark.scenario("<ID>"), con los números del REQ.
- Deja en verde: ruff check . ; ruff format --check . ; pytest ;
  bash scripts/check-egress.sh src ; openspec validate --all --no-interactive (en Windows, py -3).
- Commits con: Change: req-2026-0001-c-avisos-viajes  /  Refs: #2
- PR hacia main titulado "T<NN>: <título>", con los comportamientos marcados y la salida de
  las pruebas. No lo apruebes ni lo fusiones (G4 es de Jesús).
```

En Windows, `pytest` completo tiene **66 fallos conocidos** del equipo (bash de WSL sin distribución y `time.tzset`; `test_t05_tester`, `test_t09_tester`, `test_t23_*`, `test_t29_tester`, `test_t33_tester`): no son de la tarea. Las pruebas `integracion` se corren en Rocky con el runbook §1.8.

## Hitos y ruta crítica

| Hito | Resultado comprobable | Tareas |
|---|---|---|
| H18 Viajes y registros, puros | La configuración "2" carga; costo, ganancia y rutas dan los números de C1 a C4; la confianza del viaje cumple C8 y C9; el aviso de precios distintos se detecta | T49, T50, T51 |
| H19 Resultados reales en el motor | El tope se levanta y la demanda se recalibra (C10) sin romper la parte B ni la reproducibilidad | T52, T53 |
| H20 Avisos, puros | La decisión cumple C5 y C6; la ventana cumple C7, C11 y C15 (b) a (d) minuto a minuto; los mensajes siguen la guía §10 | T54, T55, T56 |
| H21 Servicio de avisos | Las tablas y el repositorio guardan el estado; Telegram sale por un solo módulo; `oip avisos correr` hace C1 de punta a punta con reloj falso | T57, T58, T59 |
| H22 Tablero y servidor | El tablero muestra "en espera", "aviso no entregado", viajes y tiendas; `oip-avisos` corre en Rocky y Jesús recibe el primer aviso real | T60, T61 |
| H23 Bot (DEC-343) | Desde el aviso, Jesús registra visitas, confirma llamadas y pide re-consulta; otros chats se ignoran y se registran | T62, T63 |

**Orden:** T49 → T50 → T51 → T52 → T53 → T54 → T55 → T56 → T57 → T58 → T59 → T60 → T61 → T62 → T63. Dependencias reales en cada tarea. **T57 necesita MIG-0006 en `main`** (T45 del primer cambio) y **T60 necesita T43 y T44** del primer cambio. Total: **15 tareas, 103 h** (90 h sin el bot, T62 y T63).

**Definition of Done común:** comportamientos esperados con prueba en verde (escenarios con `scenario("<ID>")` según la matriz); `ruff check .` y `ruff format --check .` limpios; `bash scripts/check-egress.sh src` en verde; `openspec validate --all --no-interactive` en verde; sin secretos ni datos personales en código, logs, pruebas o commits; sin `float` en montos; ninguna prueba abre la red; ningún comercio consultado; gates de GitHub Actions en verde; commits con `Refs: #2` y `Change: req-2026-0001-c-avisos-viajes`; PR revisado y fusionado por Jesús (G4). Las tareas con **revisión independiente** (dinero o seguridad) la llevan antes de G4.

## 49. T49 — Configuración "2": viajes, avisos, registros y sucursales con distancia

- **Objetivo:** que todos los parámetros nuevos de la parte C (REQ §6 "Viajes" y "Avisos", RN-007, RN-017) se lean de la configuración versionada.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio.
- **Alcance:** `src/oip/configuracion.py`; `config/oip-config.yaml`; `tests/fixtures/` (una configuración "2" de prueba con sucursales).
- **Fuera de alcance:** usar los parámetros (tareas siguientes).
- **Construye (design.md):** CMP-43, CTR-16 (§12), RNF-3.
- **Comportamientos esperados:** `schema_version` acepta `"1"` y `"2"`. Con `"2"`, `trips`, `alerts` y `records` son obligatorias, con los campos y valores de §12; con `"1"` deben faltar (si vienen, error). `Sucursal` agrega `garita_km`, `trip_km` (`Monto` sin redondear, ≥ 0) y `trip_drive_hours` (≥ 0), opcionales. `zone_min_profit` exige las tres zonas `ZONA_1`, `ZONA_2`, `LEJOS`; `zones.zone1_max_km < zone2_max_km`; `digest_times` son horas `HH:MM` sin repetir; `retry_minutes` crecientes y > 0; `grouping.max_per_window ≥ 1`; `alerts.telegram.chat_id` entero. Cada error dice la ruta del parámetro, sin el valor. Las evaluaciones guardadas con `"1"` se siguen leyendo (su `input_snapshot`).
- **Guía de implementación:** nuevas clases `_Seccion` (`Viajes`, `Zonas`, `Llamada`, `Avisos`, `Agrupacion`, `TelegramConfig`, `Registros`, `HistorialTienda`, `Recalibracion`); `Configuracion.trips`, `alerts`, `records` como `... | None = None` y un `model_validator` que exige su presencia con `"2"` y su ausencia con `"1"`. Agrega un enum `Zona` (`ZONA_1`, `ZONA_2`, `LEJOS`) en `oip.catalogos` y su etiqueta en `oip.lectura.textos` ("Zona 1", "Zona 2", "Lejos"). En `config/oip-config.yaml`: `version` nueva, `schemaVersion: "2"`, las secciones de §12 con comentarios de origen (`[RN-008 §4]`, `[DEC-344]`, `[DEC-345 15]`) y `stores: {}` sin cambios (las sucursales reales las carga Jesús).
- **Pruebas que escribe:** `tests/test_t49_configuracion_v2.py`: carga la configuración real y la de prueba; cada sección faltante o sobrante según la versión; cada validación anterior con su ruta en el error; que la configuración "1" de las pruebas de B sigue cargando; que `sha256` cambia con cualquier valor nuevo.
- **Depende de:** —. **Estimación:** 6 h.
- **DoD:** común.

- [x] 49.1 Agregar las secciones y validaciones de la configuración "2" y verificar sus pruebas
- [x] 49.2 Actualizar `config/oip-config.yaml` y la configuración de prueba y verificar que la suite de B sigue en verde

## 50. T50 — Costo, ganancia y rutas del viaje (revisión independiente: dinero)

- **Objetivo:** calcular zona, costo y ganancia del viaje y armar las rutas con la recomendación ir, en espera o no ir.
- **Capacidad:** `viajes-y-llamada`. **Escenarios:** C2 (ganancia), C3, C4 (montos), C14 (b) (sin recomendación).
- **Alcance:** `src/oip/viajes/__init__.py`, `costos.py`, `rutas.py`.
- **Fuera de alcance:** la confianza del viaje (T51; aquí llega como dato), avisos, base.
- **Construye (design.md):** CMP-44, CMP-45 (§4, §14), RNF-8.
- **Comportamientos esperados:** `zona` con 20 km → `ZONA_1`, 20.01 → `ZONA_2`, 40 → `ZONA_2`, 40.01 → `LEJOS`. `costo_viaje` de una tienda de 50 km y 1 h → **$55.00**; Los Ángeles 400 km y 6 h → **$200.00**; dos tiendas (50 km/1 h y 60 km/1.2 h) → km 60 + 10 = 70, horas 1.2 + 0.25 + 1.5 + 1.0 = 3.95, costo 14 + 59.25 = **$73.25**. `ganancia_viaje` C1: 134.19 − 55 = **$79.19**; C2: **$122.15**; C3: **$45.58** y **−$12.04**; C4: **$180** y **$100**. `armar_viajes`: C2 → un viaje `IR` con las dos; C3 → `EN_ESPERA` hasta +1 día (liquidación) y +2 días (B2); C4 → `IR` con $380, `EN_ESPERA` con $300; una tienda sin distancia → `NO_IR`, motivo `SIN_DISTANCIA`; con 5 tiendas que pagan, dos viajes; una tienda Lejos que no paga no arruina un viaje de Zona 1 que sí paga; espera vencida → `NO_IR`, `ESPERA_VENCIDA`; ganancia exactamente igual al mínimo → `IR`. `llamar`: $79.19 con Alta → no; con Media → sí; $122.15 con Alta → sí; $49.99 con Media → no.
- **Guía de implementación:** dataclasses congeladas `SucursalViaje`, `Candidata` (evaluación, publicación, tienda, `total_profit`, confianza, `is_clearance`, `primera_espera`), `Viaje`, `EstadoDeViaje` y `PlanDeViajes`. Combinaciones con `itertools.combinations` sobre la lista ordenada. `redondear` de `oip.dinero` una vez por fórmula; horas y km como `Decimal` sin redondear. El instante de la espera llega como parámetro `ahora` (sin reloj). `float` → `TypeError`.
- **Pruebas que escribe:** `tests/test_t50_viajes.py` con `scenario("C2")`, `scenario("C3")`, `scenario("C4")`, `scenario("C14 (b)")` y los límites de arriba.
- **Depende de:** T49. **Estimación:** 8 h.
- **DoD:** común; revisión independiente (dinero).

- [x] 50.1 Escribir `costos.py` y verificar zona, costo y ganancia con los números del REQ
- [x] 50.2 Escribir `rutas.py` y verificar C2, C3, C4, C14 (b) y los límites del armado

## 51. T51 — Confianza del viaje, llamada, historial de la tienda y re-consulta

- **Objetivo:** la confianza con la que se decide el viaje, ajustada por el tiempo, el historial de la tienda, la llamada y la re-consulta.
- **Capacidad:** `viajes-y-llamada`, `registros-de-jesus`. **Escenarios:** C1 (llamada), C2 (llamar), C8, C9, C14 (a) (detección).
- **Alcance:** `src/oip/registros/__init__.py`, `historial.py`; `src/oip/viajes/confianza.py`, `reconsulta.py`.
- **Fuera de alcance:** guardar o enviar nada (T57, T59).
- **Construye (design.md):** CMP-46, CMP-47, CMP-55 (§4 "Re-consulta", §5).
- **Comportamientos esperados:** C9 con "4 disponibles" hace 3 h: visitas `not_found, not_found, found, found` → **Media**; agregando `found` → **Alta** y el historial efectivo queda vacío; 2 visitas `not_found` → no baja (faltan visitas). Llamada `confirmed_by_call` hace 1 h 59 min → Alta; hace 2 h 1 min → la base. C8 sobre C1 (Alta, $79.19): re-consulta `limited_stock` hace 0 h → Media → `llamar` sí; re-consulta `out_of_stock` → Baja → la candidata sale (`NO_IR`, `CONFIANZA_BAJA`) y el viaje se rearma sin ella; re-consulta fallida → la confianza anterior con `no_se_pudo_confirmar = True`. `precios_distintos`: 2 `different_price` en las últimas 5 → verdadero; 1 → falso; 2 pero una fuera de las últimas 5 → falso. `ReConsultaSinParteA().consultar(...)` siempre devuelve falla con código `SIN_PARTE_A`.
- **Guía de implementación:** las visitas llegan como tuplas de un dataclass `Visita(tienda, producto, evaluacion, resultado, visitada_en, id)`, convertidas desde `store_visit` por quien llama. La base de la confianza es `oip.evaluacion.identificacion.confianza_disponibilidad` sin cambiarla. El dato de la re-consulta se convierte a la misma `Observacion` mínima que espera esa función (estado, cantidad, `extractedAt`, `isClearance`, `purchaseMode`). `Confianza` ordenada `ALTA > MEDIA > BAJA`; bajar un nivel desde Baja deja Baja.
- **Pruebas que escribe:** `tests/test_t51_confianza.py` con `scenario("C1")`, `scenario("C2")`, `scenario("C8")`, `scenario("C9")`, `scenario("C14 (a)")` y los límites.
- **Depende de:** T50. **Estimación:** 7 h.
- **DoD:** común.

- [x] 51.1 Escribir `historial.py` y verificar C9, S-15 y la detección de precios distintos
- [x] 51.2 Escribir `confianza.py` y `reconsulta.py` y verificar C1 (llamada), C2 y C8

## 52. T52 — Tope levantado y demanda recalibrada en el motor (revisión independiente: dinero)

- **Objetivo:** que los resultados reales de Jesús levanten el tope de primera compra y recalibren la demanda local, con la evaluación reproducible.
- **Capacidad:** `registros-de-jesus`. **Escenarios:** C10 (tope y días por unidad).
- **Alcance:** `src/oip/registros/ventas.py`; `src/oip/evaluacion/contexto.py`, `rentabilidad.py`, `canales/_local.py`, `_canonico.py`; `src/oip/persistencia/ensamblador.py` (y lo que lea `opportunity_outcome` en los repositorios, si hace falta un método).
- **Fuera de alcance:** el canal distinto (T53), avisos.
- **Construye (design.md):** CMP-48 (§11), RNF-4.
- **Comportamientos esperados:** con `producto_vendido=True` el tope de primera compra no limita (con ventas al mes y disponibles altos, las unidades suben de 3 a lo que permitan ventas, disponibles y límite por cliente); con `False`, igual que hoy. `dias_por_unidad_recalibrados((5, 8, 10, 12, 20))` → **10**; `(5, 8, 10, 12)` → 9 (promedio 9.0); `(5, 8, 11, 12)` → 10 (9.5 → 10); menos de 5 ventas → `None` (sin cambio). `nivel_recalibrado(10)` → alta; 11 → media; 21 → media; 22 → baja. La demanda local de herramientas con las 5 ventas de C10 da días por unidad 10 y ventas al mes 3; la competencia sigue bajando un nivel. El ensamblador llena los dos campos desde `opportunity_outcome` (solo `sold_on` ≤ el día local del instante; solo `channel = local` para los días; misma categoría). La entrada canónica de una evaluación sin resultados reales no cambia (byte a byte) y `oip evaluacion recalcular` de las evaluaciones de prueba de B da lo mismo.
- **Guía de implementación:** campos nuevos al final de `ContextoEvaluacion` con valor por omisión (`False`, `()`). En `rentabilidad`, el tope se aplica solo si `not contexto.producto_vendido` (usa un tope "sin límite" que no cambie `unidades_recomendadas`). En `_local.py`, una función `demanda_y_dias(contexto, configuracion)` que primero recalibra y después aplica la competencia. `_canonico`: escribir las claves nuevas solo si no están vacías. Sin `float`; `ROUND_HALF_UP` para la mediana.
- **Pruebas que escribe:** `tests/test_t52_resultados_reales.py` con `scenario("C10")`: tope levantado sobre los datos de B1; días 10 y ventas 3 sobre los datos de B2 (venta local de herramientas); la entrada canónica sin cambios; `recalcular` igual. Más la suite completa de B en verde.
- **Depende de:** T49. **Estimación:** 8 h.
- **DoD:** común; revisión independiente (dinero; toca el motor).

- [x] 52.1 Escribir `ventas.py` y verificar la mediana, el redondeo y S-26
- [x] 52.2 Cambiar el contexto, el motor, la entrada canónica y el ensamblador y verificar C10, la reproducibilidad y la suite de B

## 53. T53 — Canal distinto y avisos de tienda en la lectura

- **Objetivo:** que quede visible el canal por el que Jesús vendió cuando no es el recomendado, y que la lectura sepa qué tiendas tienen precios distintos o no tienen distancia.
- **Capacidad:** `registros-de-jesus`, `viajes-y-llamada`. **Escenarios:** C10 (canal distinto), C14 (a) (detección desde la base).
- **Alcance:** `src/oip/lectura/modelos.py`, `puerto.py`; los dos adaptadores de `src/oip/persistencia/lectura/`; `tests/lectura_datos.py`.
- **Fuera de alcance:** pantallas (T60), guardar avisos (T57).
- **Construye (design.md):** §5 "Precios distintos", §11 "Canal distinto"; parte de CTR-19.
- **Comportamientos esperados:** `ConsultasLectura.resultados_reales(al)` devuelve cada `opportunity_outcome` con `canal_recomendado` (`chosen_channel` de su evaluación) y `canal_distinto` (bool). `ConsultasLectura.tiendas(al)` devuelve cada tienda con visitas o en PAR-03: zona (o "sin distancia"), visitas en historial efectivo, confianza ajustada que aplicaría, y `precios_distintos` calculado con `oip.registros.historial`. La batería de contrato pasa igual en memoria y en PostgreSQL.
- **Guía de implementación:** reutiliza `historial.py` (T51); nada de reglas nuevas en los adaptadores. Datos de prueba: agrega a `tests/lectura_datos.py` las visitas de C9 y C14 (a) y la venta de la sierra por venta local con canal recomendado Amazon.
- **Pruebas que escribe:** casos nuevos en `tests/test_lectura_contrato.py` con `scenario("C10")` y `scenario("C14 (a)")`.
- **Depende de:** T51, T52. **Estimación:** 5 h.
- **DoD:** común.

- [x] 53.1 Agregar `resultados_reales` y `tiendas` al puerto y a los dos adaptadores y verificar la batería de contrato

## 54. T54 — Decisión del aviso

- **Objetivo:** decidir, para cada oportunidad, si va de inmediato, al resumen, solo al tablero o no se avisa.
- **Capacidad:** `avisos-telegram`. **Escenarios:** C4 (se avisa / solo tablero), C5, C6 (agrupación por cadena).
- **Alcance:** `src/oip/avisos/__init__.py`, `decision.py`.
- **Fuera de alcance:** la ventana (T55), mensajes (T56), base y envío.
- **Construye (design.md):** CMP-49 (§6).
- **Comportamientos esperados:** la tabla de §6 en su orden, una prueba por fila. C5: B1 avisada a las 10:00 con $29; a las 14:00 igual → `REPETIDO`; a las 16:00 con $27 (6.9%) → `INMEDIATO`; con $27.56 (4.97%) → `REPETIDO`; a las 10:00 del día siguiente (24 h) → `INMEDIATO`; mismo precio con nivel más alto → `INMEDIATO`. C6: la sierra en Chula Vista (`garita_km` 12) y National City (`garita_km` 18), ambas `IR` → una sola decisión `INMEDIATO` con las dos sucursales en ese orden y su confianza. C4: oportunidad Lejos con viaje `IR` ($180) → `INMEDIATO`; con `EN_ESPERA` ($100) → `EN_ESPERA` (solo tablero). Recomendable → `RESUMEN`; Vigilar → `SOLO_TABLERO`; envío con `out_of_stock` → `NO_AVISA_DISPONIBILIDAD`; reevaluación con `no_longer_recommended` y aviso anterior entregado → `YA_NO_RECOMENDADO`; sin aviso anterior → `SOLO_TABLERO`.
- **Guía de implementación:** entrada `OportunidadParaAviso` (evaluación vigente con `alert_level`, `chosen_channel`, canales, `purchase_mode`, estado de disponibilidad, precio, producto, cadena, `no_longer_recommended`, estado de viaje) y `AvisoPrevio` (último aviso entregado de la clave: instante, nivel, precio). El tipo de aviso por nivel sale de `levels.thresholds.<NIVEL>.alert` (PAR-13), no del código. Orden de niveles de `oip.catalogos.Nivel`.
- **Pruebas que escribe:** `tests/test_t54_decision.py` con `scenario("C4")`, `scenario("C5")`, `scenario("C6")`.
- **Depende de:** T50, T51. **Estimación:** 7 h.
- **DoD:** común.

- [x] 54.1 Escribir `decision.py` y verificar cada fila de la tabla, C4, C5 y C6

## 55. T55 — Ventana de agrupación y reintentos

- **Objetivo:** la máquina de estados de S-29 y S-32, exacta al minuto.
- **Capacidad:** `avisos-telegram`. **Escenarios:** C7 (ventana), C11 (reintentos), C15, C15 (b), C15 (c), C15 (d).
- **Alcance:** `src/oip/avisos/ventana.py`.
- **Fuera de alcance:** base, envío, el resumen de B4 de C7 (lo cubre T59).
- **Construye (design.md):** CMP-50 (§7), RNF-2.
- **Comportamientos esperados:** cada línea de "Entonces" de C7, C11 y C15 a (d) como una aserción con su instante: por ejemplo en C7 `cuenta(11:01) == 10`, `cuenta(11:02) == 9` y el agrupado con O11 y O12 sale a las 11:02; en C15 `cuenta(10:00) == 10` antes de cualquier envío; en C15 (c) `cuenta(11:05) == 2` y `cuenta(11:07) == 1`; en C11 los intentos a 10:00, 10:01, 10:05 y 10:15 y `no_entregado_en == 10:15`. La variante "si el agrupado no contara" de C7 y "con la regla anterior" de C15 se prueban con una ventana de prueba que no cuenta agrupados o no aparta lugares, para mostrar que el resultado cambia. `proximo_evento` devuelve exactamente 11:02 en C7 y 10:17 en C15 (b).
- **Guía de implementación:** `Ventana` es un dataclass congelado con tuplas; cada operación devuelve una ventana nueva. Un "simulador" de prueba (`tests/avisos_simulador.py`) recorre eventos en orden de tiempo con un guion de entregas: individual entregado a decisión + 2 min, agrupado al liberarse, fallas según el escenario. Límite exclusivo: `entregado_en > t − ventana`.
- **Pruebas que escribe:** `tests/test_t55_ventana.py` con `scenario("C7")`, `scenario("C11")`, `scenario("C15")`, `scenario("C15 (b)")`, `scenario("C15 (c)")`, `scenario("C15 (d)")`.
- **Depende de:** T49. **Estimación:** 8 h.
- **DoD:** común.

- [x] 55.1 Escribir `ventana.py` y el simulador y verificar C7 y C11
- [x] 55.2 Verificar C15 y sus variantes (b), (c) y (d), y las dos reglas alternativas

## 56. T56 — Mensajes de Telegram

- **Objetivo:** el texto exacto de cada mensaje, con el formato de la guía §10.
- **Capacidad:** `avisos-telegram`. **Escenarios:** C6 (cuerpo con las dos sucursales).
- **Alcance:** `src/oip/avisos/mensajes.py`.
- **Fuera de alcance:** enviar (T58), botones (T63).
- **Construye (design.md):** CMP-51 (§8).
- **Comportamientos esperados:** aviso inmediato de B1 con el texto de §8 (nivel, canal, producto, sucursales ordenadas con zona, confianza y antigüedad, viaje, mejor ganancia y mejor nivel por separado, "Revisar retiros antes de comprar", enlace); agrupado con encabezado `⚡ N oportunidades en la última hora`; resumen con recomendables por rendimiento mensual, "Ya no recomendado" y "Registra la distancia de …"; aviso de tienda; prefijo 🧪 en modo desarrollo. Todo texto variable pasa por `html.escape` (prueba con `<script>` en la marca). Ningún mensaje contiene `chat_id`, token ni URL de comercio fuera de un `href`. Montos con `formatear_monto`.
- **Guía de implementación:** funciones puras que reciben modelos ya armados y devuelven `str`. Etiquetas desde `oip.lectura.textos`, momentos desde `oip.lectura.formato.Momento`. Pruebas con texto esperado completo (comparación exacta).
- **Pruebas que escribe:** `tests/test_t56_mensajes.py` con `scenario("C6")`.
- **Depende de:** T54. **Estimación:** 6 h.
- **DoD:** común.

- [x] 56.1 Escribir `mensajes.py` y verificar cada tipo de mensaje con su texto exacto

## 57. T57 — Tablas de avisos y viajes y su repositorio

- **Objetivo:** guardar decisiones, avisos, intentos, viajes, re-consultas y avisos de tienda, igual en memoria y en PostgreSQL.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio.
- **Alcance:** `migrations/versions/0007_avisos_y_viajes.py`; `src/oip/persistencia/avisos/` (`__init__.py`, `tablas.py`, `protocolo.py`, `memoria.py`, `postgres.py`).
- **Fuera de alcance:** el servicio (T59), la lectura del tablero (T60).
- **Construye (design.md):** MIG-0007, CMP-53, CTR-17, CTR-18, CTR-21 (§10).
- **Comportamientos esperados:** MIG-0007 sube y baja limpia; crea TAB-13 a TAB-19 con sus `CHECK` e índices; crea el rol `oip_avisos` con los permisos de CTR-21 y da `SELECT` de esas tablas a `oip_lector`. `oip_avisos` no puede escribir en TAB-01 a TAB-12 ni leer `client_request`. `RepositorioAvisos` en memoria y en PostgreSQL pasa la misma batería; `ventana(ahora)` reconstruye la `Ventana` de T55 desde las tablas.
- **Guía de implementación:** sigue el estilo de MIG-0006 (`current_database()` en un bloque `DO`; contraseña desde el secreto, nunca en la migración). Metadatos separados de `oip.persistencia.tablas` (otro `MetaData`) para no cambiar los de B. `traducir_error` en cada error de la base.
- **Pruebas que escribe:** `tests/test_avisos_repositorio.py` (memoria y `integracion`); casos en `tests/test_migraciones_integracion.py` (subida, bajada, permisos de los dos roles).
- **Depende de:** T55; MIG-0006 en `main` (T45). **Estimación:** 8 h.
- **DoD:** común; revisión independiente (seguridad: roles).

- [x] 57.1 Escribir MIG-0007 y verificar subida, bajada y permisos (integración)
- [x] 57.2 Escribir el repositorio en memoria y en PostgreSQL y verificar la batería

## 58. T58 — Cliente de Telegram y gate de egress

- **Objetivo:** una sola puerta de red, hacia Telegram, revisable y sin dependencias nuevas.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio.
- **Alcance:** `src/oip/avisos/telegram.py`; `scripts/check-egress.sh`; `tests/test_t01_tester.py` solo si hace falta una aclaración (sin dependencias nuevas).
- **Fuera de alcance:** el bot (T62).
- **Construye (design.md):** CMP-52 (§9), §16 "Egress" y "Token", RNF-1, RNF-5.
- **Comportamientos esperados:** `EmisorTelegram.enviar` arma el `POST` a `https://api.telegram.org/bot<token>/sendMessage` con el JSON de §9 (se prueba con un `urlopen` sustituido, sin red); `ok: true` → entregado; excepción, tiempo agotado, HTTP 429, 5xx u `ok: false` → falla con su código corto. El token no aparece en `repr`, en el mensaje de ninguna excepción ni en los logs (prueba con `caplog`). Leer el token de un archivo inexistente o vacío falla con un mensaje sin la ruta del secreto completo. `EmisorFalso` sigue un guion. El gate falla con un `import urllib.request` en cualquier otro archivo de `src/` y con otro host en `telegram.py` (pruebas con un árbol temporal).
- **Guía de implementación:** `urllib.request.Request` con `data=json.dumps(...).encode()`, cabecera `Content-Type: application/json`, `urlopen(..., timeout=10, context=ssl.create_default_context())`. El reloj se inyecta para el instante de entrega. Ninguna dependencia nueva en `pyproject.toml`.
- **Pruebas que escribe:** `tests/test_t58_telegram.py`, `tests/test_t58_egress.py`.
- **Depende de:** T49. **Estimación:** 5 h.
- **DoD:** común; revisión independiente (seguridad).

- [x] 58.1 Escribir `telegram.py` con `EmisorFalso` y verificar envío, fallas y que el token no se filtra
- [x] 58.2 Ampliar `check-egress.sh` y verificar sus pruebas

## 59. T59 — Servicio `oip-avisos`

- **Objetivo:** que un proceso haga todo el ciclo: viajes, decisiones, envíos, reintentos, agrupados, resumen y avisos de tienda.
- **Capacidad:** `avisos-telegram`, `viajes-y-llamada`. **Escenarios:** C1 (de punta a punta), C7 (resumen de B4), C14 (a) (mensaje enviado).
- **Alcance:** `src/oip/avisos/servicio.py`; `src/oip/cli.py` (`oip avisos correr`, `oip avisos tick --ahora`, `oip avisos prueba`, `oip viaje reconsultar --tienda`).
- **Fuera de alcance:** el tablero (T60), el despliegue (T61), el bot (T62).
- **Construye (design.md):** CMP-54 (§2, §3), CTR-20, CTR-22.
- **Comportamientos esperados:** con `RepositorioMemoria`, `RepositorioAvisos` en memoria, reloj falso y `EmisorFalso`: C1 (B1 en una tienda Zona 1 de 50 km y 1 h, confianza Alta) → un viaje `IR` de $79.19 sin llamada y un aviso inmediato entregado en el primer `tick`; con confianza Media → el aviso dice "Llamar a la tienda". C11 de punta a punta: Telegram falla siempre → intentos a +0, +1, +5 y +15 min y el aviso queda no entregado. C7: B4 sale en el resumen de las 18:00 (hora de Tijuana) y no cuenta en la ventana; el resumen no se repite si se corre otro `tick` a las 18:00:30. C14 (a): la segunda visita `different_price` → un mensaje de tienda enviado una vez. Reinicio: un servicio nuevo sobre los mismos repositorios a mitad de los reintentos sigue con el siguiente intento. `OIP_AVISOS_DESDE` excluye evaluaciones anteriores. `chat_id` 0 o configuración "1" → `oip avisos correr` termina con un mensaje claro y código 2. `oip viaje reconsultar` con `ReConsultaSinParteA` guarda la falla y el siguiente `tick` marca "no se pudo confirmar".
- **Guía de implementación:** `Servicio(repositorio_b, repositorio_avisos, configuracion, emisor, reconsulta, zona)`; `tick(ahora)` con los seis pasos de §2, cada uno en su propia función y transacción. `correr(reloj, pausa)` atrapa y registra los errores de un `tick` (sin datos) y sigue. Nada de reglas aquí: todo sale de `viajes`, `registros` y `avisos`.
- **Pruebas que escribe:** `tests/test_t59_servicio.py` con `scenario("C1")`, `scenario("C7")`, `scenario("C11")`, `scenario("C14 (a)")`; pruebas de la CLI con `capsys`.
- **Depende de:** T52, T53, T54, T55, T56, T57, T58. **Estimación:** 8 h.
- **DoD:** común.

- [x] 59.1 Escribir `servicio.py` y verificar C1, C11 y el reinicio
- [x] 59.2 Agregar el resumen, los avisos de tienda y la CLI y verificar C7 (B4), C14 (a) y los errores de arranque

## 60. T60 — Viajes y avisos en el tablero

- **Objetivo:** que el tablero muestre lo que produce este cambio.
- **Capacidad:** `avisos-telegram`, `viajes-y-llamada`. **Escenarios:** C11 (visible en el tablero), C14 (b) (pide registrar la distancia), C15 (d) (R11 y R12 en el tablero).
- **Alcance:** `src/oip/lectura/` (modelos, puerto, columnas); `src/oip/persistencia/lectura/` (los dos adaptadores); `src/oip/web/api.py`, vistas y plantillas.
- **Fuera de alcance:** escribir desde la web.
- **Construye (design.md):** CMP-56, CTR-19.
- **Comportamientos esperados:** `GET /api/v1/viajes` lista los viajes `IR` (tiendas, zona, km, horas, costo, ganancia, llamar, "no se pudo confirmar") y las oportunidades `EN_ESPERA` con su "espera hasta"; `GET /api/v1/avisos?estado=no_entregado` lista los no entregados con sus oportunidades; `GET /api/v1/tiendas/avisos` lista precios distintos y "sin distancia". En pantalla: bloques "En espera" y "Aviso no entregado" en Oportunidades, pantalla Viajes y pantalla Tiendas, con la guía de estilo. Las filas de evaluación muestran su estado de viaje y de aviso. El CSV de Oportunidades agrega las columnas de viaje y aviso. Todo sigue de solo lectura, con sesión o token.
- **Guía de implementación:** sigue el patrón de T42 a T44 (mismos filtros, misma paginación, mismas pruebas de contrato). Los datos de prueba de la lectura agregan un viaje, una espera, un aviso no entregado y una tienda sin distancia.
- **Pruebas que escribe:** casos en `tests/test_lectura_contrato.py`; `tests/test_t60_vistas.py` con `scenario("C11")`, `scenario("C14 (b)")`, `scenario("C15 (d)")`.
- **Depende de:** T57, T59; T43 y T44 del primer cambio. **Estimación:** 8 h.
- **DoD:** común.

- [x] 60.1 Agregar viajes, avisos y tiendas a la lectura y a la API y verificar la batería de contrato
- [x] 60.2 Agregar los bloques y las pantallas y verificar C11, C14 (b) y C15 (d) en pantalla

## 61. T61 — `oip-avisos` en el servidor

- **Objetivo:** el servicio corriendo en Rocky, con su secreto, su rol y su única salida a Telegram.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio (prueba de host).
- **Alcance:** `deploy/quadlet/oip-avisos.container`; `docs/operacion/runbook.md` (sección nueva); pruebas estáticas de `deploy/`.
- **Fuera de alcance:** el bot.
- **Construye (design.md):** CMP-58, Migration Plan.
- **Comportamientos esperados:** Quadlet con la imagen del Core, red `oip-core`, secretos `oip_telegram_token` y `oip_avisos_password`, variables de CTR-20 y `Restart=on-failure`; sin puertos publicados. Runbook: crear el secreto del token por tubería (sin que aparezca en pantalla ni historial), cargar `chat_id` y sucursales en la configuración, aplicar MIG-0007, regla de firewall de salida solo a `api.telegram.org:443`, arrancar con `OIP_AVISOS_DESDE`, `oip avisos prueba` (Jesús recibe 🧪) y cómo apagarlo. Bloques que empiezan con `cd ~/oip-pruebas`; sin la plantilla `{{.HostIp}}`.
- **Guía de implementación:** sigue `deploy/quadlet/oip-db.container` y la sección de `oip-web` del runbook (T45). Las pruebas estáticas leen el archivo Quadlet y el runbook (sin podman).
- **Pruebas que escribe:** `tests/test_t61_despliegue.py`.
- **Depende de:** T59. **Estimación:** 6 h.
- **DoD:** común; revisión independiente (seguridad); evidencia del primer aviso real en el PR (Jesús).

- [x] 61.1 Escribir el Quadlet y el runbook y verificar sus pruebas estáticas
- [x] 61.2 Instalar en el servidor y recibir el aviso de prueba, con la evidencia en el PR (Jesús). Hecho 2026-12-16 (🧪 y 🛑 IDENTIDAD entregados; config 2026-12-16.2)

## 62. T62 — Bot: sondeo largo y filtro de chat (DEC-343)

- **Objetivo:** que el bot reciba los mensajes de Jesús sin abrir puertos, ignore los demás y lo registre todo.
- **Capacidad:** cimientos. **Escenarios:** ninguno propio (RNF-6).
- **Alcance:** `src/oip/avisos/bot.py`; `src/oip/avisos/telegram.py` (`recibir`); `migrations/versions/0008_bitacora_bot.py`; `src/oip/persistencia/avisos/` (bitácora); `src/oip/cli.py` (`oip bot correr`); Quadlet `oip-bot.container` y runbook.
- **Fuera de alcance:** las acciones de los botones (T63).
- **Construye (design.md):** CMP-57 (recepción), MIG-0008, TAB-20, §16 "Bot".
- **Comportamientos esperados:** `getUpdates` con `offset` y `timeout` 50; un mensaje del `chat_id` permitido se registra como `allowed=True`; uno de otro chat se ignora y se registra `allowed=False` sin texto ni `chat_id`; el `offset` avanza aunque el mensaje se ignore; una falla de red espera y reintenta sin perder actualizaciones. Ninguna prueba abre la red.
- **Guía de implementación:** `Bot(emisor, repositorio, configuracion)` con `procesar(actualizaciones)` puro sobre el repositorio y `correr(reloj)` que llama a `recibir`. MIG-0008 da `INSERT` en TAB-20 y en `store_visit` al rol `oip_avisos`.
- **Pruebas que escribe:** `tests/test_t62_bot.py`; casos de MIG-0008 en las pruebas de migraciones.
- **Depende de:** T58, T61. **Estimación:** 6 h.
- **DoD:** común; revisión independiente (seguridad).

- [x] 62.1 Escribir MIG-0008 y la recepción con filtro y verificar sus pruebas
- [x] 62.2 Agregar `oip bot correr`, el Quadlet y el runbook y verificar sus pruebas estáticas

## 63. T63 — Botones: registrar visita, confirmar llamada y re-consultar (DEC-343)

- **Objetivo:** que desde el aviso Jesús registre lo que pasó en la tienda y pida la re-consulta.
- **Capacidad:** `registros-de-jesus`, `viajes-y-llamada`. **Escenarios:** C9 y C8 (por el botón).
- **Alcance:** `src/oip/avisos/bot.py`; `src/oip/avisos/mensajes.py` (teclado en línea); `src/oip/avisos/servicio.py` (adjuntar teclado a los avisos de tienda física y recoger en tienda).
- **Fuera de alcance:** nuevas capturas o cambios al contrato.
- **Construye (design.md):** CMP-57 (acciones), guía §10.2 "Botones".
- **Comportamientos esperados:** el aviso de tienda física lleva los botones "Re-consultar tienda" y "Registrar visita" (que abre encontrado / no encontrado / precio distinto / confirmado por llamada). Cada botón guarda una captura `store_visit` con `origen = "telegram"`, la tienda, la evaluación y la hora del reloj, igual que una captura por archivo (mismo validador). Con las visitas de C9 por botones, la confianza da lo mismo que por archivo. "Re-consultar" llama al puerto (sin parte A: "no se pudo confirmar") y responde en el chat. Un `callback_data` alterado o de otro chat se ignora y se registra.
- **Guía de implementación:** `callback_data` corto y firmado con HMAC-SHA256 (clave derivada del token, FIPS) para que no se pueda fabricar; máximo 64 bytes. Respuesta con `answerCallbackQuery` y un mensaje corto de confirmación.
- **Pruebas que escribe:** `tests/test_t63_botones.py` con `scenario("C8")` y `scenario("C9")`.
- **Depende de:** T62, T51. **Estimación:** 7 h.
- **DoD:** común; revisión independiente (seguridad).

- [x] 63.1 Agregar los botones a los avisos y verificar el teclado y la firma
- [x] 63.2 Procesar cada botón como captura o re-consulta y verificar C8 y C9 por el bot

## Matriz de cobertura

| Escenario | Capacidad | Requisito | Tarea que lo completa (y otras que lo prueban) | RN |
|---|---|---|---|---|
| C1 | viajes-y-llamada | Recomendación de viaje, llamada y re-consulta antes de salir | T59 (T50, T51) | RN-007 v2, RN-008 v2, RN-009 v2 |
| C2 | viajes-y-llamada | Recomendación de viaje, llamada y re-consulta antes de salir | T51 (T50) | RN-007 v2, RN-008 v2 |
| C3 | viajes-y-llamada | Recomendación de viaje, llamada y re-consulta antes de salir | T50 | RN-008 v2, RN-009 v2 |
| C4 | viajes-y-llamada | Recomendación de viaje, llamada y re-consulta antes de salir | T54 (T50) | RN-008 v2 |
| C5 | avisos-telegram | Avisos inmediatos, resumen, agrupación y reintentos | T54 | RN-009 v2 |
| C6 | avisos-telegram | Avisos inmediatos, resumen, agrupación y reintentos | T56 (T54) | RN-009 v2 |
| C7 | avisos-telegram | Avisos inmediatos, resumen, agrupación y reintentos | T59 (T55) | RN-009 v2; S-29 |
| C8 | viajes-y-llamada | Recomendación de viaje, llamada y re-consulta antes de salir | T51 (T63) | RN-007 v2, RN-010 v2 |
| C9 | registros-de-jesus | Historial de tiendas y resultados reales | T51 (T63) | RN-007 v2; S-15 |
| C10 | registros-de-jesus | Historial de tiendas y resultados reales | T53 (T52) | RN-005 v2, RN-017 v1, RN-018 v1; S-26 |
| C11 | avisos-telegram | Avisos inmediatos, resumen, agrupación y reintentos | T60 (T55, T59) | RN-009 v2; S-32 |
| C14 (a) | registros-de-jesus | Historial de tiendas y resultados reales | T59 (T51, T53) | RN-007 v2 |
| C14 (b) | viajes-y-llamada | Recomendación de viaje, llamada y re-consulta antes de salir | T60 (T50) | RN-008 v2 |
| C15 | avisos-telegram | Avisos inmediatos, resumen, agrupación y reintentos | T55 | RN-009 v2; S-29 |
| C15 (b) | avisos-telegram | Avisos inmediatos, resumen, agrupación y reintentos | T55 | RN-009 v2; S-29, S-32 |
| C15 (c) | avisos-telegram | Avisos inmediatos, resumen, agrupación y reintentos | T55 | RN-009 v2; S-29, S-32 |
| C15 (d) | avisos-telegram | Avisos inmediatos, resumen, agrupación y reintentos | T60 (T55) | RN-009 v2; S-29, S-32 |

**RNF:** RNF-1 → T58, T61; RNF-2 → T55, T59; RNF-3 → T49; RNF-4 → T52; RNF-5 → T58, T61; RNF-6 → T62, T63; RNF-7 → T56; RNF-8 → T50; RNF-9 → todas; RNF-10 → T61.
