# Proposal

- **Issue:** #2
- **Requerimiento:** REQ-2026-0001 v2.10 (inspección v12 del 2026-12-06, `APROBADO` → `CONTINUAR`, #3). La v2.10 solo cambia B3, B15, B29, §6 y §10 (particulares); la parte C es idéntica a la v2.9
- **Parte:** C — Viajes, avisos y tablero. **Segundo cambio de dos** (DEC-335): el primero (`req-2026-0001-c-tablero`, en `main`) trajo el tablero y la API de solo lectura; este trae los **viajes, la llamada y la re-consulta, los avisos por Telegram, los registros de Jesús** y los bloques del tablero que dependen de ellos.
- **Título:** Detectar, evaluar y avisar oportunidades de reventa y buscar artículos para clientes — parte C, avisos y viajes

## Why

La parte B ya dice qué oferta vale la pena y el tablero ya la muestra, pero nadie se entera a tiempo: "sin avisos, las ofertas fuertes se pierden en horas" (REQ §1). Además, en tienda física la oferta solo vale si el viaje paga: hay que sumar lo que deja cada tienda de la ruta, restar el viaje y decidir si ir, esperar o no ir (REQ §3.3 puntos 1 a 3; RN-008). Y lo que Jesús aprende en las tiendas y en las ventas reales (visitas, precios distintos, cuánto tardó en vender) tiene que corregir la confianza de cada tienda, el tope de primera compra y la demanda local (REQ §3.3 punto 6).

## What Changes

- **Viajes** (REQ §3.3 puntos 1 y 2; RN-008): ruta de hasta 4 tiendas, zona, costo y ganancia del viaje con el canal elegido; ir, no ir o en espera; mínimo por zona. Varias tiendas: km y horas de la más lejana más un extra por cada tienda adicional (DEC-344).
- **Llamada y re-consulta antes de salir** (REQ §3.3 punto 3; RN-007, RN-010): recomendación de llamar; confirmación por llamada (Alta por 2 h); la re-consulta se define como un puerto que conecta la parte A; mientras no exista, responde "no se pudo confirmar" (DEC-345).
- **Avisos por Telegram** (REQ §3.3 punto 4; RN-009 §4.3 y §4.4; S-29, S-32, S-33, S-16): inmediatos, resumen de las 8:00 y las 18:00, un aviso por cadena, sin repetir en 24 h, agrupación con ventana móvil y lugares apartados, reintentos y "aviso no entregado". Un servicio nuevo, `oip-avisos`, con la biblioteca estándar de Python y una sola salida, hacia Telegram (DEC-345).
- **Registros de Jesús** (REQ §3.3 punto 6): historial de cada tienda que ajusta su confianza; aviso por precios distintos; tope de primera compra levantado y demanda local recalibrada con los resultados reales (cambia el motor de la parte B sin romper la reproducibilidad); canal elegido distinto del recomendado. Las capturas siguen por archivo (ya las carga la parte B).
- **Tablero:** los bloques que el primer cambio dejó listos: "en espera", "aviso no entregado", viajes y avisos de tienda (REQ §3.3 punto 5).
- **Bot de Telegram con botones, como último hito** (DEC-343; REQ §10): registrar visita, confirmar llamada y re-consultar desde el aviso; sondeo largo, solo el `chat_id` de Jesús.

### Alcance

Copiado del REQ §2, sin ampliarlo, solo lo de este cambio.

**Incluye**
- **C:** viajes y rutas (RN-008), llamada y re-consulta antes de salir (RN-007, RN-010), avisos por Telegram y registro de visitas y de resultados reales; los bloques del tablero que dependen de ellos.
- Parámetros configurables sin cambiar código (§6, "Viajes" y "Avisos"). Todos los valores numéricos son **iniciales** (DEC-155).

**No incluye**
- La consulta real a la tienda de la re-consulta: es de la **parte A** (Worker y `oip-egress`, RN-010, DEC-173). Este cambio deja el puerto y su comportamiento cuando falla.
- "Ya no disponible" (RN-009 §11): sale de la pista de datos de la parte A.
- Las partes **A**, **B** (salvo el ajuste de C10 al motor, que el REQ pone en la parte C) y **D** del REQ.
- Cualquier consulta a comercios desde el Core (DEC-041, DEC-173).

### Reglas de negocio que aplican

Las versiones que cita el REQ v2.10 §4.

| RN | Versión | Uso en este cambio |
|---|---|---|
| RN-005 Rentabilidad ajustada, por canal | v2 | Ganancia total del canal elegido (suma del viaje); tope de primera compra levantado (C10) |
| RN-007 Confianza de la disponibilidad | v2 | Confianza del viaje; historial de la tienda; llamada; precios distintos (C1, C8, C9, C14 a) |
| RN-008 Costo de traslado | v2 | Zonas, costo y ganancia del viaje, en espera, tienda sin distancia (C1 a C4, C14 b) |
| RN-009 Niveles de oportunidad y avisos | v2 | Avisos por nivel, un aviso por cadena, no repetir, agrupación y reintentos (C5 a C7, C11, C15) |
| RN-010 Consulta responsable | v2 | Re-consulta antes de salir, sin caché (C8) |
| RN-017 Demanda local | v1 | Recalibración con 5 ventas reales (C10) |
| RN-018 Selección del mejor canal | v1 | Canal elegido para el viaje; canal distinto registrado (C10) |

**Supuestos del REQ que usa este cambio (§13):** S-15 (las fallas dejan de contar al recuperar), S-16 ("revisar retiros antes de comprar"), S-17 (mínimo por zona para avisar), S-25 ("disponible confirmada" = Alta en recoger en tienda), S-26 (niveles de demanda tras recalibrar), S-29 (agrupación), S-32 (reintentos) y S-33 (nivel del aviso, que prevalece sobre RN-018 §4 y RN-009 §3).

## Capabilities

Tres capacidades, **17 escenarios**: C1 a C11, C14 (a) y (b), C15 y C15 (b) a (d).

### New Capabilities

- `viajes-y-llamada`: ruta, zona, costo y ganancia del viaje; ir, no ir o en espera; llamada; re-consulta antes de salir; tienda sin distancia (C1, C2, C3, C4, C8, C14 b; 6 escenarios).
- `avisos-telegram`: avisos inmediatos y resumen, un aviso por cadena, no repetir, agrupación, reintentos y aviso no entregado (C5, C6, C7, C11, C15, C15 b, c, d; 8 escenarios).
- `registros-de-jesus`: historial de la tienda, precios distintos, resultados reales (C9, C10, C14 a; 3 escenarios).

### Modified Capabilities

Ninguna en `openspec/specs/` (está vacío: las partes B y C todavía no se archivan). El ajuste de C10 al motor de la parte B se describe en `design.md` y no cambia ningún escenario de B.

## Impact

- Código nuevo en el Core: `oip.viajes`, `oip.avisos` y `oip.registros` (puros), su persistencia, el servicio `oip-avisos` y bloques nuevos del tablero (los fija `design.md`).
- **Motor de la parte B:** el contexto de la evaluación recibe si el producto ya se vendió y los días de las ventas locales de su categoría; los guarda en la entrada de la evaluación (reproducible). Revisión independiente (dinero).
- Configuración: `schemaVersion` "2" con `trips`, `alerts` y `records`, y las sucursales con km y horas (`stores`, PAR-03).
- Base de datos: MIG-0007 (avisos, intentos, viajes, re-consultas, avisos de tienda; rol `oip_avisos`) y MIG-0008 (bitácora del bot, último hito).
- Sin dependencias nuevas de Python: Telegram con `urllib.request`, en un solo módulo (DEC-345). Una salida nueva aprobada en el firewall: `api.telegram.org` (arquitectura §9: Telegram es destino permitido).
- Despliegue: un contenedor más (`oip-avisos`) y un secreto (`oip_telegram_token`).
- No consulta comercios (DEC-082, DEC-173, DEC-194). Los datos de prueba son sintéticos.

## Requisitos no funcionales

Los de la parte C que aplican a este cambio (REQ §10 y §12).

| # | Requisito | Sección del REQ | Escenario |
|---|---|---|---|
| RNF-1 | **La IP de casa nunca consulta comercios** (DEC-041); el Core no tiene clientes HTTP hacia comercios; la única salida nueva es Telegram (gate estático `scripts/check-egress.sh` ampliado) | §10 | Sin escenario (gate estático) |
| RNF-2 | Avisos inmediatos: **primer intento en 5 min o menos** desde la evaluación, salvo los que se acumulan; reintentos según S-32 | §12 | C7, C11, C15 (c) |
| RNF-3 | Todos los parámetros de §6 ("Viajes", "Avisos") configurables sin desplegar código, con versión | §12 | Sin escenario |
| RNF-4 | **Reproducibilidad:** cada evaluación se recalcula desde su registro con el mismo resultado, también con el tope levantado y la demanda recalibrada | §12 | C10 |
| RNF-5 | Secretos (token de Telegram) como `podman secret`; nunca en el código, los logs ni los registros | §10 | Sin escenario |
| RNF-6 | **Bot:** solo el `chat_id` de Jesús; mensajes de otros chats se ignoran y se registran; sondeo largo, sin webhook ni puerto de entrada; cada acción queda registrada | §10 | Sin escenario (pruebas del bot) |
| RNF-7 | Datos personales (R-20): sin datos de clientes en los avisos; de un particular, solo la publicación; sin tokens ni IP en los mensajes | §10; guía §10.2 | Sin escenario |
| RNF-8 | Todo en **USD**; montos con `Decimal` y `ROUND_HALF_UP` una vez por fórmula (DEC-060, DEC-207) | §10 | C1 a C4 |
| RNF-9 | Pruebas automatizadas de todos los escenarios de este cambio | §12 | Todos |
| RNF-10 | Stack sin cambios: Python, PostgreSQL + TimescaleDB, Rocky Linux + Podman | §10 | Sin escenario |

## Riesgos

- **R-V1:** sin la parte A los datos llegan por archivo y envejecen: la confianza del viaje cae a Baja en horas y habrá pocos avisos de tienda física hasta que llegue la pista de datos. Es el comportamiento correcto de RN-007, no un defecto.
- **R-V2:** la aproximación de km de varias tiendas (DEC-344) puede sobrestimar o subestimar rutas reales; los dos valores se ajustan en la configuración.
- **R-V3:** el cambio al motor (C10) toca dinero: revisión independiente y las pruebas de la parte B deben seguir en verde.
- **R-V4:** si Telegram está caído más de 15 min, los avisos quedan "no entregado" y solo se ven en el tablero (S-32): es lo que pide el REQ.

## Preguntas

Ninguna abierta: las resolvieron DEC-343, DEC-344 y DEC-345 (2026-12-06). Siguen pendientes del experto, sin bloquear: DEC-295 (oferta en línea agotada; mientras, no se avisa, DEC-345 punto 1) y DEC-268 (antigüedad de "disponible confirmada").
