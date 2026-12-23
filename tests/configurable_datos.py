"""Datos sintéticos para probar Configuración (T79; DEC-361, DEC-362).

``Tablero`` carga cinco ofertas con el cargador y el motor de verdad, así que volver a calcularlas
con otros valores da lo mismo que daría en producción. Comercios ficticios con dominios de
``example.com``: ninguna prueba abre una URL ni consulta un comercio. Sin reloj; todo a instantes
explícitos.

Qué queda a ``AL``, con la configuración "4" de pruebas:

- T-79A, sierra: descuento real 75.6 % y ganancia 159 %, Muy recomendable.
- T-79B, taladro: 60 % y 64 %, Recomendable.
- T-79C, lijadora: 48.6 % y 26 %, Vigilar.
- T-79D, esmeriladora: 45 % y 18 %, sin nivel.
- T-79E, router: sin precio de Amazon ni de otro comercio, descartada.
"""

from __future__ import annotations

import datetime as dt
import json
from collections.abc import Callable
from decimal import Decimal
from typing import Any
from uuid import UUID

from config_tienda_prueba import SUCURSAL_PRUEBA
from config_v4 import configuracion_v4
from oip.configuracion import ConfiguracionVersionada
from oip.entradas.cargador import cargar
from oip.persistencia.configurable import RepositorioCambiosMemoria
from oip.persistencia.repositorios import Repositorio, RepositorioMemoria

D = Decimal
HORA, MIN, DIA = dt.timedelta(hours=1), dt.timedelta(minutes=1), dt.timedelta(days=1)
#: 18 de diciembre de 2026, 09:00 en Tijuana.
AL = dt.datetime(2026, 12, 18, 17, 0, tzinfo=dt.UTC)
CARGADA = AL - 10 * DIA


class Ids:
    """``nuevo_id`` determinista y creciente."""

    def __init__(self, base: int) -> None:
        self.n = base

    def __call__(self) -> UUID:
        self.n += 1
        return UUID(int=self.n)


def _observacion(comercio: str, url: str, precio: str, cuando: dt.datetime, **mas: Any) -> dict:
    return {
        "recordType": "observation",
        "schemaVersion": "3.1",
        "retailerCode": comercio,
        "productUrl": url,
        "price": {"current": precio, "currency": "USD"},
        "seller": "comercio",
        "condition": "new",
        "availability": {"state": "in_stock_confirmed"},
        "purchaseMode": "envio",
        "extractedAt": cuando.isoformat(),
        "blocked": False,
        **mas,
    }


def producto(
    modelo: str,
    titulo: str,
    precio: str,
    antes: str,
    amazon: str | None,
    *,
    al: dt.datetime = AL,
    categoria: str = "tools",
    ranking: int = 6000,
) -> list[dict]:
    """Los renglones de un producto: la oferta de ``tienda-prueba`` y su ficha de Amazon de una
    semana."""
    ficha = {"brand": "MarcaT", "model": modelo, "title": titulo, "category": categoria}
    lineas = [
        _observacion(
            "tienda-prueba",
            f"https://tienda.example.com/p/{modelo.lower()}",
            precio,
            al - 2 * HORA,
            storeCode=SUCURSAL_PRUEBA,
            weightKg="4",
            **ficha,
        )
    ]
    lineas[0]["price"]["was"] = antes
    if amazon is not None:
        lineas += [
            _observacion(
                "amazon",
                f"https://www.amazon.com/dp/sintetico-{modelo.lower()}",
                amazon,
                al - 2 * HORA - n * DIA,
                amazonListing={
                    "buyBoxPrice": amazon,
                    "rankMain": ranking,
                    "sellersNew": 5,
                    "boughtLastMonth": 200,
                },
                **ficha,
            )
            for n in range(7)
        ]
    return lineas


OFERTAS = (
    producto("T-79A", "Sierra circular sintética", "29.00", "129.00", "119.00"),
    producto("T-79B", "Taladro sintético", "60.00", "160.00", "150.00"),
    producto("T-79C", "Lijadora sintética", "72.00", "150.00", "140.00"),
    producto("T-79D", "Esmeriladora sintética", "77.00", "150.00", "140.00"),
    producto("T-79E", "Router sintético", "40.00", "90.00", None),
)


def con_rol(motor_dueno: Any, rol: str) -> Any:
    """Un motor sobre la misma base que trabaja como ``rol`` (los roles son NOLOGIN). El ``SET
    ROLE`` va fuera de transacción: así no se pierde con el primer ``ROLLBACK``."""
    from sqlalchemy import event

    from oip.persistencia.repositorios import crear_motor

    motor = crear_motor(motor_dueno.url)

    @event.listens_for(motor, "connect")
    def _rol(conexion: Any, _registro: Any) -> None:  # pragma: no cover - lo llama SQLAlchemy
        conexion.autocommit = True
        with conexion.cursor() as cursor:
            cursor.execute(f"SET ROLE {rol}")
        conexion.autocommit = False

    return motor


def formulario_de(seccion: Any, configuracion: Any) -> dict[str, list[str]]:
    """Lo que manda la página de una sección si nadie cambia nada, campo por campo."""
    from oip.configurable.catalogo import Tipo, valor_en
    from oip.configurable.edicion import como_texto
    from oip.configuracion import datos_de_configuracion

    datos = datos_de_configuracion(configuracion)
    formulario: dict[str, list[str]] = {}
    for campo in seccion.campos():
        textos = list(como_texto(campo, valor_en(datos, campo.ruta)))
        if campo.tipo is Tipo.DIA:
            mes, dia = textos
            formulario |= {f"{campo.clave}.mes": [mes], f"{campo.clave}.dia": [dia]}
        elif campo.tipo in (Tipo.SI_NO, Tipo.VARIAS):
            formulario[campo.clave] = ["", *textos]  # con su campo oculto vacío
        else:
            formulario[campo.clave] = textos or [""]
    return formulario


class Tablero:
    """Un repositorio con la configuración "4" de pruebas (versión 1) y las cinco ofertas ya
    evaluadas, y el repositorio de los cambios que se guardan desde el tablero."""

    def __init__(
        self,
        configuracion: ConfiguracionVersionada | None = None,
        *,
        repo: Repositorio | None = None,
        cambios: Any = None,
        ofertas: tuple[list[dict], ...] = OFERTAS,
    ) -> None:
        self.repo = RepositorioMemoria() if repo is None else repo
        self.cambios = RepositorioCambiosMemoria(self.repo) if cambios is None else cambios
        self.version, _ = self.repo.guardar_version_configuracion(
            configuracion_v4() if configuracion is None else configuracion, cargada_en=CARGADA
        )
        self.ids = Ids(0x79_0000)
        if ofertas:
            self.cargar(*ofertas, instante=AL - HORA)

    def cargar(self, *ofertas: list[dict], instante: dt.datetime) -> None:
        """Carga los renglones con la configuración activa y deja sus evaluaciones."""
        texto = "\n".join(json.dumps(linea) for oferta in ofertas for linea in oferta)
        activa = self.repo.version_configuracion_activa(instante)
        reporte = cargar(
            "t79.jsonl", texto.encode(), self.repo, activa, instante, nuevo_id=self.ids
        )
        assert reporte.rechazados == 0, reporte.rechazados_por_motivo

    def niveles(self, al: dt.datetime = AL) -> dict[str, str]:
        """``{modelo: nivel o resultado}`` de las ofertas vigentes."""
        return {
            o.producto.removeprefix("MarcaT "): (o.nivel or o.resultado).value
            for o in self.cambios.ofertas(al)
        }

    def registros(self, al: dt.datetime = AL) -> dict[str, Any]:
        """``{modelo: registro}`` de las evaluaciones vigentes."""
        return {
            o.producto.removeprefix("MarcaT "): self.repo.leer_evaluacion(o.id)
            for o in self.cambios.ofertas(al)
        }

    def guardar(self, slug: str, ahora: dt.datetime, autor: str = "jesus", **valores: str):
        """Cambia unos valores de una sección como lo hace la pantalla. Los nombres van con
        ``__`` en lugar de punto."""
        from oip.configurable.servicio import Configurador

        configurador = Configurador(self.cambios)
        activa = configurador.activa(ahora)
        escrito = {k.replace("__", "."): [v] for k, v in valores.items()}
        propuesta = configurador.proponer(slug, activa.id, escrito, ahora)
        assert propuesta.edicion.configuracion is not None, propuesta.edicion.errores
        return configurador.guardar(activa, propuesta.edicion.configuracion, ahora, autor=autor)

    def reescribir(self, tabla: str, columna: str, cambiar: Callable[[Any], None]) -> None:
        """Cambia el JSON guardado en cada fila, como si lo hubiera escrito otra versión del
        código. Ninguna parte de OIP puede hacer esto: lo guardado no se edita."""
        if isinstance(self.repo, RepositorioMemoria):
            for fila in self.repo._tablas[tabla].filas:
                datos = json.loads(fila[columna])
                cambiar(datos)
                fila[columna] = json.dumps(datos)
            return
        from sqlalchemy import select

        from oip.persistencia.tablas import metadata

        t = metadata.tables[tabla]
        with self.repo._motor.begin() as c:  # type: ignore[attr-defined]
            for id_, datos in c.execute(select(t.c.id, t.c[columna])).all():
                cambiar(datos)
                c.execute(t.update().where(t.c.id == id_).values({columna: datos}))


NIVELES = {
    "T-79A": "MUY_RECOMENDABLE",
    "T-79B": "RECOMENDABLE",
    "T-79C": "VIGILAR",
    "T-79D": "SIN_NIVEL",
    "T-79E": "DESCARTADA",
}
