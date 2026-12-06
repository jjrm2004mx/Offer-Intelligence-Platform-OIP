# Spec Delta

## Purpose

API de solo lectura de la parte C de REQ-2026-0001 (§3.3 punto 7, §7; EXT-041, DEC-218) y acceso protegido del tablero y la API (REQ §10, arquitectura v2.2 §9.2): lo mismo que el tablero, con los mismos filtros, solo por la VPN del servidor de Jesús y con autenticación.

## ADDED Requirements

### Requirement: API de solo lectura y acceso protegido
El sistema SHALL ofrecer una API de solo lectura que dé lo mismo que el tablero, con los filtros del REQ §3.3 punto 5 (resultado, nivel, canal, comercio, calidad del precio, motivo y fechas), además del reporte de carga y las observaciones y capturas que ya guardó la parte B (REQ §7; DEC-218). La API MUST NOT escribir, recalcular ni consultar comercios (DEC-173, DEC-194). El tablero y la API MUST alcanzarse solo por la VPN del servidor de Jesús, sin exposición pública (REQ §10; arquitectura v2.2 §9.2). Desde la VPN, el tablero MUST pedir usuario y contraseña y la API un token; un acceso sin credenciales válidas MUST negarse y registrarse con fecha, hora, ruta y dirección de origen, sin guardar la credencial intentada (REQ §10). Las credenciales MUST guardarse como `podman secret` y nunca en el código, los logs ni las pruebas (REQ §10). Los datos personales siguen R-20: clientes solo por alias; de un particular, solo la publicación (REQ §10). C13 es prueba de host: la hace Jesús con el runbook y deja la evidencia en el PR (REQ §12; EXT-016, DEC-210).

#### Scenario: C13 (a) — Desde internet, fuera de la VPN
- **GIVEN** una consulta a la API de solo lectura o al tablero desde internet, fuera de la VPN
- **WHEN** llega la consulta
- **THEN** no hay respuesta: el servicio no está expuesto

#### Scenario: C13 (b) — Desde la VPN, sin credenciales
- **GIVEN** una consulta a la API de solo lectura o al tablero desde la VPN, sin credenciales válidas
- **WHEN** llega la consulta
- **THEN** el acceso se niega
- **AND** el acceso negado queda registrado

#### Scenario: C13 (c) — Desde la VPN, con credenciales válidas
- **GIVEN** una consulta a la API de solo lectura o al tablero desde la VPN, con credenciales válidas
- **WHEN** llega la consulta
- **THEN** responde
