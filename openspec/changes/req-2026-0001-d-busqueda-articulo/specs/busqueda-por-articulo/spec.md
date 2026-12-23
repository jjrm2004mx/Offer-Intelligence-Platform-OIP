# Spec Delta

## Purpose

De la solicitud de un cliente a los datos de la búsqueda, en la parte D de REQ-2026-0001 (§3.4 puntos 1, 2 y 6; RN-011 v2; RN-010 v3): disparo, antigüedad de 1 hora, prioridad del cliente, comercios que no se consultan, tiempo de respuesta y registro.

## ADDED Requirements

### Requirement: Búsqueda por cada solicitud capturada
Cada `client_request` que entra por el cargador de la parte B o por el tablero (DEC-364) SHALL crear una búsqueda con los 1 a 3 modelos o códigos, la cantidad, los estados aceptados (por defecto solo nuevo, de la configuración; RN-011 v2 §4.3; DEC-241, DEC-246) y la modalidad. Cada texto MUST tomarse como GTIN si tiene 8, 12, 13 o 14 dígitos con dígito verificador válido y, si no, como modelo (RN-013 v1; DEC-351 punto 5). Jesús MAY repetir una búsqueda con el CLI o desde el tablero; la repetición MUST crear una búsqueda nueva ligada a la misma solicitud. El cliente MUST identificarse solo por su alias, y el alias MUST NOT salir en logs ni en avisos (REQ §10; R-20).

#### Scenario: D8 (a) — Sin resultados
- **GIVEN** una solicitud cuyo modelo no tiene ningún comercio
- **WHEN** termina la búsqueda
- **THEN** el resultado dice "sin resultados, revisar el modelo"

### Requirement: Datos de 1 hora o menos con prioridad del cliente
La búsqueda SHALL usar solo datos de **1 hora o menos** (RN-011 v2 §4.2; RN-010 v3 §4.2): una observación más vieja MUST pedirse otra vez a la parte A como trabajo de cliente, que pasa antes que la búsqueda automatizada del mismo comercio, **con los mismos límites** (RN-010 v3 §4.3.1). En tiendas físicas MUST consultarse solo las de **Zonas 1 y 2**, como máximo **5 por comercio**, por cercanía a la garita (RN-011 v2 §4.6). Un comercio en pausa por bloqueo MUST NOT consultarse y MUST mostrarse "no consultado (en pausa)"; uno sin adquisición activa, "no consultado (sin adquisición)" (DEC-350); uno sin consultas restantes en el tope diario de la fase 1, "no consultado (tope diario)" (DEC-351 punto 10). Los demás comercios MUST consultarse.

#### Scenario: D7 — Comercio en pausa y prioridad
- **GIVEN** Walmart en pausa por bloqueo y la búsqueda automatizada recorriendo Target
- **WHEN** llega una solicitud de cliente
- **THEN** Walmart sale "no consultado (en pausa)"
- **AND** la consulta del cliente a Target entra antes que la siguiente consulta automatizada, con los mismos límites

### Requirement: Tiempo de respuesta y registro
La búsqueda SHALL tener una respuesta objetivo de **1 hora** desde la carga de la solicitud (REQ §12; RN-011 v2 §4, "Tiempo de respuesta"). Si a la hora no ha terminado, MUST avisar a Jesús y dejar disponible el resultado parcial; lo que llegue después MUST actualizar el resultado. Al terminar MUST avisar a Jesús con la recomendada. La solicitud, la búsqueda y sus opciones MUST quedar registradas y MUST poder consultarse y exportarse igual que las evaluaciones (REQ §3.4 punto 6; §7).

#### Scenario: D8 (b) — Más de 1 hora
- **GIVEN** una búsqueda que lleva más de 1 hora sin terminar
- **WHEN** se cumple la hora
- **THEN** se avisa a Jesús
- **AND** el resultado parcial queda disponible
