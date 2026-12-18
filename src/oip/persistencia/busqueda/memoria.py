"""``RepositorioBusquedaMemoria`` (CMP-77; CTR-30): TAB-30 y TAB-31 en memoria.

Lee la parte B (``client_request``, ``load_run``, ``config_version``, ``product``) del
``RepositorioMemoria`` de la parte A que recibe (``adquisicion.base``) y escribe los ``REQUEST``
en su cola (TAB-21). Pasa la misma batería que ``RepositorioBusquedaPostgres``
(``tests/test_t73_repositorio.py``). Los ``CHECK`` de TAB-30 y TAB-31 se revisan como en
PostgreSQL (``repositorios._checks``).
"""

from __future__ import annotations

import datetime as dt
import threading
from collections.abc import Mapping, Sequence
from typing import Any
from uuid import UUID

from oip.adquisicion.planificador import Trabajo
from oip.busqueda.modelos import EstadoComercio, Item, ListaDeOpciones, TipoItem, normalizar_modelo
from oip.catalogos import TipoRegistro
from oip.persistencia import tablas as tablas_b
from oip.persistencia.adquisicion import RepositorioAdquisicionMemoria
from oip.persistencia.adquisicion import _filas as filas_a
from oip.persistencia.adquisicion import tablas as tablas_a
from oip.persistencia.busqueda import _filas, tablas
from oip.persistencia.busqueda.protocolo import (
    ALIAS_OCULTO,
    AvisoBusqueda,
    Busqueda,
    OpcionGuardada,
    SolicitudGuardada,
    TipoAvisoBusqueda,
)
from oip.persistencia.busqueda.tablas import EstadoBusqueda
from oip.persistencia.repositorios import ErrorDeIntegridad
from oip.persistencia.repositorios._checks import _compilar
from oip.persistencia.repositorios._columnas import Fila, exigir_tipo, instante_utc, utc
from oip.persistencia.repositorios._filas import captura_de_fila

__all__ = ["RepositorioBusquedaMemoria", "solicitud_de_filas"]

_CHECKS = {n: _compilar(t) for n, t in tablas.metadata.tables.items()}
#: Versiones del esquema de configuración sin parte D.
ESQUEMAS_SIN_BUSQUEDA = frozenset({"1", "2", "3"})


def _revisar(tabla: str, fila: Mapping[str, Any]) -> None:
    for nombre, expr in _CHECKS[tabla]:
        if expr(fila) is False:
            raise ErrorDeIntegridad(nombre)


def solicitud_de_filas(captura: Mapping[str, Any], carga: Mapping[str, Any]) -> SolicitudGuardada:
    """La solicitud de una fila de ``client_request`` (sin su alias) y su carga."""
    fila = dict(captura)
    fila["client_alias"] = ALIAS_OCULTO
    guardada = captura_de_fila(TipoRegistro.CLIENT_REQUEST, fila)
    return SolicitudGuardada(
        id=guardada.id,
        solicitud=guardada.captura,  # type: ignore[arg-type]
        cargada_en=utc(carga["finished_at"]),
        id_configuracion=carga["config_version_id"],
    )


class RepositorioBusquedaMemoria:
    """Implementación en memoria de ``RepositorioBusqueda`` sobre el repositorio de la parte A
    en memoria (y su parte B)."""

    def __init__(self, adquisicion: RepositorioAdquisicionMemoria) -> None:
        if not isinstance(adquisicion, RepositorioAdquisicionMemoria):
            raise TypeError("adquisicion: se esperaba un RepositorioAdquisicionMemoria")
        self._a = adquisicion
        self._b = adquisicion.base
        self._busquedas: dict[int, Fila] = {}
        self._opciones: dict[int, list[Fila]] = {}
        self._siguiente = 1
        self._mutex = threading.RLock()

    def __repr__(self) -> str:
        return "RepositorioBusquedaMemoria()"

    def filas(self, tabla: Any) -> tuple[Mapping[str, Any], ...]:
        """Las filas guardadas (para las pruebas; no es parte del Protocol)."""
        with self._mutex:
            if tabla is tablas.client_search:
                return tuple(dict(f) for f in self._busquedas.values())
            return tuple(dict(f) for fs in self._opciones.values() for f in fs)

    # --- Solicitudes --------------------------------------------------------------------

    def _carga(self, id_carga: UUID) -> Mapping[str, Any] | None:
        for f in self._b.filas(tablas_b.load_run):
            if f["id"] == id_carga:
                return f
        return None

    def _esquema(self, id_configuracion: int) -> str | None:
        for f in self._b.filas(tablas_b.config_version):
            if f["id"] == id_configuracion:
                return f["schema_version"]
        return None

    def _con_carga(self, captura: Mapping[str, Any]) -> SolicitudGuardada | None:
        carga = self._carga(captura["load_run_id"])
        if carga is None or carga["finished_at"] is None:
            return None
        return solicitud_de_filas(captura, carga)

    def solicitudes_sin_busqueda(self) -> tuple[SolicitudGuardada, ...]:
        with self._mutex:
            con_busqueda = {f["client_request_id"] for f in self._busquedas.values()}
        salida = []
        for captura in self._b.filas(tablas_b.client_request):
            if captura["id"] in con_busqueda:
                continue
            guardada = self._con_carga(captura)
            if guardada is None:
                continue
            esquema = self._esquema(guardada.id_configuracion)
            if esquema is None or esquema in ESQUEMAS_SIN_BUSQUEDA:
                continue
            salida.append(guardada)
        salida.sort(key=lambda s: (s.cargada_en, str(s.id)))
        return tuple(salida)

    def solicitud(self, id_: UUID) -> SolicitudGuardada | None:
        exigir_tipo(id_, UUID, "id_")
        for captura in self._b.filas(tablas_b.client_request):
            if captura["id"] == id_:
                return self._con_carga(captura)
        return None

    def productos_de(self, item: Item) -> tuple[UUID, ...]:
        if not isinstance(item, Item):
            raise TypeError("item: se esperaba un Item")
        if item.tipo is TipoItem.GTIN:
            ids = {
                f["product_id"]
                for f in self._b.filas(tablas_b.product_identifier)
                if f["kind"] == "gtin" and f["value"] == item.clave
            }
        else:
            ids = {
                f["id"]
                for f in self._b.filas(tablas_b.product)
                if f["model"] is not None and normalizar_modelo(f["model"]) == item.clave
            }
        return tuple(sorted(ids, key=str))

    # --- Búsquedas ----------------------------------------------------------------------

    def crear(
        self, solicitud: SolicitudGuardada, iniciada_en: dt.datetime, *, solo_si_no_hay: bool
    ) -> int | None:
        if not isinstance(solicitud, SolicitudGuardada):
            raise TypeError("solicitud: se esperaba una SolicitudGuardada")
        fila = _filas.fila_busqueda_nueva(solicitud, iniciada_en)
        with self._mutex:
            if solo_si_no_hay and any(
                f["client_request_id"] == solicitud.id for f in self._busquedas.values()
            ):
                return None
            numero = self._siguiente
            fila["id"] = numero
            _revisar("client_search", fila)
            self._busquedas[numero] = fila
            self._siguiente += 1
            return numero

    def leer(self, numero: int) -> Busqueda | None:
        exigir_tipo(numero, int, "numero")
        with self._mutex:
            fila = self._busquedas.get(numero)
            return None if fila is None else _filas.busqueda_de_fila(fila)

    def listar(self, *, estado: EstadoBusqueda | None = None) -> tuple[Busqueda, ...]:
        with self._mutex:
            filas = [
                f
                for n, f in sorted(self._busquedas.items())
                if estado is None or f["state"] == EstadoBusqueda(estado).value
            ]
            return tuple(_filas.busqueda_de_fila(f) for f in filas)

    def abiertas(self) -> tuple[Busqueda, ...]:
        abiertos = {EstadoBusqueda.BUSCANDO.value, EstadoBusqueda.PARCIAL.value}
        with self._mutex:
            return tuple(
                _filas.busqueda_de_fila(f)
                for _, f in sorted(self._busquedas.items())
                if f["state"] in abiertos
            )

    def guardar_plan(
        self,
        numero: int,
        comercios: Mapping[str, EstadoComercio],
        trabajos: Sequence[Trabajo],
        ahora: dt.datetime,
    ) -> bool:
        exigir_tipo(numero, int, "numero")
        instante = instante_utc(ahora, "ahora")
        for t in trabajos:
            if t.busqueda != numero:
                raise ValueError("crawl_job.search_id: cada trabajo es de esta búsqueda")
        with self._mutex:
            actual = self._busquedas.get(numero)
            if actual is None or actual["planned_at"] is not None:
                return False
            nueva = dict(actual)
            nueva["planned_at"] = instante
            nueva["retailer_states"] = _filas.json_comercios(comercios)
            _revisar("client_search", nueva)
            self._a.crear_trabajos(trabajos)  # una transacción de la cola; si falla, nada
            self._busquedas[numero] = nueva
            return True

    def trabajos(self, numero: int) -> tuple[Trabajo, ...]:
        exigir_tipo(numero, int, "numero")
        filas = sorted(
            (f for f in self._a.filas(tablas_a.crawl_job) if f["search_id"] == numero),
            key=lambda f: str(f["id"]),
        )
        return tuple(filas_a.trabajo_de_fila(f) for f in filas)

    def guardar_lista(
        self,
        numero: int,
        lista: ListaDeOpciones,
        estado: EstadoBusqueda,
        comercios: Mapping[str, EstadoComercio],
        ahora: dt.datetime,
    ) -> bool:
        exigir_tipo(numero, int, "numero")
        cambios = _filas.cambios_lista(lista, EstadoBusqueda(estado), comercios, ahora)
        with self._mutex:
            actual = self._busquedas.get(numero)
            if actual is None or actual["state"] == EstadoBusqueda.LISTA.value:
                return False
            filas = _filas.filas_opciones(numero, _filas.opciones_de_lista(lista))
            for f in filas:
                _revisar("client_search_option", f)
            nueva = {**actual, **cambios}
            _revisar("client_search", nueva)
            self._busquedas[numero] = nueva
            self._opciones[numero] = filas
            return True

    def opciones(self, numero: int) -> tuple[OpcionGuardada, ...]:
        exigir_tipo(numero, int, "numero")
        with self._mutex:
            filas = list(self._opciones.get(numero, ()))
        return tuple(_filas.opcion_de_fila(f) for f in sorted(filas, key=lambda f: f["position"]))

    # --- Avisos ------------------------------------------------------------------------

    def avisos_pendientes(self) -> tuple[AvisoBusqueda, ...]:
        salida = []
        for busqueda in self.listar():
            if busqueda.estado is EstadoBusqueda.PARCIAL and busqueda.avisada_tarde_en is None:
                salida.append(AvisoBusqueda(TipoAvisoBusqueda.TARDE, busqueda, None))
            elif busqueda.estado is EstadoBusqueda.LISTA and busqueda.avisada_lista_en is None:
                opciones = self.opciones(busqueda.numero)
                recomendada = next((o for o in opciones if o.recomendada), None)
                salida.append(AvisoBusqueda(TipoAvisoBusqueda.LISTA, busqueda, recomendada))
        return tuple(salida)

    def marcar_aviso(self, numero: int, tipo: TipoAvisoBusqueda, ahora: dt.datetime) -> bool:
        exigir_tipo(numero, int, "numero")
        tipo = TipoAvisoBusqueda(tipo)
        instante = instante_utc(ahora, "ahora")
        columna = "late_notified_at" if tipo is TipoAvisoBusqueda.TARDE else "ready_notified_at"
        estado = EstadoBusqueda.PARCIAL if tipo is TipoAvisoBusqueda.TARDE else EstadoBusqueda.LISTA
        with self._mutex:
            actual = self._busquedas.get(numero)
            if actual is None or actual[columna] is not None or actual["state"] != estado.value:
                return False
            nueva = {**actual, columna: instante}
            _revisar("client_search", nueva)
            self._busquedas[numero] = nueva
            return True
