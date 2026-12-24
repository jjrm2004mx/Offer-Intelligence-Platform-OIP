"""Guardar compras y ventas desde el tablero (CMP-102; CTR-38; DEC-370; MIG-0016).

Dos implementaciones de ``RepositorioCompras``: en memoria (pruebas y desarrollo) y en PostgreSQL,
donde escribe el rol ``oip_config``, el único del tablero que puede. Cada método es **una**
transacción.

- Los ids los pone la página al abrir el formulario: enviar dos veces el mismo no registra dos
  compras ni dos ventas, y dos ventas iguales el mismo día sí son dos.
- Cada venta deja también su ``opportunity_outcome`` (TAB-09), con el mismo id y su carga del
  ``tablero``: lo mismo que deja ``oip cargar``, así el motor la usa sin cambios. Quitar la venta
  quita ese renglón, para que el motor deje de contarla; en TAB-34 queda quién y cuándo.
- Corregir es quitar lo de antes y guardar lo nuevo en la misma transacción.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import threading
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, Table, func, select
from sqlalchemy.exc import SQLAlchemyError

from oip.catalogos import Canal
from oip.entradas.capturas import ResultadoReal
from oip.persistencia import tablas as tablas_b
from oip.persistencia.compras import tablas
from oip.persistencia.configurable import ORIGEN_TABLERO
from oip.persistencia.repositorios import (
    CapturaNueva,
    Carga,
    ErrorRepositorio,
    ReporteCarga,
    RepositorioMemoria,
)
from oip.persistencia.repositorios._columnas import instante_utc
from oip.persistencia.repositorios._filas import cambios_reporte, fila_captura, fila_carga
from oip.persistencia.repositorios.conexion import traducir_error
from oip.persistencia.repositorios.postgres import _insertar
from oip.registros.compras import por_pieza

_P, _S = tablas.purchase, tablas.purchase_sale
_RR, _LR = tablas_b.opportunity_outcome, tablas_b.load_run
#: Semilla del candado por compra: dos ventas a la vez no pueden pasar de lo comprado.
_CANDADO = 1685

Fila = Mapping[str, Any]


class NoSePuedeRegistrar(ErrorRepositorio):
    """Falta la conexión con permiso de escribir (rol ``oip_config``)."""

    def __init__(self) -> None:
        super().__init__("el tablero no tiene permiso de guardar compras")


class NoEsta(ErrorRepositorio):
    """La compra o la venta no existe o ya se quitó."""

    def __init__(self) -> None:
        super().__init__("esa compra o esa venta ya no está")


class NoAlcanzan(ErrorRepositorio):
    """No quedan tantas piezas sin vender."""

    def __init__(self) -> None:
        super().__init__("no quedan tantas piezas sin vender")


class TieneVentas(ErrorRepositorio):
    """Una compra con ventas no se corrige ni se quita: primero sus ventas."""

    def __init__(self) -> None:
        super().__init__("la compra tiene ventas registradas")


@dataclass(frozen=True, slots=True)
class CompraNueva:
    id: UUID
    evaluacion: UUID
    unidades: int
    total: Decimal
    comprada: dt.date
    usuario: str

    def _fila(self, ahora: dt.datetime) -> dict[str, Any]:
        return {
            "id": self.id,
            "evaluation_id": self.evaluacion,
            "units": self.unidades,
            "total_paid": self.total,
            "purchased_on": self.comprada,
            **_de_registro(self.usuario, ahora),
        }


@dataclass(frozen=True, slots=True)
class VentaNueva:
    """``precio`` es por pieza; ``gastos``, por todas. ``id_configuracion`` es la versión activa,
    que pide la carga (TAB-02)."""

    id: UUID
    compra: UUID
    canal: Canal
    unidades: int
    precio: Decimal
    gastos: Decimal
    vendida: dt.date
    usuario: str
    id_configuracion: int

    def _fila(self, ahora: dt.datetime) -> dict[str, Any]:
        return {
            "id": self.id,
            "purchase_id": self.compra,
            "channel": self.canal.value,
            "units": self.unidades,
            "unit_price": self.precio,
            "selling_costs": self.gastos,
            "sold_on": self.vendida,
            **_de_registro(self.usuario, ahora),
        }

    def _resultado(self, compra: Fila) -> ResultadoReal:
        return ResultadoReal.model_validate(
            {
                "evaluationId": compra["evaluation_id"],
                "channel": self.canal.value,
                "units": self.unidades,
                "purchasePrice": por_pieza(compra["total_paid"], compra["units"]),
                "salePrice": self.precio,
                "actualCosts": self.gastos,
                "purchasedOn": compra["purchased_on"],
                "soldOn": self.vendida,
            }
        )

    def _de_la_parte_b(
        self, compra: Fila, ahora: dt.datetime
    ) -> tuple[Carga, CapturaNueva, ReporteCarga]:
        """La carga ya terminada y la captura que lee el motor. La huella sale del id: dos ventas
        iguales no chocan con el único de TAB-09."""
        huella = hashlib.sha256(f"{ORIGEN_TABLERO}:purchase_sale:{self.id}".encode()).hexdigest()
        carga = Carga(
            id=uuid4(),
            archivo=ORIGEN_TABLERO,
            sha256_archivo=huella,
            formato="jsonl",
            iniciada_en=ahora,
            id_version_configuracion=self.id_configuracion,
        )
        captura = CapturaNueva(self.id, self._resultado(compra), huella, carga.id, ahora)
        return carga, captura, ReporteCarga(ahora, 1, 0, 0, {})


def _de_registro(usuario: str, ahora: dt.datetime) -> dict[str, Any]:
    return {
        "recorded_at": ahora,
        "recorded_by": usuario,
        "removed_at": None,
        "removed_by": None,
    }


@runtime_checkable
class RepositorioCompras(Protocol):
    """Todo levanta ``NoSePuedeRegistrar`` sin permiso de escribir y ``NoEsta`` si lo que se nombra
    no existe o ya se quitó."""

    @property
    def puede_guardar(self) -> bool: ...

    def comprar(
        self, nueva: CompraNueva, ahora: dt.datetime, *, corrige: UUID | None = None
    ) -> None:
        """Guarda la compra. Con ``corrige``, reemplaza a esa, que no puede tener ventas
        (``TieneVentas``)."""
        ...

    def vender(self, nueva: VentaNueva, ahora: dt.datetime, *, corrige: UUID | None = None) -> None:
        """Guarda la venta y su resultado real; ``NoAlcanzan`` si pasa de lo que queda. Con
        ``corrige``, reemplaza a esa venta de la misma compra."""
        ...

    def quitar_compra(self, id_: UUID, usuario: str, ahora: dt.datetime) -> None:
        """``TieneVentas`` si todavía tiene."""
        ...

    def quitar_venta(self, compra: UUID, id_: UUID, usuario: str, ahora: dt.datetime) -> None: ...


class _Almacen(Protocol):
    """Lo mínimo que cambia entre memoria y PostgreSQL, dentro de una transacción."""

    def bloquear(self, compra: UUID) -> None: ...
    def leer(self, tabla: Table, columna: str, valor: UUID) -> list[Fila]: ...
    def insertar(self, tabla: Table, fila: dict[str, Any]) -> None: ...
    def quitar(self, tabla: Table, id_: UUID, usuario: str, ahora: dt.datetime) -> None: ...
    def guardar_resultado(
        self, carga: Carga, captura: CapturaNueva, reporte: ReporteCarga
    ) -> None: ...
    def borrar_resultado(self, id_: UUID) -> None: ...


class _Operaciones:
    """Las reglas, una sola vez para las dos implementaciones."""

    def __init__(self, almacen: _Almacen) -> None:
        self._a = almacen

    def _vigente(self, tabla: Table, id_: UUID) -> Fila:
        for fila in self._a.leer(tabla, "id", id_):
            if fila["removed_at"] is None:
                return fila
        raise NoEsta

    def _ventas(self, compra: UUID) -> list[Fila]:
        filas = self._a.leer(_S, "purchase_id", compra)
        return [f for f in filas if f["removed_at"] is None]

    def comprar(self, nueva: CompraNueva, ahora: dt.datetime, corrige: UUID | None) -> None:
        self._a.bloquear(corrige or nueva.id)
        if self._a.leer(_P, "id", nueva.id):
            return  # el mismo formulario, enviado otra vez
        if corrige is not None:
            self.quitar_compra(corrige, nueva.usuario, ahora)
        self._a.insertar(_P, nueva._fila(ahora))

    def vender(self, nueva: VentaNueva, ahora: dt.datetime, corrige: UUID | None) -> None:
        self._a.bloquear(nueva.compra)
        if self._a.leer(_S, "id", nueva.id):
            return
        compra = self._vigente(_P, nueva.compra)
        if corrige is not None:
            self.quitar_venta(nueva.compra, corrige, nueva.usuario, ahora)
        vendidas = sum(f["units"] for f in self._ventas(nueva.compra))
        if vendidas + nueva.unidades > compra["units"]:
            raise NoAlcanzan
        self._a.guardar_resultado(*nueva._de_la_parte_b(compra, ahora))
        self._a.insertar(_S, nueva._fila(ahora))

    def quitar_compra(self, id_: UUID, usuario: str, ahora: dt.datetime) -> None:
        self._a.bloquear(id_)
        self._vigente(_P, id_)
        if self._ventas(id_):
            raise TieneVentas
        self._a.quitar(_P, id_, usuario, ahora)

    def quitar_venta(self, compra: UUID, id_: UUID, usuario: str, ahora: dt.datetime) -> None:
        self._a.bloquear(compra)
        if self._vigente(_S, id_)["purchase_id"] != compra:
            raise NoEsta
        self._a.quitar(_S, id_, usuario, ahora)
        self._a.borrar_resultado(id_)


class _Base:
    """Los métodos públicos: cada uno, una transacción de ``_correr``."""

    def _correr(self, funcion: Callable[[_Operaciones], None]) -> None:
        raise NotImplementedError

    def comprar(
        self, nueva: CompraNueva, ahora: dt.datetime, *, corrige: UUID | None = None
    ) -> None:
        self._correr(lambda o: o.comprar(nueva, instante_utc(ahora, "ahora"), corrige))

    def vender(self, nueva: VentaNueva, ahora: dt.datetime, *, corrige: UUID | None = None) -> None:
        self._correr(lambda o: o.vender(nueva, instante_utc(ahora, "ahora"), corrige))

    def quitar_compra(self, id_: UUID, usuario: str, ahora: dt.datetime) -> None:
        self._correr(lambda o: o.quitar_compra(id_, usuario, instante_utc(ahora, "ahora")))

    def quitar_venta(self, compra: UUID, id_: UUID, usuario: str, ahora: dt.datetime) -> None:
        self._correr(lambda o: o.quitar_venta(compra, id_, usuario, instante_utc(ahora, "ahora")))


# --- En memoria ------------------------------------------------------------------------------


class RepositorioComprasMemoria(_Base):
    """Pruebas y desarrollo, sobre el repositorio en memoria de la parte B. Si algo
    falla, todo queda como estaba."""

    def __init__(self, base: RepositorioMemoria, *, puede_guardar: bool = True) -> None:
        self._base = base
        self._puede_guardar = puede_guardar
        self._tablas: dict[str, list[dict[str, Any]]] = {t: [] for t in tablas.TABLAS}
        self._candado = threading.Lock()

    @property
    def puede_guardar(self) -> bool:
        return self._puede_guardar

    def filas(self, tabla: Table) -> tuple[Fila, ...]:
        """Las filas de ``tabla``, para la lectura en memoria."""
        return tuple(MappingProxyType(f) for f in self._tablas[tabla.name])

    def _correr(self, funcion: Callable[[_Operaciones], None]) -> None:
        if not self._puede_guardar:
            raise NoSePuedeRegistrar
        with self._candado:
            copia = {n: [dict(f) for f in filas] for n, filas in self._tablas.items()}
            resultados = self._base._t(_RR)
            antes = list(resultados.filas), {n: dict(i) for n, i in resultados.indices.items()}
            try:
                funcion(_Operaciones(self))
            except ErrorRepositorio:
                self._tablas = copia
                resultados.filas, resultados.indices = antes
                raise

    def bloquear(self, compra: UUID) -> None:
        """Ya hay un solo candado para todo."""

    def leer(self, tabla: Table, columna: str, valor: UUID) -> list[Fila]:
        return [f for f in self._tablas[tabla.name] if f[columna] == valor]

    def insertar(self, tabla: Table, fila: dict[str, Any]) -> None:
        self._tablas[tabla.name].append(fila)

    def quitar(self, tabla: Table, id_: UUID, usuario: str, ahora: dt.datetime) -> None:
        for fila in self._tablas[tabla.name]:
            if fila["id"] == id_:
                fila.update(removed_at=ahora, removed_by=usuario)

    def guardar_resultado(self, carga: Carga, captura: CapturaNueva, reporte: ReporteCarga) -> None:
        self._base.iniciar_carga(carga)
        self._base.guardar_captura(captura)
        self._base.terminar_carga(carga.id, reporte)

    def borrar_resultado(self, id_: UUID) -> None:
        tabla = self._base._t(_RR)
        tabla.filas = [f for f in tabla.filas if f["id"] != id_]
        tabla.indices = {
            n: {k: f for k, f in indice.items() if f["id"] != id_}
            for n, indice in tabla.indices.items()
        }


# --- PostgreSQL ------------------------------------------------------------------------------


class _EnTransaccion:
    def __init__(self, conexion: Connection) -> None:
        self._c = conexion

    def bloquear(self, compra: UUID) -> None:
        candado = func.pg_advisory_xact_lock(func.hashtextextended(str(compra), _CANDADO))
        self._c.execute(select(candado))

    def leer(self, tabla: Table, columna: str, valor: UUID) -> list[Fila]:
        filas: Iterable[Any] = self._c.execute(select(tabla).where(tabla.c[columna] == valor))
        return [dict(f._mapping) for f in filas]

    def insertar(self, tabla: Table, fila: dict[str, Any]) -> None:
        self._c.execute(tabla.insert().values(**fila))

    def quitar(self, tabla: Table, id_: UUID, usuario: str, ahora: dt.datetime) -> None:
        self._c.execute(
            tabla.update().where(tabla.c.id == id_).values(removed_at=ahora, removed_by=usuario)
        )

    def guardar_resultado(self, carga: Carga, captura: CapturaNueva, reporte: ReporteCarga) -> None:
        fila = fila_carga(carga)
        fila.update(cambios_reporte(fila, reporte))  # ya terminada
        _insertar(self._c, _LR, fila)
        tabla, resultado = fila_captura(captura)
        _insertar(self._c, tabla, resultado)

    def borrar_resultado(self, id_: UUID) -> None:
        self._c.execute(_RR.delete().where(_RR.c.id == id_))


class RepositorioComprasPostgres(_Base):
    """Sobre PostgreSQL, con el motor del rol ``oip_config`` (``None``: solo lectura)."""

    def __init__(self, escritor: Engine | None) -> None:
        if escritor is not None and not isinstance(escritor, Engine):
            raise TypeError("escritor: se esperaba un sqlalchemy.Engine")
        self._escritor = escritor

    def __repr__(self) -> str:
        return "RepositorioComprasPostgres()"  # sin la URL (RNF-8)

    @property
    def puede_guardar(self) -> bool:
        return self._escritor is not None

    def _correr(self, funcion: Callable[[_Operaciones], None]) -> None:
        if self._escritor is None:
            raise NoSePuedeRegistrar
        traducido: ErrorRepositorio | None = None
        try:
            with self._escritor.begin() as conexion:
                funcion(_Operaciones(_EnTransaccion(conexion)))
            return
        except SQLAlchemyError as error:
            traducido = traducir_error(error)
        raise traducido
