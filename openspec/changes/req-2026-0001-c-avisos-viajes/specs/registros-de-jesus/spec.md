# Spec Delta

## Purpose

Registros de Jesús de la parte C de REQ-2026-0001 (§3.3 punto 6): visitas y llamadas que ajustan la confianza de cada tienda, el aviso por precios distintos y los resultados reales de compra y venta que levantan el tope de primera compra y recalibran la demanda local.

## ADDED Requirements

### Requirement: Historial de tiendas y resultados reales
El sistema SHALL usar las visitas que registra Jesús (encontrado, no encontrado, precio distinto, confirmado por llamada; capturas `store_visit` por archivo en el Inc. 1, REQ §3.2.6 y §6) para ajustar la confianza de cada tienda: con al menos 3 visitas registradas, si hubo 2 o más "no encontrado" entre las últimas 5, la confianza de esa tienda MUST bajar un nivel (Alta → Media, Media → Baja); la tienda MUST recuperar su nivel con 3 "encontrado" seguidos, y entonces las fallas anteriores MUST dejar de contar (RN-007 v2 §4.1; §13 S-15). Si Jesús no registra la visita, el historial MUST NOT cambiar (RN-007 v2 §11). Si 2 de las últimas 5 visitas a una tienda tienen precio distinto al de la página, el sistema MUST avisar a Jesús (RN-007 v2 §11; REQ §3.3 punto 6). El sistema SHALL usar los resultados reales de compra y venta (capturas `actual_result`, REQ §6): un producto que ya se vendió MUST dejar de tener el tope de primera compra (RN-005 v2 §4); con 5 o más ventas locales reales en una categoría, los días de venta por unidad de esa categoría MUST pasar a ser la mediana de esas ventas (RN-017 v1 §4) y la demanda local MUST tomar el nivel de §13 S-26 (≤ 10 días alta, > 10 y ≤ 21 media, > 21 baja); si Jesús vendió por un canal distinto del recomendado, MUST quedar registrado (RN-018 v1 §8). Los mínimos de visitas, fallas, aciertos, precios distintos y ventas para recalibrar MUST ser configurables y versionados (REQ §6). Cada evaluación MUST seguir siendo reproducible desde su registro (REQ §12): lo que usen el tope y la demanda recalibrada MUST quedar en la entrada guardada de la evaluación.

#### Scenario: C9 — Historial de la tienda
- **GIVEN** una tienda con visitas "no encontrado, no encontrado, encontrado, encontrado" y un dato "4 disponibles" hace 3 h
- **WHEN** se califica la confianza
- **THEN** 4 visitas y 2 fallas → baja de Alta a **Media**
- **AND** tras 3 "encontrado" seguidos recupera su nivel y las fallas anteriores dejan de contar (§13 S-15)

#### Scenario: C10 — Resultados reales
- **GIVEN** Jesús registra que vendió la sierra en Amazon, y 5 ventas locales de herramientas en 5, 8, 10, 12 y 20 días
- **WHEN** se evalúa de nuevo
- **THEN** el tope de primera compra de la sierra se levanta
- **AND** los días por unidad de herramientas pasan a **10** (mediana)
- **AND** si Jesús vendió por un canal distinto del recomendado, queda registrado

#### Scenario: C14 (a) — Precio distinto
- **GIVEN** una tienda con 2 visitas "precio distinto" entre las últimas 5
- **WHEN** se registra la segunda
- **THEN** se avisa a Jesús que esa tienda publica precios distintos
