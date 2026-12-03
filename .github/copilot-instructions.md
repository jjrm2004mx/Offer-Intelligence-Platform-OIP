# Reglas para el agente en OIP

Se suman a las de `CLAUDE.md`. Si dos reglas chocan, gana la más estricta y se le avisa a Jesús.

## Nunca, sin que Jesús lo pida explícitamente
- Trabajar o hacer push en `main`. Todo va en una rama y entra por PR; Jesús hace el merge.
- Modificar `src/oip/evaluacion/`, `config/oip-config.yaml` o migraciones ya existentes.
- Tocar la base `oip`, su volumen `oip-db-datos`, el secreto `oip_db_password` o `~/oip/respaldos`.
  Los datos de prueba van en `oip_demo` u otra base de demo.
- Escribir contraseñas, tokens o llaves en archivos, commits, salidas o el chat.
- Ejecutar comandos en Rocky por SSH. Jesús los corre; tú le das los comandos.
- Comandos destructivos: `git reset --hard`, `git push --force`, `rm -rf`, `DROP`, `podman ... prune`.
- Consultar sitios de comercios desde este equipo o desde Rocky (solo desde el VPS).

## Siempre
- Antes de cada commit, corre las pruebas. Si falla algo del motor, detente y avisa;
  no modifiques pruebas existentes para que pasen.
- Commit y push al final de cada bloque de trabajo, con los trailers `Change: <id>` y
  `Refs: #N` (`CLAUDE.md` §3; el hook `.githooks/commit-msg` los exige).
- Lleva `ESTADO.md` en la carpeta del incremento: hecho, pendiente, paso actual.
- Si un cambio toca dinero, márgenes o seguridad, señálalo: lleva revisión independiente.
- Responde en español, con lenguaje claro.