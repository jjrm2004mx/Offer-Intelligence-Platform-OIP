"""Tablero de demostración para tomar capturas (T43). No entra en ``src/``.

Arma la app con ``ConsultasLecturaMemoria`` sobre los datos sintéticos de
``tests/lectura_datos_articulos`` (sin base ni red), zona ``America/Tijuana``, reloj fijo en
``lectura_datos.AL`` y la barra de aviso en modo desarrollo. Crea el usuario ``demo`` con una
contraseña generada al azar en un directorio temporal: se muestra UNA vez en la consola y no se
escribe en ningún archivo del repositorio.

Uso (desde la raíz del repositorio, con el entorno del proyecto)::

    .venv\\Scripts\\python scripts\\demo_tablero.py

y abrir http://127.0.0.1:8000 (Ctrl+C para terminar). Escucha solo en 127.0.0.1 y no consulta
ningún comercio.
"""

import datetime as dt
import os
import secrets
import sys
import tempfile
from decimal import Decimal
from pathlib import Path
from uuid import UUID

RAIZ = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RAIZ / "tests"))
os.environ.setdefault("OIP_WEB_AVISO", "desarrollo")

import uvicorn  # noqa: E402

import lectura_datos  # noqa: E402
import lectura_datos_articulos  # noqa: E402
from oip.catalogos import Canal  # noqa: E402
from oip.configurable.servicio import Configurador  # noqa: E402
from oip.persistencia.compras import (  # noqa: E402
    CompraNueva,
    RepositorioComprasMemoria,
    VentaNueva,
)
from oip.persistencia.configurable import RepositorioCambiosMemoria  # noqa: E402
from oip.persistencia.lectura.memoria import ConsultasLecturaMemoria  # noqa: E402
from oip.web.acceso import Acceso, generar_token, linea_usuario  # noqa: E402
from oip.web.ajustes import AjustesWeb  # noqa: E402
from oip.web.app import crear_app  # noqa: E402

ZONA = "America/Tijuana"
HOST, PUERTO = "127.0.0.1", 8000
REGISTRO = lectura_datos.AL - dt.timedelta(hours=1)


def _ajustes() -> AjustesWeb:
    return AjustesWeb.desde_entorno(
        {
            "OIP_WEB_HOST": HOST,
            "OIP_WEB_PUERTO": str(PUERTO),
            "OIP_LECTURA_DATABASE_URL": "postgresql+psycopg://lector@localhost/oip_demo",
            "OIP_CONFIG": str(RAIZ / "config" / "oip-config.yaml"),
            "OIP_WEB_LIMITE": "50",
            "OIP_WEB_LIMITE_MAX": "200",
            "OIP_WEB_CSV_MAX_FILAS": "10000",
            "OIP_WEB_SESION_HORAS": "12",
            "OIP_WEB_INTENTOS": "5",
            "OIP_WEB_VENTANA_INTENTOS_MIN": "15",
            "OIP_WEB_AVISO": os.environ["OIP_WEB_AVISO"],
        }
    )


def _compras(repo, id_configuracion: int) -> RepositorioComprasMemoria:
    """Tres compras (T85): una a medio vender, una que dejó menos de lo calculado y una nueva."""
    compras = RepositorioComprasMemoria(repo)

    def ids(n: int) -> UUID:
        return UUID(int=0x85000 + n)

    def comprar(n, evaluacion, unidades, total, dia) -> None:
        fecha = dt.date(2026, 11, dia)
        compras.comprar(
            CompraNueva(ids(n), evaluacion, unidades, Decimal(total), fecha, "demo"), REGISTRO
        )

    def vender(n, compra, canal, unidades, precio, gastos, dia) -> None:
        compras.vender(
            VentaNueva(
                ids(n),
                ids(compra),
                canal,
                unidades,
                Decimal(precio),
                Decimal(gastos),
                dt.date(2026, 11, dia),
                "demo",
                id_configuracion,
            ),
            REGISTRO,
        )

    comprar(1, lectura_datos.B1, 3, "93.75", 9)
    vender(11, 1, Canal.AMAZON, 1, "129.00", "31.40", 13)
    vender(12, 1, Canal.LOCAL, 1, "110.00", "12.00", 16)
    comprar(2, lectura_datos.B2, 1, "61.20", 10)
    vender(21, 2, Canal.LOCAL, 1, "58.00", "5.00", 17)
    comprar(3, lectura_datos.B2, 2, "118.00", 17)
    return compras


def main() -> None:
    # T48: con los Artículos (dos tiendas en la configuración: la sierra tiene varias series).
    datos = lectura_datos_articulos.sembrar_articulos()
    configurador = Configurador(RepositorioCambiosMemoria(datos.repo))
    compras = _compras(datos.repo, configurador.activa(lectura_datos.AL).id)
    consultas = ConsultasLecturaMemoria(datos.repo, datos.config, ZONA, compras=compras)
    contrasena = secrets.token_urlsafe(12)
    _, linea_token = generar_token("demo")
    reloj = lambda: lectura_datos.AL  # noqa: E731
    ajustes = _ajustes()
    with tempfile.TemporaryDirectory() as directorio:
        secretos = Path(directorio)
        (secretos / "oip_web_usuarios").write_text(
            linea_usuario("demo", contrasena) + "\n", "utf-8"
        )
        (secretos / "oip_api_tokens").write_text(linea_token + "\n", "utf-8")
        acceso = Acceso.desde_archivos(secretos, ajustes, reloj)
        app = crear_app(
            consultas,
            ajustes,
            acceso,
            reloj,
            zona=ZONA,
            configurador=configurador,
            compras=compras,
        )
        print(f"Tablero de demostración en http://{HOST}:{PUERTO}")
        print(f"Usuario: demo   Contraseña (solo se muestra ahora): {contrasena}")
        uvicorn.run(app, host=HOST, port=PUERTO, proxy_headers=False, log_level="warning")


if __name__ == "__main__":
    main()
