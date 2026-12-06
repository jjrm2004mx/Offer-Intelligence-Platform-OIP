# Spec Delta

## Purpose

Viajes de compra de la parte C de REQ-2026-0001 (§3.3 puntos 1 a 3): para las oportunidades de tienda física y de recoger en tienda, armar la ruta, calcular zona, costo y ganancia del viaje, recomendar ir, no ir o en espera, recomendar la llamada a la tienda y aplicar la re-consulta antes de salir.

## ADDED Requirements

### Requirement: Recomendación de viaje, llamada y re-consulta antes de salir
El sistema SHALL armar el viaje de compra para las oportunidades de **tienda física** o **recoger en tienda** con resultado `NIVEL_ASIGNADO` y confianza Alta o Media (RN-007 v2 §4.1; en recoger en tienda, "disponible confirmada" cuenta como Alta, §13 S-25), con un máximo de 4 tiendas por ruta (REQ §3.3 punto 1; RN-008 v2 §11: más de 4 tiendas se parte en dos viajes). La zona de cada tienda MUST salir de su distancia a la garita (RN-008 v2 §4.1: Zona 1 hasta 20 km, Zona 2 hasta 40 km, Lejos más de 40 km) y, en una ruta con tiendas de varias zonas, MUST mandar la zona más lejana. El costo del viaje MUST ser `km totales × costo por km + horas del viaje × valor de la hora + costos fijos`, con `horas del viaje = horas de manejo (ida y vuelta) + espera en la garita + 0.5 h por tienda` (RN-008 v2 §4.2). La ganancia del viaje MUST ser la suma de la ganancia total del **canal elegido** (RN-018 v1: margen ajustado por unidad × unidades recomendadas) de las oportunidades de la ruta menos el costo del viaje (RN-008 v2 §4.2; REQ §3.3 punto 1). La recomendación MUST ser **ir** si la ganancia del viaje alcanza el mínimo de su zona (Zona 1 $50, Zona 2 $75, Lejos $150); si no, la oportunidad MUST quedar **en espera** 2 días (1 en liquidación), **solo en el tablero y sin aviso** (§13 S-17), y salir de la ruta al vencer ese plazo (RN-008 v2 §11). El sistema MUST recomendar **llamar** a la tienda si la ganancia del viaje es de $100 o más, o de $50 o más con confianza Media; si la tienda confirma, la confianza MUST pasar a Alta por 2 h y la visita registrarse como "confirmado por llamada" (RN-007 v2 §4.1). Antes de salir MUST re-consultarse la disponibilidad sin caché (REQ §3.3 punto 3; RN-010 v2): con confianza Media se recalcula y se recomienda llamar; con Baja la oportunidad sale de la ruta y se recomienda no viajar; si la re-consulta falla se mantiene la confianza anterior con el aviso "no se pudo confirmar" (RN-007 v2 §11). Una tienda sin distancia a la garita registrada MUST NOT recibir recomendación de viaje y MUST pedirse que Jesús la registre (RN-008 v2 §11). Todos los valores (tarifas, espera en la garita, tiempo por tienda, límites y mínimos de zona, días en espera, umbrales de la llamada, duración de la confirmación) MUST ser configurables y versionados (REQ §6 "Viajes"). Montos con `Decimal` y `ROUND_HALF_UP` a centavos, una sola vez al final de cada fórmula (DEC-060, DEC-207).

#### Scenario: C1 — Vale el viaje y se avisa
- **GIVEN** B1 (Amazon, $134.19) con confianza Alta
- **AND** el viaje típico de una tienda de Zona 1 (RN-008 v2 §5: 50 km ida y vuelta, 1 h de manejo, 1.5 h de garita, 1 tienda, costo $55)
- **WHEN** se arma el viaje
- **THEN** la ganancia del viaje es 134.19 − 55 = **$79.19** ≥ $50 y se recomienda **ir**
- **AND** el aviso es **inmediato**
- **AND** no se recomienda llamar ($79.19 < $100)
- **AND** con confianza **Media** se recomienda llamar ($79.19 ≥ $50); si la tienda confirma, la confianza pasa a Alta por 2 h y la visita queda "confirmado por llamada"

#### Scenario: C2 — Ruta con dos oportunidades
- **GIVEN** B1 ($134.19) y B2 ($42.96, venta local) en la misma tienda de Zona 1 (costo del viaje $55)
- **WHEN** se arma el viaje
- **THEN** la ganancia del viaje es 134.19 + 42.96 − 55 = **$122.15**
- **AND** se recomienda ir y **llamar** (≥ $100)

#### Scenario: C3 — No paga el viaje: en espera
- **GIVEN** B10 (a) (venta local, $100.58, liquidación) en una tienda de Zona 1 (costo del viaje $55)
- **WHEN** se arma el viaje
- **THEN** la ganancia del viaje es 100.58 − 55 = **$45.58** < $50 y queda **en espera 1 día**, solo en el tablero, sin aviso
- **AND** B2 sola da 42.96 − 55 = **−$12.04** y queda en espera **2 días**

#### Scenario: C4 — Tienda lejana
- **GIVEN** una tienda en Los Ángeles: 400 km, 6 h de manejo, 1 tienda → costo del viaje **$200**
- **WHEN** se arma el viaje con oportunidades por $380 y, aparte, con oportunidades por $300
- **THEN** con $380 la ganancia es **$180** ≥ $150 y se avisa
- **AND** con $300 la ganancia es **$100** < $150 y queda solo en el tablero

#### Scenario: C8 — Re-consulta antes de salir
- **GIVEN** C1 (B1, confianza Alta, ganancia del viaje $79.19)
- **WHEN** la re-consulta (sin caché) da "existencia limitada" hace 0 h; o da un dato con confianza Baja; o falla
- **THEN** con "existencia limitada" la confianza es **Media**, se recalcula y se recomienda **llamar**
- **AND** con confianza **Baja** la oportunidad sale de la ruta y se recomienda **no viajar**
- **AND** si la re-consulta falla se mantiene la confianza anterior con el aviso **"no se pudo confirmar"**

#### Scenario: C14 (b) — Tienda nueva sin distancia
- **GIVEN** una oportunidad en una tienda sin distancia registrada
- **WHEN** se arma el viaje
- **THEN** no se recomienda el viaje
- **AND** se pide registrar la distancia
