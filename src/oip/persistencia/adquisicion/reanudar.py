"""Reanudar desde el tablero un comercio en pausa (CMP-109; CTR-40; DEC-375; MIG-0017).

Hace lo mismo que ``oip adquisicion autorizar`` (``ServicioAdquisicion.autorizar``): anota en
TAB-23 quién autorizó y cuándo, y el comercio se vuelve a consultar en la siguiente vuelta de
``oip-ingesta``. Dos diferencias, porque aquí lo pide una página que pudo quedarse abierta:

- Se nombra **la** pausa (comercio e inicio), no solo el comercio: un botón viejo nunca reanuda una
  pausa que empezó después y que nadie ha visto.
- Solo cambia esas dos columnas, con el rol ``oip_config``, y solo si la pausa sigue vigente.
"""

from __future__ import annotations

import datetime as dt
from typing import Protocol, runtime_checkable

from sqlalchemy import Engine, or_
from sqlalchemy.exc import SQLAlchemyError

from oip.adquisicion.pausas import autorizar
from oip.persistencia.adquisicion.memoria import RepositorioAdquisicionMemoria
from oip.persistencia.adquisicion.tablas import retailer_pause as _P
from oip.persistencia.repositorios import ErrorRepositorio
from oip.persistencia.repositorios._columnas import instante_utc
from oip.persistencia.repositorios.conexion import traducir_error

__all__ = [
    "NoSePuedeReanudar",
    "RepositorioReanudar",
    "RepositorioReanudarMemoria",
    "RepositorioReanudarPostgres",
]


class NoSePuedeReanudar(ErrorRepositorio):
    """Falta la conexión con permiso de escribir (rol ``oip_config``)."""

    def __init__(self) -> None:
        super().__init__("el tablero no tiene permiso de reanudar comercios")


@runtime_checkable
class RepositorioReanudar(Protocol):
    @property
    def puede_guardar(self) -> bool: ...

    def reanudar(self, comercio: str, inicio: dt.datetime, quien: str, ahora: dt.datetime) -> bool:
        """Autoriza la pausa de ``comercio`` que empezó en ``inicio``. ``False``, sin cambiar nada,
        si esa pausa no existe o ya terminó. Levanta ``NoSePuedeReanudar`` sin permiso."""
        ...


class RepositorioReanudarMemoria:
    """Pruebas y desarrollo, sobre el repositorio en memoria de la parte A."""

    def __init__(self, base: RepositorioAdquisicionMemoria, *, puede_guardar: bool = True) -> None:
        self._base = base
        self._puede_guardar = puede_guardar

    @property
    def puede_guardar(self) -> bool:
        return self._puede_guardar

    def reanudar(self, comercio: str, inicio: dt.datetime, quien: str, ahora: dt.datetime) -> bool:
        if not self._puede_guardar:
            raise NoSePuedeReanudar
        for pausa in self._base.pausas(comercio):
            if pausa.inicio == inicio and pausa.vigente(ahora):
                self._base.guardar_pausa(autorizar(pausa, ahora, quien))
                return True
        return False


class RepositorioReanudarPostgres:
    """Sobre PostgreSQL, con el motor del rol ``oip_config`` (``None``: solo lectura)."""

    def __init__(self, escritor: Engine | None) -> None:
        if escritor is not None and not isinstance(escritor, Engine):
            raise TypeError("escritor: se esperaba un sqlalchemy.Engine")
        self._escritor = escritor

    def __repr__(self) -> str:
        return "RepositorioReanudarPostgres()"  # sin la URL (RNF-8)

    @property
    def puede_guardar(self) -> bool:
        return self._escritor is not None

    def reanudar(self, comercio: str, inicio: dt.datetime, quien: str, ahora: dt.datetime) -> bool:
        if self._escritor is None:
            raise NoSePuedeReanudar
        instante = instante_utc(ahora, "ahora")
        # La condición es ``Pausa.vigente``: dos envíos a la vez autorizan una sola vez.
        consulta = (
            _P.update()
            .where(
                _P.c.retailer == comercio,
                _P.c.started_at == instante_utc(inicio, "inicio"),
                _P.c.started_at <= instante,
                _P.c.authorized_at.is_(None),
                or_(_P.c.until.is_(None), _P.c.until > instante),
            )
            .values(authorized_at=instante, authorized_by=quien)
        )
        traducido: ErrorRepositorio | None = None
        try:
            with self._escritor.begin() as conexion:
                return conexion.execute(consulta).rowcount == 1
        except SQLAlchemyError as error:
            traducido = traducir_error(error)
        raise traducido
