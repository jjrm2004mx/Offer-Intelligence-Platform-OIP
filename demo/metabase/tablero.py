"""Arma el tablero "OIP – DEMO (datos de muestra)" en Metabase (Inc. 1, issue #71).

Corre dentro de la imagen del Core, en la red oip-core (lo lanza ``demo/inc1.sh tablero``):

- Configura Metabase la primera vez (usuario administrador) o entra con ese usuario.
- Da de alta la base ``oip_demo`` con el rol de **solo lectura** ``oip_demo_lector``, limitada al
  esquema ``reporting`` (DEC-180).
- Vuelve a crear las preguntas y el tablero (idempotente: archiva los anteriores de su
  colección) y crea el enlace público del tablero.
- El enlace impreso usa ``MB_PUERTO`` (3100 si no viene), el puerto que publica Metabase en
  127.0.0.1 del servidor; ``demo/inc1.sh tablero`` se lo pasa al contenedor.

Las contraseñas llegan como podman secrets montados en ``/run/secrets`` y nunca se imprimen
(RNF-8). Solo habla con Metabase por la red interna: ninguna llamada sale a internet.
"""

from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

METABASE = "http://oip-demo-metabase:3000"
PUERTO = os.environ.get("MB_PUERTO", "3100")
ADMIN = "admin@oip-demo.local"
NOMBRE_BASE = "OIP demo (solo lectura)"
COLECCION = "OIP – DEMO"
TABLERO = "OIP – DEMO (datos de muestra)"
DESCRIPCION = (
    "Datos SINTÉTICOS de muestra (Inc. 1): el motor de evaluación de OIP con 25 renglones "
    "inventados. No son ofertas reales."
)

PREGUNTAS: list[dict[str, Any]] = [
    {
        "name": "1. Embudo: de los datos a las oportunidades",
        "sql": 'SELECT "Paso", "Cantidad" FROM reporting.embudo ORDER BY "Orden"',
        "display": "row",
        "visualization_settings": {
            "graph.dimensions": ["Paso"],
            "graph.metrics": ["Cantidad"],
            "graph.show_values": True,
        },
        "posicion": {"row": 0, "col": 0, "size_x": 9, "size_y": 6},
    },
    {
        "name": "2. Oportunidades abiertas",
        "sql": (
            'SELECT * FROM reporting.oportunidades ORDER BY "Descuento real (%)" DESC, "Producto"'
        ),
        "display": "table",
        "visualization_settings": {},
        "posicion": {"row": 0, "col": 9, "size_x": 15, "size_y": 6},
    },
    {
        "name": "3. Todas las evaluaciones del motor",
        "sql": (
            "SELECT * FROM reporting.evaluaciones "
            "ORDER BY CASE \"Resultado\" WHEN 'Oportunidad' THEN 1 WHEN 'Descartada' THEN 2 "
            "WHEN 'Revisión manual' THEN 3 ELSE 4 END, \"Producto\""
        ),
        "display": "table",
        "visualization_settings": {},
        "posicion": {"row": 6, "col": 0, "size_x": 24, "size_y": 8},
    },
    {
        "name": "4. Renglones rechazados en la carga",
        "sql": 'SELECT * FROM reporting.rechazos_de_carga ORDER BY "Archivo", "Renglón"',
        "display": "table",
        "visualization_settings": {},
        "posicion": {"row": 14, "col": 0, "size_x": 24, "size_y": 5},
    },
]


def _secreto(nombre: str) -> str:
    return Path("/run/secrets", nombre).read_text(encoding="utf-8").strip()


class Metabase:
    def __init__(self) -> None:
        self.sesion: str | None = None

    def llamar(self, metodo: str, ruta: str, cuerpo: Any = None) -> Any:
        datos = None if cuerpo is None else json.dumps(cuerpo).encode("utf-8")
        pedido = urllib.request.Request(METABASE + ruta, data=datos, method=metodo)  # noqa: S310
        pedido.add_header("Content-Type", "application/json")
        if self.sesion:
            pedido.add_header("X-Metabase-Session", self.sesion)
        try:
            with urllib.request.urlopen(pedido, timeout=120) as respuesta:  # noqa: S310
                texto = respuesta.read().decode("utf-8")
        except urllib.error.HTTPError as error:
            # Solo el código y la ruta: la respuesta podría repetir datos del pedido.
            raise SystemExit(f"Metabase respondió {error.code} en {metodo} {ruta}") from None
        return json.loads(texto) if texto.strip() else None


def _esperar(mb: Metabase) -> None:
    for _ in range(90):
        try:
            if (mb.llamar("GET", "/api/health") or {}).get("status") == "ok":
                return
        except (urllib.error.URLError, OSError, SystemExit):
            pass
        time.sleep(5)
    raise SystemExit("Metabase no respondió en 7.5 minutos")


def _entrar(mb: Metabase) -> None:
    clave = _secreto("oip_demo_mb_admin_password")
    propiedades = mb.llamar("GET", "/api/session/properties")
    if not propiedades.get("has-user-setup"):
        respuesta = mb.llamar(
            "POST",
            "/api/setup",
            {
                "token": propiedades["setup-token"],
                "user": {
                    "first_name": "Admin",
                    "last_name": "OIP demo",
                    "email": ADMIN,
                    "password": clave,
                    "site_name": "OIP demo",
                },
                "prefs": {"site_name": "OIP demo", "site_locale": "es", "allow_tracking": False},
            },
        )
        print("Metabase configurado por primera vez.")
    else:
        respuesta = mb.llamar("POST", "/api/session", {"username": ADMIN, "password": clave})
    mb.sesion = respuesta["id"]


def _lista(respuesta: Any) -> list[dict[str, Any]]:
    return respuesta["data"] if isinstance(respuesta, dict) else respuesta


def _base(mb: Metabase) -> int:
    detalles = {
        "host": "oip-db",
        "port": 5432,
        "dbname": "oip_demo",
        "user": "oip_demo_lector",
        "password": _secreto("oip_demo_lector_password"),
        "ssl": False,
        "schema-filters-type": "inclusion",
        "schema-filters-patterns": "reporting",
    }
    for base in _lista(mb.llamar("GET", "/api/database")):
        if base["name"] == NOMBRE_BASE:
            mb.llamar("PUT", f"/api/database/{base['id']}", {"details": detalles})
            return base["id"]
    base = mb.llamar(
        "POST",
        "/api/database",
        {"engine": "postgres", "name": NOMBRE_BASE, "details": detalles, "is_full_sync": True},
    )
    return base["id"]


def _coleccion(mb: Metabase) -> int:
    for coleccion in _lista(mb.llamar("GET", "/api/collection")):
        if coleccion.get("name") == COLECCION and not coleccion.get("archived"):
            # Idempotente: archiva lo que dejó una corrida anterior.
            items = mb.llamar("GET", f"/api/collection/{coleccion['id']}/items")
            for item in _lista(items):
                if item["model"] in ("card", "dashboard"):
                    mb.llamar("PUT", f"/api/{item['model']}/{item['id']}", {"archived": True})
            return coleccion["id"]
    return mb.llamar("POST", "/api/collection", {"name": COLECCION, "color": "#509EE3"})["id"]


def main() -> int:
    mb = Metabase()
    _esperar(mb)
    _entrar(mb)
    mb.llamar("PUT", "/api/setting/report-timezone", {"value": "America/Tijuana"})
    mb.llamar("PUT", "/api/setting/enable-public-sharing", {"value": True})
    id_base = _base(mb)
    id_coleccion = _coleccion(mb)

    tarjetas = []
    for pregunta in PREGUNTAS:
        tarjeta = mb.llamar(
            "POST",
            "/api/card",
            {
                "name": pregunta["name"],
                "collection_id": id_coleccion,
                "display": pregunta["display"],
                "visualization_settings": pregunta["visualization_settings"],
                # MBQL 5: desde la v0.57 el formato antiguo ("type": "native") pierde la base
                # al crear una pregunta nativa.
                "dataset_query": {
                    "lib/type": "mbql/query",
                    "database": id_base,
                    "stages": [
                        {
                            "lib/type": "mbql.stage/native",
                            "native": pregunta["sql"],
                            "template-tags": {},
                        }
                    ],
                },
                "type": "question",
            },
        )
        tarjetas.append(
            {
                "id": -len(tarjetas) - 1,
                "card_id": tarjeta["id"],
                "parameter_mappings": [],
                "visualization_settings": {},
                **pregunta["posicion"],
            }
        )

    tablero = mb.llamar(
        "POST",
        "/api/dashboard",
        {"name": TABLERO, "description": DESCRIPCION, "collection_id": id_coleccion},
    )
    mb.llamar("PUT", f"/api/dashboard/{tablero['id']}", {"dashcards": tarjetas})
    enlace = mb.llamar("POST", f"/api/dashboard/{tablero['id']}/public_link")
    print(f"Tablero listo: http://localhost:{PUERTO}/public/dashboard/{enlace['uuid']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
