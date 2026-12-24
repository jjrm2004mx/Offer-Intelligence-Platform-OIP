"""Guardar en cuánto se vende algo cerca (CMP-106; CTR-39; DEC-374; MIG-0018).

Dos implementaciones de ``RepositorioLocales``: en memoria (pruebas y desarrollo) y en PostgreSQL,
donde guarda el rol ``oip_config`` y ``oip-ingesta`` marca lo ya recalculado. Cada método es **una**
transacción.

- Los ids los pone la página al abrir el formulario: enviarlo dos veces guarda un solo precio.
- Cada precio deja también su ``local_estimate`` o ``local_comparable`` (TAB-09), con el mismo id y
  su carga del ``tablero``: lo mismo que deja ``oip cargar``, así el motor lo usa sin cambios.
  Quitar el precio quita ese renglón; en TAB-35 queda quién y cuándo.
- De un artículo hay un solo estimado del tablero por estado: el nuevo reemplaza al anterior.
- Guardar o quitar deja el artículo pendiente de volver a calcular (``recalculated_at`` nulo).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from types import MappingProxyType
from typing import Any, Protocol, runtime_checkable
from uuid import UUID, uuid4

from sqlalchemy import Connection, Engine, Table, func, select
from sqlalchemy.exc import SQLAlchemyError

from oip.catalogos import Condicion
from oip.entradas.capturas import ComparableLocal, EstimadoLocal, Moneda
from oip.persistencia import tablas as tablas_b
from oip.persistencia.configurable import ORIGEN_TABLERO
from oip.persistencia.locales.tablas import ANUNCIO, ESTIMADO, local_price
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
from oip.persistencia.vigente import consulta_vigentes, vigentes_en_memoria

_L = local_price
_CAPTURAS: Mapping[str, Table] = {
    ESTIMADO: tablas_b.local_estimate,
    ANUNCIO: tablas_b.local_comparable,
}
#: Semilla del candado por artículo.
_CANDADO = 1689

Fila = Mapping[str, Any]


class NoSePuedeGuardar(ErrorRepositorio):
    """Falta la conexión con permiso de escribir (rol ``oip_config``)."""

    def __init__(self) -> None:
        super().__init__("el tablero no tiene permiso de guardar precios locales")


class NoEsta(ErrorRepositorio):
    """El precio no existe, es de otro artículo o ya se quitó."""

    def __init__(self) -> None:
        super().__init__("ese precio local ya no está")


class YaSeUso(ErrorRepositorio):
    """El mismo formulario ya guardó otra cosa (volver atrás en el navegador y cambiarlo)."""

    def __init__(self) -> None:
        super().__init__("ese formulario ya guardó otro precio local")


@dataclass(frozen=True, slots=True)
class EstimadoNuevo:
    """En cuánto lo vendería Jesús, en dólares. ``id_configuracion`` es la versión activa, que pide
    la carga (TAB-02)."""

    id: UUID
    producto: UUID
    condicion: Condicion
    precio: Decimal
    fecha: dt.date
    usuario: str
    id_configuracion: int

    def _propios(self) -> dict[str, Any]:
        return {
            "kind": ESTIMADO,
            "price": self.precio,
            "currency": Moneda.USD.value,
            "exchange_rate": None,
            "city": None,
            "sold": None,
        }

    def _captura(self) -> EstimadoLocal:
        return EstimadoLocal(condition=self.condicion, price=self.precio, date=self.fecha)


@dataclass(frozen=True, slots=True)
class AnuncioNuevo:
    """Lo que otro pide (o ya cobró, ``vendido``) por lo mismo. ``cambio``, pesos por dólar, solo
    va con ``MXN``."""

    id: UUID
    producto: UUID
    condicion: Condicion
    precio: Decimal
    moneda: Moneda
    cambio: Decimal | None
    ciudad: str
    vendido: bool
    fecha: dt.date
    usuario: str
    id_configuracion: int

    def _propios(self) -> dict[str, Any]:
        return {
            "kind": ANUNCIO,
            "price": self.precio,
            "currency": self.moneda.value,
            "exchange_rate": self.cambio,
            "city": self.ciudad,
            "sold": self.vendido,
        }

    def _captura(self) -> ComparableLocal:
        return ComparableLocal.model_validate(
            {
                "condition": self.condicion.value,
                "askingPrice": self.precio,
                "currency": self.moneda.value,
                "exchangeRate": self.cambio,
                "city": self.ciudad,
                "date": self.fecha,
                "sold": self.vendido,
            }
        )


PrecioNuevo = EstimadoNuevo | AnuncioNuevo


def _fila(nuevo: PrecioNuevo, ahora: dt.datetime) -> dict[str, Any]:
    return {
        "id": nuevo.id,
        "product_id": nuevo.producto,
        **nuevo._propios(),
        "condition": nuevo.condicion.value,
        "date": nuevo.fecha,
        "recorded_at": ahora,
        "recorded_by": nuevo.usuario,
        "removed_at": None,
        "removed_by": None,
        "recalculated_at": None,
    }


def _de_la_parte_b(
    nuevo: PrecioNuevo, ahora: dt.datetime
) -> tuple[Carga, CapturaNueva, ReporteCarga]:
    """La carga ya terminada y la captura que lee el motor. La huella sale del id: dos anuncios
    iguales no chocan con el único de TAB-09."""
    huella = hashlib.sha256(f"{ORIGEN_TABLERO}:local_price:{nuevo.id}".encode()).hexdigest()
    carga = Carga(
        id=uuid4(),
        archivo=ORIGEN_TABLERO,
        sha256_archivo=huella,
        formato="jsonl",
        iniciada_en=ahora,
        id_version_configuracion=nuevo.id_configuracion,
    )
    captura = CapturaNueva(nuevo.id, nuevo._captura(), huella, carga.id, ahora, nuevo.producto)
    return carga, captura, ReporteCarga(ahora, 1, 0, 0, {})


@dataclass(frozen=True, slots=True)
class Pendiente:
    """Un cambio cuyo artículo falta volver a calcular. ``quitado`` es como estaba al leerlo."""

    id: UUID
    producto: UUID
    quitado: dt.datetime | None


@runtime_checkable
class RepositorioLocales(Protocol):
    @property
    def puede_guardar(self) -> bool: ...

    def guardar(
        self, nuevo: PrecioNuevo, ahora: dt.datetime, *, corrige: UUID | None = None
    ) -> None:
        """Guarda el precio y lo que lee el motor. Un estimado reemplaza al del tablero del mismo
        estado; con ``corrige``, un anuncio reemplaza a ese. ``NoSePuedeGuardar`` sin permiso,
        ``NoEsta`` si lo que corrige ya no está y ``YaSeUso`` si ese id ya guardó otra cosa."""
        ...

    def quitar(self, producto: UUID, id_: UUID, usuario: str, ahora: dt.datetime) -> None: ...

    def pendientes(self, ahora: dt.datetime) -> tuple[Pendiente, ...]:
        """Los cambios hasta ``ahora`` que falta usar, del más viejo al más nuevo."""
        ...

    def vigentes(self, producto: UUID, ahora: dt.datetime) -> tuple[UUID, ...]:
        """Las evaluaciones vigentes del artículo."""
        ...

    def marcar(self, usados: Sequence[Pendiente], ahora: dt.datetime) -> None:
        """Ya se volvió a calcular con esos cambios. Uno que se quitó mientras tanto sigue
        pendiente."""
        ...


class _Almacen(Protocol):
    """Lo mínimo que cambia entre memoria y PostgreSQL, dentro de una transacción."""

    def bloquear(self, producto: UUID) -> None: ...
    def leer(self, columna: str, valor: UUID) -> list[Fila]: ...
    def insertar(self, fila: dict[str, Any]) -> None: ...
    def quitar(self, id_: UUID, usuario: str, ahora: dt.datetime) -> None: ...
    def guardar_captura(
        self, carga: Carga, captura: CapturaNueva, reporte: ReporteCarga
    ) -> None: ...
    def borrar_captura(self, tabla: Table, id_: UUID) -> None: ...


class _Operaciones:
    """Las reglas, una sola vez para las dos implementaciones."""

    def __init__(self, almacen: _Almacen) -> None:
        self._a = almacen

    def guardar(self, nuevo: PrecioNuevo, ahora: dt.datetime, corrige: UUID | None) -> None:
        self._a.bloquear(nuevo.producto)
        fila = _fila(nuevo, ahora)
        for antes in self._a.leer("id", nuevo.id):
            datos = ("product_id", "condition", "date", *nuevo._propios())
            if any(antes[c] != fila[c] for c in datos):
                raise YaSeUso
            return  # el mismo formulario, enviado otra vez
        if corrige is not None:
            self.quitar(nuevo.producto, corrige, nuevo.usuario, ahora)
        elif isinstance(nuevo, EstimadoNuevo):
            for otra in self._a.leer("product_id", nuevo.producto):
                mismo = (otra["kind"], otra["condition"]) == (ESTIMADO, nuevo.condicion.value)
                if mismo and otra["removed_at"] is None:
                    self._quitar(otra, nuevo.usuario, ahora)
        self._a.guardar_captura(*_de_la_parte_b(nuevo, ahora))
        self._a.insertar(fila)

    def quitar(self, producto: UUID, id_: UUID, usuario: str, ahora: dt.datetime) -> None:
        self._a.bloquear(producto)
        for fila in self._a.leer("id", id_):
            if fila["removed_at"] is None and fila["product_id"] == producto:
                self._quitar(fila, usuario, ahora)
                return
        raise NoEsta

    def _quitar(self, fila: Fila, usuario: str, ahora: dt.datetime) -> None:
        self._a.quitar(fila["id"], usuario, ahora)
        self._a.borrar_captura(_CAPTURAS[fila["kind"]], fila["id"])


class _Base:
    """Los métodos que guardan: cada uno, una transacción de ``_correr``."""

    def _correr(self, funcion: Callable[[_Operaciones], None]) -> None:
        raise NotImplementedError

    def guardar(
        self, nuevo: PrecioNuevo, ahora: dt.datetime, *, corrige: UUID | None = None
    ) -> None:
        self._correr(lambda o: o.guardar(nuevo, instante_utc(ahora, "ahora"), corrige))

    def quitar(self, producto: UUID, id_: UUID, usuario: str, ahora: dt.datetime) -> None:
        self._correr(lambda o: o.quitar(producto, id_, usuario, instante_utc(ahora, "ahora")))


def _pendiente(fila: Fila) -> Pendiente:
    return Pendiente(fila["id"], fila["product_id"], fila["removed_at"])


def _ultimo_cambio(fila: Fila) -> dt.datetime:
    return fila["removed_at"] or fila["recorded_at"]  # type: ignore[no-any-return]


# --- En memoria ------------------------------------------------------------------------------


class _EnMemoria:
    def __init__(self, filas: list[dict[str, Any]], base: RepositorioMemoria) -> None:
        self._filas = filas
        self._base = base

    def bloquear(self, producto: UUID) -> None:
        """Ya hay un solo candado para todo."""

    def leer(self, columna: str, valor: UUID) -> list[Fila]:
        return [f for f in self._filas if f[columna] == valor]

    def insertar(self, fila: dict[str, Any]) -> None:
        self._filas.append(fila)

    def quitar(self, id_: UUID, usuario: str, ahora: dt.datetime) -> None:
        for fila in self._filas:
            if fila["id"] == id_:
                fila.update(removed_at=ahora, removed_by=usuario, recalculated_at=None)

    def guardar_captura(self, carga: Carga, captura: CapturaNueva, reporte: ReporteCarga) -> None:
        self._base.iniciar_carga(carga)
        self._base.guardar_captura(captura)
        self._base.terminar_carga(carga.id, reporte)

    def borrar_captura(self, tabla: Table, id_: UUID) -> None:
        t = self._base._t(tabla)
        t.filas = [f for f in t.filas if f["id"] != id_]
        t.indices = {
            n: {k: f for k, f in indice.items() if f["id"] != id_}
            for n, indice in t.indices.items()
        }


class RepositorioLocalesMemoria(_Base):
    """Pruebas y desarrollo, sobre el repositorio en memoria de la parte B. Si algo falla, todo
    queda como estaba."""

    def __init__(self, base: RepositorioMemoria, *, puede_guardar: bool = True) -> None:
        self._base = base
        self._puede_guardar = puede_guardar
        self._filas: list[dict[str, Any]] = []
        self._candado = threading.Lock()

    @property
    def puede_guardar(self) -> bool:
        return self._puede_guardar

    def filas(self) -> tuple[Fila, ...]:
        """Las filas de TAB-35, para la lectura en memoria."""
        return tuple(MappingProxyType(f) for f in self._filas)

    def _correr(self, funcion: Callable[[_Operaciones], None]) -> None:
        if not self._puede_guardar:
            raise NoSePuedeGuardar
        with self._candado:
            filas = [dict(f) for f in self._filas]
            capturas = [self._base._t(t) for t in _CAPTURAS.values()]
            antes = [(list(t.filas), {n: dict(i) for n, i in t.indices.items()}) for t in capturas]
            try:
                funcion(_Operaciones(_EnMemoria(filas, self._base)))
            except ErrorRepositorio:
                for tabla, (f, indices) in zip(capturas, antes, strict=True):
                    tabla.filas, tabla.indices = f, indices
                raise
            self._filas = filas

    def pendientes(self, ahora: dt.datetime) -> tuple[Pendiente, ...]:
        limite = instante_utc(ahora, "ahora")
        filas = [
            f for f in self._filas if f["recalculated_at"] is None and _ultimo_cambio(f) <= limite
        ]
        return tuple(map(_pendiente, sorted(filas, key=lambda f: (_ultimo_cambio(f), f["id"]))))

    def vigentes(self, producto: UUID, ahora: dt.datetime) -> tuple[UUID, ...]:
        return vigentes_en_memoria(
            self._base.filas(tablas_b.evaluation),
            self._base.filas(tablas_b.price_observation),
            ahora,
            id_producto=producto,
        )

    def marcar(self, usados: Sequence[Pendiente], ahora: dt.datetime) -> None:
        with self._candado:
            for fila in self._filas:
                if _pendiente(fila) in usados:
                    fila["recalculated_at"] = instante_utc(ahora, "ahora")


# --- PostgreSQL ------------------------------------------------------------------------------


class _EnTransaccion:
    def __init__(self, conexion: Connection) -> None:
        self._c = conexion

    def bloquear(self, producto: UUID) -> None:
        candado = func.pg_advisory_xact_lock(func.hashtextextended(str(producto), _CANDADO))
        self._c.execute(select(candado))

    def leer(self, columna: str, valor: UUID) -> list[Fila]:
        filas = self._c.execute(select(_L).where(_L.c[columna] == valor))
        return [dict(f._mapping) for f in filas]

    def insertar(self, fila: dict[str, Any]) -> None:
        self._c.execute(_L.insert().values(**fila))

    def quitar(self, id_: UUID, usuario: str, ahora: dt.datetime) -> None:
        quitado = {"removed_at": ahora, "removed_by": usuario, "recalculated_at": None}
        self._c.execute(_L.update().where(_L.c.id == id_).values(**quitado))

    def guardar_captura(self, carga: Carga, captura: CapturaNueva, reporte: ReporteCarga) -> None:
        fila = fila_carga(carga)
        fila.update(cambios_reporte(fila, reporte))  # ya terminada
        _insertar(self._c, tablas_b.load_run, fila)
        _insertar(self._c, *fila_captura(captura))

    def borrar_captura(self, tabla: Table, id_: UUID) -> None:
        self._c.execute(tabla.delete().where(tabla.c.id == id_))


class RepositorioLocalesPostgres(_Base):
    """Sobre PostgreSQL: con el motor de ``oip_config`` para guardar o con el de ``oip-ingesta``
    para el recálculo (``None``: no hay con qué escribir)."""

    def __init__(self, escritor: Engine | None) -> None:
        if escritor is not None and not isinstance(escritor, Engine):
            raise TypeError("escritor: se esperaba un sqlalchemy.Engine")
        self._escritor = escritor

    def __repr__(self) -> str:
        return "RepositorioLocalesPostgres()"  # sin la URL (RNF-8)

    @property
    def puede_guardar(self) -> bool:
        return self._escritor is not None

    def _en_transaccion[T](self, funcion: Callable[[Connection], T]) -> T:
        if self._escritor is None:
            raise NoSePuedeGuardar
        traducido: ErrorRepositorio | None = None
        try:
            with self._escritor.begin() as conexion:
                return funcion(conexion)
        except SQLAlchemyError as error:
            traducido = traducir_error(error)
        raise traducido

    def _correr(self, funcion: Callable[[_Operaciones], None]) -> None:
        self._en_transaccion(lambda c: funcion(_Operaciones(_EnTransaccion(c))))

    def pendientes(self, ahora: dt.datetime) -> tuple[Pendiente, ...]:
        cambio = func.coalesce(_L.c.removed_at, _L.c.recorded_at)
        consulta = (
            select(_L.c.id, _L.c.product_id, _L.c.removed_at)
            .where(_L.c.recalculated_at.is_(None), cambio <= instante_utc(ahora, "ahora"))
            .order_by(cambio, _L.c.id)
        )
        return self._en_transaccion(
            lambda c: tuple(_pendiente(f._mapping) for f in c.execute(consulta))
        )

    def vigentes(self, producto: UUID, ahora: dt.datetime) -> tuple[UUID, ...]:
        consulta = consulta_vigentes(ahora, id_producto=producto)
        return self._en_transaccion(lambda c: tuple(c.execute(consulta).scalars()))

    def marcar(self, usados: Sequence[Pendiente], ahora: dt.datetime) -> None:
        def tx(c: Connection) -> None:
            for p in usados:
                igual = _L.c.removed_at.is_not_distinct_from(p.quitado)
                c.execute(
                    _L.update()
                    .where(_L.c.id == p.id, igual)
                    .values(recalculated_at=instante_utc(ahora, "ahora"))
                )

        self._en_transaccion(tx)
