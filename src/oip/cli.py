"""Línea de comandos ``oip`` (CMP-22; design.md CTR-07).

- ``oip config cargar <archivo.yaml> [--instante ISO]``: valida la configuración y registra
  su versión (TAB-01); idempotente por ``sha256``. ``--instante`` fija ``loaded_at``; sin
  él, el reloj (DEC-278). Así una carga pasada se reproduce con ``oip cargar --instante``
  aunque ese instante sea anterior al registro original. ``--instante`` solo fija
  ``loaded_at`` en una base donde la versión todavía no está: una versión ya registrada
  (mismo ``sha256``) se devuelve como está y conserva su ``loaded_at`` (DEC-288 a). Si ya
  estaba con otro ``loaded_at`` que el de ``--instante``, lo avisa en la salida de errores y
  sale con 1; con el mismo, sale con 0 (DEC-288 b). ``loaded_at`` nunca se mueve. La salida
  (JSON) lleva ``loadedAt``, en UTC. Si el archivo pisaría valores que Jesús cambió en el
  tablero, no carga nada, los enlista en la salida de errores y sale con 1 (DEC-361):
  ``--conservar-tablero`` lo carga y deja esos valores encima; ``--descartar-tablero`` usa solo
  el archivo.
- ``oip config exportar [--instante ISO]``: imprime en YAML la configuración activa, con lo que
  se cambió en el tablero (DEC-361). Sin ninguna, sale con 1.
- ``oip cargar <archivo> [--instante ISO]``: carga un archivo JSON Lines o CSV (CMP-08) con
  la configuración activa a ese instante, evalúa al final cada observación nueva de un origen
  de compra (CMP-21, T21) e imprime el reporte de carga (CTR-05) en JSON.
- ``oip evaluacion recalcular <id>``: recalcula la evaluación guardada con ese id (UUID)
  desde su ``input_snapshot`` y la compara con el registro guardado (RNF-3, CTR-06). Imprime
  en JSON ``{"evaluationId", "matches", "differences"}``; sale con 0 si coincide y con 1 si
  no (con las diferencias en la salida). Una evaluación que no existe o un
  ``RECHAZADA_VALIDACION`` (sin ``input_snapshot``, DEC-250) sale con 1 y un mensaje en la
  salida de errores.
- ``oip web``: arranca el servicio web (CMP-41) con los ajustes de CTR-13 leídos del entorno; si
  falta o es inválida una variable, dice su nombre (sin valor) y sale con 1. Todo es de solo
  lectura menos Configuración (DEC-361) y las búsquedas de clientes (DEC-364), que guardan con
  ``OIP_CONFIG_DATABASE_URL`` y el secreto ``oip_config_password`` (rol ``oip_config``); sin esa
  variable, también solo se leen.
  Lee los secretos ``oip_web_usuarios`` y ``oip_api_tokens`` de ``/run/secrets``; si uno está
  vacío, ilegible o mal formado, sale con 1 con un mensaje sin su contenido (T41). Conecta las
  consultas de lectura (T42): carga la configuración de ``OIP_CONFIG`` (inválida o ilegible: sale
  con 1 sin su contenido) y arma el motor con ``OIP_LECTURA_DATABASE_URL`` y el secreto
  ``oip_lector_password``; no se conecta a la base al arrancar y cierra las conexiones al salir.
- ``oip acceso contrasena <usuario>``: pide la contraseña dos veces (``getpass``, sin eco) e
  imprime solo la línea ``usuario:scrypt$...`` del secreto de usuarios (T41).
- ``oip acceso token <nombre>``: imprime un token nuevo una sola vez y la línea
  ``nombre:sha256$...`` del secreto de tokens (T41).
- ``oip avisos correr``: el servicio ``oip-avisos`` (CMP-54; CTR-20, CTR-22): una vuelta
  (``tick``) cada ``OIP_AVISOS_PAUSA_S`` segundos (30). Lee ``OIP_CONFIG`` (esquema "2" y
  ``alerts.telegram.chat_id`` distinto de 0; si no, sale con 2 y un mensaje claro),
  ``OIP_AVISOS_URL_TABLERO``, ``OIP_AVISOS_MODO`` (``real`` o ``desarrollo``) y
  ``OIP_AVISOS_DESDE`` (ISO con desfase; las evaluaciones anteriores no se avisan); conecta con
  ``OIP_DATABASE_URL`` (rol ``oip_avisos``) y el secreto ``oip_avisos_password``, y envía con el
  token del secreto ``oip_telegram_token``. Una variable inválida sale con 2; un secreto o la
  base que no se pueden usar, con 1 (sin su contenido). Toma el candado de la base (T61) antes
  de la primera vuelta y lo comprueba antes de cada una: si otro lo tiene o se pierde, sale con 1
  (systemd lo reinicia).
- ``oip avisos tick [--ahora ISO]``: una sola vuelta a ese instante (runbook); imprime lo que
  hizo en JSON. Con el servicio activo sale con 1 sin tocar nada (el candado).
- ``oip avisos prueba``: manda un mensaje de prueba con el prefijo 🧪 (no usa la base); sale con
  0 si se entregó y con 1 y el código corto si no.
- ``oip bot correr``: el bot ``oip-bot`` (CMP-57; DEC-343; T62): pide a Telegram las
  actualizaciones con sondeo largo (``getUpdates``, 50 s; sin webhook ni puertos), registra cada
  una en TAB-20 y solo atiende el ``alerts.telegram.chat_id``. Lee ``OIP_CONFIG`` (como ``oip
  avisos correr``: esquema "2" y ``chat_id`` distinto de 0, si no sale con 2), conecta como
  ``oip_avisos`` con ``OIP_DATABASE_URL`` y el secreto ``oip_avisos_password``, y recibe con el
  token del secreto ``oip_telegram_token``. Una falla de Telegram espera y reintenta sin
  avanzar; una falla de la base sale con 1 (systemd lo reinicia y retoma desde TAB-20). Atiende
  los botones de los avisos (T63): "Registrar visita" guarda una captura ``store_visit`` de
  origen ``telegram`` y "Re-consultar tienda" hace lo de ``oip viaje reconsultar``.
- ``oip viaje reconsultar --tienda <código>``: re-consulta las publicaciones vigentes de esa
  tienda con viaje "ir" (C8; sin parte A, siempre falla) y guarda el resultado (TAB-18); el
  siguiente ``tick`` lo toma.
- ``oip adquisicion tick [--ahora ISO]`` (parte A, CTR-27; T65): una vuelta del planificador
  (CMP-66): barre lo atascado, revisa las pausas, crea los trabajos nuevos y avisa si el Worker
  está caído; imprime lo que hizo en JSON. Lee ``OIP_CONFIG`` (esquema "3"; si no, sale con 2) y
  conecta como ``oip_ingesta`` con ``OIP_DATABASE_URL`` y el secreto ``oip_ingesta_password``.
  No consulta comercios: solo deja trabajos para el Worker.
- ``oip adquisicion autorizar <comercio> [--quien NOMBRE]``: autoriza la pausa vigente del
  comercio (registra quién, por omisión el usuario del sistema, y cuándo) y lo reanuda; sale con
  1 si no estaba en pausa.
- ``oip adquisicion estado``: fase, comercios (activo, pausa, consultas de hoy, trabajos
  abiertos), último latido aceptado y avisos 🛑 pendientes, en JSON.
- ``oip ingesta servir`` (parte A, CTR-27; T66): el servicio ``oip-ingesta`` (CMP-65, CTR-24)
  con Uvicorn en ``OIP_INGESTA_HOST``:``OIP_INGESTA_PUERTO`` y una vuelta del planificador cada
  ``OIP_INGESTA_TICK_S`` segundos. Lee ``OIP_CONFIG`` (esquema "3"; si no, sale con 2), el
  token del secreto ``oip_ingesta_token`` y conecta como ``oip_ingesta`` con
  ``OIP_DATABASE_URL`` y el secreto ``oip_ingesta_password``, con a lo más 2 conexiones (el rol
  tiene ``CONNECTION LIMIT 3``: queda una para ``oip adquisicion`` a mano). Una variable inválida
  sale con 2; un secreto o la base que no se pueden usar, con 1 (sin su contenido). No consulta
  comercios: solo responde al Worker.

- ``oip solicitud buscar <id>`` (parte D, CTR-33; T73): otra búsqueda de la solicitud de
  cliente ``<id>`` (el UUID de ``client_request``) desde ahora; el siguiente ``tick`` de
  ``oip-ingesta`` la planea. ``oip solicitud estado <número>``: la búsqueda, el estado de cada
  comercio y sus opciones, en JSON (sin el alias del cliente). Leen ``OIP_CONFIG`` (esquema "4";
  si no, salen con 2) y conectan como ``oip_ingesta`` (como ``oip adquisicion``).
- Con la configuración "4", ``oip ingesta servir`` también corre el servicio de búsqueda en
  cada vuelta (antes del planificador de A: el cliente pasa primero) y ``oip avisos`` manda
  los 🔎 y 🛑 de las búsquedas (T73). Con "3", nada cambia.

- Los valores que Jesús cambia en el tablero llegan a ``oip avisos`` y a ``oip ingesta`` sin
  reiniciarlos: antes de cada vuelta usan la versión activa de la base (TAB-01) y, sin ninguna,
  los del archivo (DEC-361). ``oip ingesta servir`` también vuelve a calcular las ofertas
  vigentes con esos valores (DEC-362).

- ``oip keepa borrar [--confirmar]`` (DEC-359; T70): borra todo lo que trajo Keepa (sus
  términos dan 60 días después de cancelar) y conserva las evaluaciones, sin la copia de esos
  datos. Sin ``--confirmar`` solo dice cuántas filas serían, en JSON. Conecta como dueño de la
  base (``OIP_DATABASE_URL`` y el secreto ``oip_db_password``).

Sin lógica propia: arma las dependencias y llama a la configuración (CMP-04), al cargador
(CMP-08) y al repositorio (CMP-20). Es el **borde** que lee el reloj: sin ``--instante``, el
instante de la carga (o el ``loaded_at`` de la configuración) es el del reloj, en UTC
(DEC-271, DEC-278); el cargador y el repositorio lo reciben como dato. ``--instante`` exige
el desfase en los dos comandos (no se usa la zona de la máquina). ``oip evaluacion
recalcular`` no lee el reloj: el instante es el de la evaluación guardada.

Al arrancar, ``main`` fija el logger ``psycopg`` en WARNING (T23; RNF-8): en DEBUG registraría
el host de cada conexión. Los mensajes de error no llevan la URL de la base, la contraseña ni
el contenido de un renglón (RNF-8, DEC-181). Salida: 0 si terminó (en ``recalcular``, si
coincide), 1 si no se pudo hacer (en ``recalcular``, también si no coincide; en ``config
cargar --instante``, también si la versión ya estaba con otro ``loaded_at``, DEC-288), 2 si
los argumentos no son válidos (también un id que no es un UUID).
"""

from __future__ import annotations

import argparse
import datetime as dt
import getpass
import json
import os
import sys
import time
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, TextIO
from uuid import UUID

from oip.configuracion import (
    Configuracion,
    ConfiguracionVersionada,
    ErrorConfiguracion,
    cargar_configuracion,
    texto_de_configuracion,
)
from oip.entradas.cargador import ErrorDeArchivo, cargar_archivo, dia_de_carga
from oip.persistencia.ensamblador import ErrorEnsamblador, recalcular
from oip.persistencia.repositorios import ErrorRepositorio, Repositorio
from oip.persistencia.repositorios.conexion import fijar_log_de_psycopg

if TYPE_CHECKING:
    from sqlalchemy import Engine

    from oip.avisos.botones import FirmaBotones
    from oip.avisos.telegram import Emisor
    from oip.persistencia.adquisicion import RepositorioAdquisicion
    from oip.persistencia.avisos import RepositorioAvisos
    from oip.persistencia.busqueda import Busqueda, OpcionGuardada, RepositorioBusqueda
    from oip.persistencia.configurable import RepositorioCambios
    from oip.persistencia.locales import RepositorioLocales

__all__ = ["main"]

Reloj = Callable[[], dt.datetime]
FabricaRepositorio = Callable[[], Repositorio]
FabricaAvisos = Callable[[Mapping[str, str], Path], "RepositorioAvisos"]
FabricaEmisor = Callable[[Configuracion, Path], "Emisor"]
FabricaAdquisicion = Callable[[Mapping[str, str], Path], "RepositorioAdquisicion"]
FabricaOperativos = Callable[["RepositorioAvisos"], object]
FabricaIngesta = Callable[[Mapping[str, str], Path], tuple["RepositorioAdquisicion", Repositorio]]
FabricaBusqueda = Callable[[Mapping[str, str], Path], "RepositorioBusqueda"]
FabricaBusquedasAvisos = Callable[["RepositorioAvisos"], object]
FabricaMotor = Callable[[Mapping[str, str], Path], "Engine"]

_PAUSA_S = 30.0
_REVISAR_CONFIG_S = 15.0  # cada cuánto revisa oip-web si hay otra versión activa (DEC-361)
_MODOS = ("real", "desarrollo")


def _reloj_utc() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def _repositorio_postgres() -> Repositorio:
    """El repositorio de PostgreSQL con la URL del entorno y la contraseña del secreto."""
    from oip.persistencia.repositorios import RepositorioPostgres, crear_motor, url_de_conexion

    return RepositorioPostgres(crear_motor(url_de_conexion()))


def _motor_postgres(entorno: Mapping[str, str], secretos: Path) -> Engine:
    """El motor como dueño de la base (``oip_db_password``), para ``oip keepa borrar``."""
    from oip.persistencia.repositorios import crear_motor, url_de_conexion

    return crear_motor(url_de_conexion(entorno, secretos / "oip_db_password"))


def _instante(texto: str) -> dt.datetime:
    try:
        valor = dt.datetime.fromisoformat(texto)
    except ValueError:
        raise argparse.ArgumentTypeError("--instante: fecha y hora ISO 8601") from None
    if valor.utcoffset() is None:
        raise argparse.ArgumentTypeError("--instante: lleva el desfase (por ejemplo -08:00 o Z)")
    try:
        valor.astimezone(dt.UTC)
    except OverflowError:
        raise argparse.ArgumentTypeError("--instante: fuera del rango de fechas en UTC") from None
    return valor


def _repositorio_avisos_postgres(entorno: Mapping[str, str], secretos: Path) -> RepositorioAvisos:
    """``RepositorioAvisosPostgres`` como ``oip_avisos``: ``OIP_DATABASE_URL`` sin contraseña y el
    secreto ``oip_avisos_password`` (CTR-20)."""
    from oip.persistencia.avisos import RepositorioAvisosPostgres
    from oip.persistencia.repositorios import crear_motor, url_de_conexion

    url = url_de_conexion(entorno, secretos / "oip_avisos_password")
    return RepositorioAvisosPostgres(crear_motor(url))


def _repositorio_adquisicion_postgres(
    entorno: Mapping[str, str], secretos: Path
) -> RepositorioAdquisicion:
    """``RepositorioAdquisicionPostgres`` como ``oip_ingesta``: ``OIP_DATABASE_URL`` sin
    contraseña y el secreto ``oip_ingesta_password`` (MIG-0009)."""
    from oip.persistencia.adquisicion import RepositorioAdquisicionPostgres
    from oip.persistencia.repositorios import crear_motor, url_de_conexion

    url = url_de_conexion(entorno, secretos / "oip_ingesta_password")
    return RepositorioAdquisicionPostgres(crear_motor(url))


#: Conexiones del motor de ``oip-ingesta``: el rol ``oip_ingesta`` tiene ``CONNECTION LIMIT 3``.
_CONEXIONES_INGESTA = 2


def _repositorios_ingesta_postgres(
    entorno: Mapping[str, str], secretos: Path
) -> tuple[RepositorioAdquisicion, Repositorio]:
    """Los repositorios de A y de B de ``oip-ingesta`` sobre **un** motor como ``oip_ingesta``
    (``OIP_DATABASE_URL`` sin contraseña y el secreto ``oip_ingesta_password``)."""
    from oip.persistencia.adquisicion import RepositorioAdquisicionPostgres
    from oip.persistencia.repositorios import RepositorioPostgres, crear_motor, url_de_conexion

    url = url_de_conexion(entorno, secretos / "oip_ingesta_password")
    motor = crear_motor(url, conexiones=_CONEXIONES_INGESTA)
    return RepositorioAdquisicionPostgres(motor), RepositorioPostgres(motor)


def _operativos_postgres(repo: RepositorioAvisos) -> object:
    """La fuente de los avisos 🛑 de TAB-24 para ``oip-avisos``: el repositorio de la parte A
    sobre el mismo motor (``oip_avisos`` tiene ``SELECT, UPDATE`` en TAB-24). ``None`` si el
    repositorio de avisos no es el de PostgreSQL (pruebas)."""
    from oip.persistencia.adquisicion import RepositorioAdquisicionPostgres
    from oip.persistencia.avisos import RepositorioAvisosPostgres

    if not isinstance(repo, RepositorioAvisosPostgres):
        return None
    return RepositorioAdquisicionPostgres(repo._motor)


def _busquedas_postgres(repo: RepositorioAvisos) -> object:
    """La fuente de los 🔎 y 🛑 de TAB-30 para ``oip-avisos``: el repositorio de la parte D sobre
    el mismo motor (``oip_avisos`` tiene ``SELECT`` en TAB-30 y TAB-31 y ``UPDATE`` de las dos
    columnas de aviso; MIG-0011). ``None`` si el repositorio de avisos no es el de PostgreSQL."""
    from oip.persistencia.avisos import RepositorioAvisosPostgres
    from oip.persistencia.busqueda import RepositorioBusquedaPostgres

    if not isinstance(repo, RepositorioAvisosPostgres):
        return None
    return RepositorioBusquedaPostgres(repo._motor)


def _repositorio_busqueda_postgres(
    entorno: Mapping[str, str], secretos: Path
) -> RepositorioBusqueda:
    """``RepositorioBusquedaPostgres`` como ``oip_ingesta`` (MIG-0011), para ``oip solicitud``."""
    from oip.persistencia.busqueda import RepositorioBusquedaPostgres
    from oip.persistencia.repositorios import crear_motor, url_de_conexion

    url = url_de_conexion(entorno, secretos / "oip_ingesta_password")
    return RepositorioBusquedaPostgres(crear_motor(url))


def _busqueda_de_ingesta(adquisicion: object, repo: object) -> object:
    """El repositorio de la parte D de ``oip-ingesta``: sobre el motor de la parte A (PostgreSQL)
    o sobre la parte A en memoria (pruebas)."""
    from oip.persistencia.adquisicion import (
        RepositorioAdquisicionMemoria,
        RepositorioAdquisicionPostgres,
    )
    from oip.persistencia.busqueda import RepositorioBusquedaMemoria, RepositorioBusquedaPostgres

    if isinstance(adquisicion, RepositorioAdquisicionPostgres):
        return RepositorioBusquedaPostgres(adquisicion._motor)
    if isinstance(adquisicion, RepositorioAdquisicionMemoria):
        return RepositorioBusquedaMemoria(adquisicion)
    raise TypeError("oip-ingesta: repositorio de la parte A desconocido")


def _cambios_sobre(repo: object) -> RepositorioCambios:
    """Las versiones de la configuración y lo que se cambió en el tablero (CMP-93), en la misma
    base que ``repo``."""
    from oip.persistencia.adquisicion import (
        RepositorioAdquisicionMemoria,
        RepositorioAdquisicionPostgres,
    )
    from oip.persistencia.configurable import (
        RepositorioCambiosMemoria,
        RepositorioCambiosPostgres,
    )
    from oip.persistencia.repositorios import RepositorioMemoria, RepositorioPostgres

    if isinstance(repo, RepositorioPostgres | RepositorioAdquisicionPostgres):
        return RepositorioCambiosPostgres(repo._motor, repo._motor)
    if isinstance(repo, RepositorioAdquisicionMemoria):
        repo = repo.base
    if isinstance(repo, RepositorioMemoria):
        return RepositorioCambiosMemoria(repo)
    raise TypeError("configuración: repositorio desconocido")


def _locales_sobre(repo: object) -> RepositorioLocales:
    """Los precios locales puestos en el tablero (CMP-106), en la misma base que ``repo``."""
    from oip.persistencia.locales import RepositorioLocalesMemoria, RepositorioLocalesPostgres
    from oip.persistencia.repositorios import RepositorioMemoria, RepositorioPostgres

    if isinstance(repo, RepositorioPostgres):
        return RepositorioLocalesPostgres(repo._motor)
    if isinstance(repo, RepositorioMemoria):
        return RepositorioLocalesMemoria(repo)
    raise TypeError("precios locales: repositorio desconocido")


def _tick_de_ingesta(
    adquisicion: Callable[[dt.datetime], object],
    busqueda: Callable[[dt.datetime], object] | None,
    *,
    configuracion: Callable[[dt.datetime], object] | None = None,
    locales: Callable[[dt.datetime], object] | None = None,
    recalculo: Callable[[dt.datetime], object] | None = None,
) -> Callable[[dt.datetime], None]:
    """La vuelta de ``oip-ingesta``: toma los valores activos (DEC-361), atiende la búsqueda de
    cliente (si hay configuración "4"), sigue con el planificador de A y al final vuelve a
    calcular las ofertas si Jesús cambió precios locales (DEC-374) o valores (DEC-362). Un paso que
    falla no detiene a los demás (se registra sin datos)."""
    import logging

    log = logging.getLogger("oip.ingesta")
    pasos = (
        ("configuracion", configuracion),
        ("busqueda", busqueda),
        ("adquisicion", adquisicion),
        ("precios locales", locales),
        ("recalculo", recalculo),
    )

    def vuelta(ahora: dt.datetime) -> None:
        fallo: Exception | None = None
        for nombre, paso in pasos:
            if paso is None:
                continue
            try:
                paso(ahora)
            except Exception as error:  # noqa: BLE001 - una parte no detiene a la otra
                log.warning("oip-ingesta: falló la vuelta de %s (%s)", nombre, type(error).__name__)
                fallo = error
        if fallo is not None:
            raise fallo

    return vuelta


def _emisor_telegram(configuracion: Configuracion, secretos: Path) -> Emisor:
    """``EmisorTelegram`` con el token del secreto ``oip_telegram_token`` y el ``chat_id`` de
    ``alerts.telegram`` (DEC-211)."""
    from oip.avisos.telegram import EmisorTelegram, leer_token

    alertas = configuracion.alerts
    if alertas is None:  # pragma: no cover - lo exige exigir_configuracion_de_avisos
        raise ValueError("la configuración no trae alerts")
    token = leer_token(secretos / "oip_telegram_token")
    return EmisorTelegram(token, alertas.telegram.chat_id)


def _firma_de_botones(secretos: Path) -> FirmaBotones | None:
    """La firma de los botones del bot (T63), derivada del mismo token que usa el emisor. Sin
    el secreto (pruebas con un emisor falso), los avisos van sin teclado."""
    from oip.avisos.botones import FirmaBotones
    from oip.avisos.telegram import leer_token

    ruta = secretos / "oip_telegram_token"
    if not ruta.is_file():
        return None
    return FirmaBotones(leer_token(ruta))


class _SinEmisor:
    """``oip viaje reconsultar`` no envía mensajes."""

    def enviar(self, html: str, botones: object = None) -> object:  # pragma: no cover
        raise RuntimeError("oip viaje reconsultar no envía mensajes")


def _id_evaluacion(texto: str) -> UUID:
    try:
        return UUID(texto)
    except ValueError:
        raise argparse.ArgumentTypeError("id: el identificador (UUID) de la evaluación") from None


def _id_solicitud(texto: str) -> UUID:
    try:
        return UUID(texto)
    except ValueError:
        raise argparse.ArgumentTypeError("id: el identificador (UUID) de la solicitud") from None


def _numero(texto: str) -> int:
    if not (texto.isascii() and texto.isdigit()) or int(texto) < 1:
        raise argparse.ArgumentTypeError("se esperaba el número de la búsqueda")
    return int(texto)


def _analizador() -> argparse.ArgumentParser:
    analizador = argparse.ArgumentParser(prog="oip", description="OIP, Core (parte B).")
    comandos = analizador.add_subparsers(dest="comando", required=True)

    config = comandos.add_parser("config", help="configuración versionada")
    acciones = config.add_subparsers(dest="accion", required=True)
    config_cargar = acciones.add_parser("cargar", help="registrar una versión (TAB-01)")
    config_cargar.add_argument("archivo", type=Path)
    config_cargar.add_argument("--instante", type=_instante, default=None)  # DEC-278
    del_tablero = config_cargar.add_mutually_exclusive_group()  # DEC-361
    del_tablero.add_argument(
        "--conservar-tablero",
        dest="tablero",
        action="store_const",
        const="conservar",
        help="cargar el archivo y dejar encima los valores que se cambiaron en el tablero",
    )
    del_tablero.add_argument(
        "--descartar-tablero",
        dest="tablero",
        action="store_const",
        const="descartar",
        help="usar solo los valores del archivo",
    )
    config_exportar = acciones.add_parser("exportar", help="imprimir en YAML la versión activa")
    config_exportar.add_argument("--instante", type=_instante, default=None)

    cargar = comandos.add_parser("cargar", help="cargar un archivo .jsonl o .csv")
    cargar.add_argument("archivo", type=Path)
    cargar.add_argument("--instante", type=_instante, default=None)

    evaluacion = comandos.add_parser("evaluacion", help="evaluaciones guardadas")
    acciones_evaluacion = evaluacion.add_subparsers(dest="accion", required=True)
    recalcular = acciones_evaluacion.add_parser(
        "recalcular", help="recalcular una evaluación guardada y compararla (RNF-3)"
    )
    recalcular.add_argument("id", type=_id_evaluacion)

    comandos.add_parser("web", help="arrancar el servicio web de solo lectura (CMP-41)")

    acceso = comandos.add_parser("acceso", help="generar líneas para los secretos del servicio web")
    acciones_acceso = acceso.add_subparsers(dest="accion", required=True)
    acceso_contrasena = acciones_acceso.add_parser(
        "contrasena", help="línea de usuario con su contraseña en scrypt (CTR-12)"
    )
    acceso_contrasena.add_argument("usuario")
    acceso_token = acciones_acceso.add_parser(
        "token", help="token nuevo para la API y la línea de su hash (CTR-12)"
    )
    acceso_token.add_argument("nombre")

    avisos = comandos.add_parser("avisos", help="servicio de avisos por Telegram (CMP-54)")
    acciones_avisos = avisos.add_subparsers(dest="accion", required=True)
    acciones_avisos.add_parser("correr", help="correr el servicio (una vuelta cada pausa)")
    tick = acciones_avisos.add_parser("tick", help="una sola vuelta del servicio (runbook)")
    tick.add_argument("--ahora", type=_instante, default=None)
    acciones_avisos.add_parser("prueba", help="mandar un mensaje de prueba con 🧪")

    bot = comandos.add_parser("bot", help="bot de Telegram: sondeo largo y filtro (CMP-57)")
    acciones_bot = bot.add_subparsers(dest="accion", required=True)
    acciones_bot.add_parser("correr", help="recibir y registrar los mensajes (getUpdates)")

    viaje = comandos.add_parser("viaje", help="viajes a tienda (RN-008)")
    acciones_viaje = viaje.add_subparsers(dest="accion", required=True)
    reconsultar = acciones_viaje.add_parser(
        "reconsultar", help="re-consultar la disponibilidad antes de salir (C8)"
    )
    reconsultar.add_argument("--tienda", required=True)

    adquisicion = comandos.add_parser("adquisicion", help="planificador de la parte A (CMP-66)")
    acciones_adquisicion = adquisicion.add_subparsers(dest="accion", required=True)
    tick_a = acciones_adquisicion.add_parser("tick", help="una vuelta del planificador")
    tick_a.add_argument("--ahora", type=_instante, default=None)
    autorizar = acciones_adquisicion.add_parser(
        "autorizar", help="autorizar la pausa de un comercio y reanudarlo"
    )
    autorizar.add_argument("comercio")
    autorizar.add_argument("--quien", default=None)
    acciones_adquisicion.add_parser("estado", help="fase, pausas, trabajos y último latido")

    solicitud = comandos.add_parser("solicitud", help="búsqueda por artículo (parte D, CMP-75)")
    acciones_solicitud = solicitud.add_subparsers(dest="accion", required=True)
    buscar = acciones_solicitud.add_parser("buscar", help="otra búsqueda de una solicitud")
    buscar.add_argument("id", type=_id_solicitud)
    estado_s = acciones_solicitud.add_parser("estado", help="una búsqueda y sus opciones")
    estado_s.add_argument("numero", type=_numero)

    keepa = comandos.add_parser("keepa", help="datos de Amazon que trae Keepa (DEC-359)")
    acciones_keepa = keepa.add_subparsers(dest="accion", required=True)
    borrar = acciones_keepa.add_parser(
        "borrar", help="borrar todos los datos de Keepa al cancelar el servicio (60 días)"
    )
    borrar.add_argument(
        "--confirmar", action="store_true", help="borrar de verdad; sin esto solo cuenta"
    )

    ingesta = comandos.add_parser("ingesta", help="servicio oip-ingesta del Worker (CMP-65)")
    acciones_ingesta = ingesta.add_subparsers(dest="accion", required=True)
    acciones_ingesta.add_parser("servir", help="arrancar oip-ingesta (CTR-24)")
    return analizador


def _servir_con_uvicorn(app: object, host: str, puerto: int) -> None:  # pragma: no cover
    import uvicorn

    uvicorn.run(
        app,  # type: ignore[arg-type]
        host=host,
        port=puerto,
        workers=1,
        proxy_headers=False,
        server_header=False,
        date_header=False,
    )


def _web(
    entorno: Mapping[str, str],
    reloj: Reloj,
    servir: Callable[[object, str, int], None],
    errores: TextIO,
    secretos: Path,
) -> int:
    from oip.configurable.servicio import Configurador
    from oip.configurable.vigente import ConfiguracionVigente
    from oip.persistencia.adquisicion.reanudar import RepositorioReanudarPostgres
    from oip.persistencia.busqueda.alta import RepositorioAltasPostgres
    from oip.persistencia.compras import RepositorioComprasPostgres
    from oip.persistencia.configurable import (
        VARIABLE_URL_CONFIG,
        RepositorioCambiosPostgres,
        crear_motor_config,
    )
    from oip.persistencia.lectura.postgres import ConsultasLecturaPostgres, crear_motor_lectura
    from oip.persistencia.locales import RepositorioLocalesPostgres
    from oip.persistencia.repositorios import ErrorDeConexion
    from oip.web.acceso import Acceso, ErrorAcceso
    from oip.web.ajustes import AjustesWeb, ErrorAjustes
    from oip.web.app import crear_app
    from oip.web.busqueda import dominio_amazon

    try:
        ajustes = AjustesWeb.desde_entorno(entorno)
    except ErrorAjustes as error:
        print(f"oip: {error}", file=errores)  # solo nombres de variables, sin valores
        return 1
    try:
        acceso = Acceso.desde_archivos(secretos, ajustes, reloj)
    except ErrorAcceso as error:
        print(f"oip: {error}", file=errores)  # nombre del archivo, nunca su contenido
        return 1
    try:
        config = cargar_configuracion(ajustes.ruta_config)
    except ErrorConfiguracion:
        print("oip: configuración inválida", file=errores)
        return 1
    except OSError:
        print(f"oip: no se pudo leer la configuración ({ajustes.ruta_config.name})", file=errores)
        return 1
    try:
        motor = crear_motor_lectura(entorno, archivo_secreto=secretos / "oip_lector_password")
        # Sin la conexión de oip_config el tablero funciona igual, pero solo se lee: ni
        # Configuración ni las búsquedas de clientes, las compras o los precios locales se pueden
        # guardar, ni se puede reanudar un comercio.
        escritor = (
            crear_motor_config(entorno, archivo_secreto=secretos / "oip_config_password")
            if (entorno.get(VARIABLE_URL_CONFIG) or "").strip()
            else None
        )
    except ErrorDeConexion as error:
        print(f"oip: {error}", file=errores)  # sin la URL ni la contraseña
        return 1
    consultas = ConsultasLecturaPostgres(motor, config, config.contenido.general.timezone)
    cambios = RepositorioCambiosPostgres(motor, escritor)
    vigente = ConfiguracionVigente(
        cambios.activa, consultas.usar_configuracion, cada_s=_REVISAR_CONFIG_S
    )
    try:
        servir(
            crear_app(
                consultas,
                ajustes,
                acceso,
                reloj,
                zona=config.contenido.general.timezone,
                dominio_amazon=dominio_amazon(config.contenido.retailers.values()),
                configurador=Configurador(cambios, al_guardar=vigente.usar),
                al_dia=vigente.al_dia,
                altas=RepositorioAltasPostgres(escritor),
                compras=RepositorioComprasPostgres(escritor),
                reanudar=RepositorioReanudarPostgres(escritor),
                locales=RepositorioLocalesPostgres(escritor),
            ),
            ajustes.host,
            ajustes.puerto,
        )
    finally:
        cambios.cerrar()
        consultas.cerrar()
    return 0


def _acceso(
    argumentos: argparse.Namespace,
    salida: TextIO,
    errores: TextIO,
    leer_contrasena: Callable[[str], str],
) -> int:
    from oip.web.acceso import ErrorAcceso, generar_token, linea_usuario

    try:
        if argumentos.accion == "contrasena":
            contrasena = leer_contrasena("Contraseña: ")
            if contrasena != leer_contrasena("Repita la contraseña: "):
                print("oip: las contraseñas no coinciden", file=errores)
                return 1
            print(linea_usuario(argumentos.usuario, contrasena), file=salida)
            return 0
        token, linea = generar_token(argumentos.nombre)
    except ErrorAcceso as error:
        print(f"oip: {error}", file=errores)
        return 1
    print(f"Token (se muestra una sola vez): {token}", file=salida)
    print(linea, file=salida)
    return 0


class _ErrorDeArranque(Exception):
    """Un problema al arrancar los comandos de avisos, con su código de salida."""

    def __init__(self, mensaje: str, codigo: int) -> None:
        super().__init__(mensaje)
        self.codigo = codigo


def _configuracion_de_avisos(entorno: Mapping[str, str]) -> Configuracion:
    from oip.avisos.servicio import ErrorArranque, exigir_configuracion_de_avisos

    ruta = (entorno.get("OIP_CONFIG") or "").strip()
    if not ruta:
        raise _ErrorDeArranque("falta la variable de entorno OIP_CONFIG", 2)
    try:
        contenido = cargar_configuracion(Path(ruta)).contenido
    except ErrorConfiguracion:
        raise _ErrorDeArranque("configuración inválida", 1) from None
    except OSError:
        raise _ErrorDeArranque(f"no se pudo leer la configuración ({Path(ruta).name})", 1) from None
    try:
        exigir_configuracion_de_avisos(contenido)
    except ErrorArranque as error:
        raise _ErrorDeArranque(str(error), 2) from None
    return contenido


def _ajustes_de_avisos(entorno: Mapping[str, str], con_tablero: bool) -> dict[str, object]:
    """``OIP_AVISOS_*`` de CTR-20. Un valor inválido sale con 2; el mensaje dice la variable,
    nunca su valor."""
    from urllib.parse import urlsplit

    url = (entorno.get("OIP_AVISOS_URL_TABLERO") or "").strip()
    if con_tablero:
        partes = urlsplit(url)
        if not url:
            raise _ErrorDeArranque("falta la variable de entorno OIP_AVISOS_URL_TABLERO", 2)
        if partes.scheme not in ("http", "https") or not partes.netloc:
            raise _ErrorDeArranque("OIP_AVISOS_URL_TABLERO: se esperaba una URL http o https", 2)
    modo = (entorno.get("OIP_AVISOS_MODO") or "real").strip()
    if modo not in _MODOS:
        raise _ErrorDeArranque("OIP_AVISOS_MODO: se esperaba real o desarrollo", 2)
    texto_pausa = (entorno.get("OIP_AVISOS_PAUSA_S") or "").strip()
    pausa = _PAUSA_S
    if texto_pausa:
        try:
            pausa = float(texto_pausa)
        except ValueError:
            pausa = -1.0
        if not 0 < pausa <= 3600:
            raise _ErrorDeArranque("OIP_AVISOS_PAUSA_S: se esperaban segundos entre 0 y 3600", 2)
    texto_desde = (entorno.get("OIP_AVISOS_DESDE") or "").strip()
    desde = None
    if texto_desde:
        try:
            desde = _instante(texto_desde)
        except argparse.ArgumentTypeError:
            raise _ErrorDeArranque(
                "OIP_AVISOS_DESDE: se esperaba una fecha y hora ISO 8601 con desfase", 2
            ) from None
    return {"url": url, "desarrollo": modo == "desarrollo", "pausa": pausa, "desde": desde}


def _avisos(
    argumentos: argparse.Namespace,
    entorno: Mapping[str, str],
    reloj: Reloj,
    salida: TextIO,
    errores: TextIO,
    secretos: Path,
    fabrica_avisos: FabricaAvisos,
    fabrica_emisor: FabricaEmisor,
    dormir: Callable[[float], None],
    vueltas: int | None,
    fabrica_operativos: FabricaOperativos = _operativos_postgres,
    fabrica_busquedas: FabricaBusquedasAvisos = _busquedas_postgres,
) -> int:
    """``oip avisos correr|tick|prueba`` y ``oip viaje reconsultar`` (CTR-22)."""
    from oip.avisos.servicio import ErrorDeVuelta, Servicio, mensaje_de_prueba
    from oip.avisos.telegram import ErrorTelegram
    from oip.configurable.vigente import ConfiguracionVigente
    from oip.persistencia.avisos import CandadoOcupado, CandadoPerdido
    from oip.persistencia.repositorios import ErrorDeConexion
    from oip.viajes.reconsulta import ReConsultaSinParteA

    envia = argumentos.comando == "avisos"
    try:
        configuracion = _configuracion_de_avisos(entorno)
        if argumentos.comando == "avisos" and argumentos.accion == "prueba":
            emisor = fabrica_emisor(configuracion, secretos)
            envio = emisor.enviar(mensaje_de_prueba())
            codigo = None if envio.entregado else str(envio.codigo_error)
            print(json.dumps({"delivered": envio.entregado, "errorCode": codigo}), file=salida)
            return 0 if envio.entregado else 1
        ajustes = _ajustes_de_avisos(entorno, con_tablero=envia)
        emisor = fabrica_emisor(configuracion, secretos) if envia else _SinEmisor()
        firma = _firma_de_botones(secretos) if envia else None
        repo = fabrica_avisos(entorno, secretos)
    except _ErrorDeArranque as error:
        print(f"oip: {error}", file=errores)
        return error.codigo
    except (ErrorTelegram, ErrorDeConexion) as error:
        print(f"oip: {error}", file=errores)  # sin el token, la URL ni la contraseña
        return 1
    operativos = fabrica_operativos(repo) if envia else None
    # T73: los 🔎 y 🛑 de las búsquedas solo con la configuración "4" (con "3" no hay TAB-30).
    con_busqueda = envia and configuracion.client_search is not None
    busquedas = fabrica_busquedas(repo) if con_busqueda else None
    servicio = Servicio(
        repo.base,
        repo,
        configuracion,
        emisor,  # type: ignore[arg-type]
        ReConsultaSinParteA(),
        configuracion.general.timezone,
        url_tablero=str(ajustes["url"]),
        desarrollo=bool(ajustes["desarrollo"]),
        desde=ajustes["desde"],  # type: ignore[arg-type]
        firma=firma,
        operativos=operativos,  # type: ignore[arg-type]
        busquedas=busquedas,  # type: ignore[arg-type]
    )
    vigente = ConfiguracionVigente(
        repo.base.version_configuracion_activa,  # type: ignore[attr-defined]
        servicio.usar_configuracion,
    )
    try:
        if argumentos.comando == "viaje":
            guardadas = servicio.reconsultar(argumentos.tienda, reloj())
            filas = [
                {"listingId": str(g.publicacion), "ok": g.ok, "errorCode": g.codigo_error}
                for g in guardadas
            ]
            print(json.dumps({"store": argumentos.tienda, "checks": filas}), file=salida)
            return 0
        # Una sola vuelta a la vez sobre la base (T61): `tick` a mano con el servicio activo
        # sale sin tocar nada. `viaje reconsultar` no lo toma: solo agrega una re-consulta.
        with repo.candado() as candado:
            if argumentos.accion == "tick":
                ahora = argumentos.ahora if argumentos.ahora is not None else reloj()
                vigente.al_dia(ahora)
                resultado = servicio.tick(ahora)
                print(
                    json.dumps(
                        {
                            "at": ahora.astimezone(dt.UTC).isoformat(),
                            "decisions": resultado.decisiones,
                            "attempts": resultado.envios,
                            "delivered": resultado.entregados,
                            "trips": resultado.viajes,
                        }
                    ),
                    file=salida,
                )
                return 0
            servicio.correr(
                reloj,
                float(ajustes["pausa"]),  # type: ignore[arg-type]
                dormir=dormir,
                vueltas=vueltas,
                comprobar=candado.comprobar,
                al_dia=vigente.al_dia,
            )
            return 0
    except CandadoOcupado as error:
        print(
            f"oip: {error} (si el servicio está activo, se detiene con "
            "systemctl --user stop oip-avisos antes de correr tick a mano)",
            file=errores,
        )
        return 1
    except CandadoPerdido as error:
        print(f"oip: {error}; se sale para que systemd lo reinicie", file=errores)
        return 1
    except ErrorDeVuelta as error:
        print(f"oip: {error}", file=errores)  # solo los nombres de los pasos
        return 1
    except ErrorRepositorio as error:
        print(f"oip: {error}", file=errores)
        return 1
    finally:
        cerrar = getattr(repo, "cerrar", None)
        if callable(cerrar):
            cerrar()


def _bot(
    entorno: Mapping[str, str],
    reloj: Reloj,
    errores: TextIO,
    secretos: Path,
    fabrica_avisos: FabricaAvisos,
    fabrica_emisor: FabricaEmisor,
    dormir: Callable[[float], None],
    vueltas: int | None,
) -> int:
    """``oip bot correr`` (CMP-57; T62). Con el secreto del token, atiende los botones de los
    avisos (T63): visitas como ``store_visit`` y re-consultas con ``Servicio.reconsultar``."""
    from oip.avisos.bot import AtencionBotones, Bot
    from oip.avisos.servicio import Servicio
    from oip.avisos.telegram import ErrorTelegram
    from oip.persistencia.repositorios import ErrorDeConexion
    from oip.viajes.reconsulta import ReConsultaSinParteA

    try:
        configuracion = _configuracion_de_avisos(entorno)
        ajustes = _ajustes_de_avisos(entorno, con_tablero=False)
        emisor = fabrica_emisor(configuracion, secretos)
        firma = _firma_de_botones(secretos)
        repo = fabrica_avisos(entorno, secretos)
    except _ErrorDeArranque as error:
        print(f"oip: {error}", file=errores)
        return error.codigo
    except (ErrorTelegram, ErrorDeConexion) as error:
        print(f"oip: {error}", file=errores)  # sin el token, la URL ni la contraseña
        return 1
    try:
        botones = None
        if firma is not None:
            servicio = Servicio(
                repo.base,
                repo,
                configuracion,
                _SinEmisor(),  # type: ignore[arg-type]
                ReConsultaSinParteA(),
                configuracion.general.timezone,
                url_tablero=str(ajustes["url"]),
                desarrollo=bool(ajustes["desarrollo"]),
            )
            botones = AtencionBotones(
                firma,
                emisor,  # type: ignore[arg-type]
                repo,
                servicio.reconsultar,
                desarrollo=bool(ajustes["desarrollo"]),
            )
        bot = Bot(emisor, repo, configuracion, botones=botones)  # type: ignore[arg-type]
        bot.correr(reloj, dormir=dormir, vueltas=vueltas)
        return 0
    except ErrorRepositorio as error:
        print(f"oip: {error}; se sale para que systemd lo reinicie", file=errores)
        return 1
    finally:
        cerrar = getattr(repo, "cerrar", None)
        if callable(cerrar):
            cerrar()


def main(
    argv: Sequence[str] | None = None,
    *,
    repositorio: FabricaRepositorio = _repositorio_postgres,
    reloj: Reloj = _reloj_utc,
    salida: TextIO | None = None,
    errores: TextIO | None = None,
    entorno: Mapping[str, str] | None = None,
    servir: Callable[[object, str, int], None] = _servir_con_uvicorn,
    secretos: Path = Path("/run/secrets"),
    leer_contrasena: Callable[[str], str] = getpass.getpass,
    repositorio_avisos: FabricaAvisos = _repositorio_avisos_postgres,
    emisor: FabricaEmisor = _emisor_telegram,
    dormir: Callable[[float], None] = time.sleep,
    vueltas: int | None = None,
    repositorio_adquisicion: FabricaAdquisicion = _repositorio_adquisicion_postgres,
    operativos: FabricaOperativos = _operativos_postgres,
    usuario: Callable[[], str] = getpass.getuser,
    repositorios_ingesta: FabricaIngesta = _repositorios_ingesta_postgres,
    repositorio_busqueda: FabricaBusqueda = _repositorio_busqueda_postgres,
    busquedas: FabricaBusquedasAvisos = _busquedas_postgres,
    motor: FabricaMotor = _motor_postgres,
) -> int:
    """Corre un comando de ``oip``. ``repositorio`` y ``reloj`` se pueden cambiar (pruebas)."""
    fijar_log_de_psycopg()
    salida = sys.stdout if salida is None else salida
    errores = sys.stderr if errores is None else errores
    try:
        argumentos = _analizador().parse_args(argv)
    except SystemExit as fin:
        return 0 if fin.code == 0 else 2
    if argumentos.comando == "web":
        return _web(os.environ if entorno is None else entorno, reloj, servir, errores, secretos)
    if argumentos.comando == "acceso":
        return _acceso(argumentos, salida, errores, leer_contrasena)
    if argumentos.comando == "bot":
        return _bot(
            os.environ if entorno is None else entorno,
            reloj,
            errores,
            secretos,
            repositorio_avisos,
            emisor,
            dormir,
            vueltas,
        )
    if argumentos.comando in ("avisos", "viaje"):
        return _avisos(
            argumentos,
            os.environ if entorno is None else entorno,
            reloj,
            salida,
            errores,
            secretos,
            repositorio_avisos,
            emisor,
            dormir,
            vueltas,
            operativos,
            busquedas,
        )
    if argumentos.comando == "ingesta":
        return _ingesta(
            os.environ if entorno is None else entorno,
            reloj,
            servir,
            errores,
            secretos,
            repositorios_ingesta,
        )
    if argumentos.comando == "keepa":
        return _keepa(
            argumentos.confirmar,
            os.environ if entorno is None else entorno,
            salida,
            errores,
            secretos,
            motor,
        )
    if argumentos.comando == "solicitud":
        return _solicitud(
            argumentos,
            os.environ if entorno is None else entorno,
            reloj,
            salida,
            errores,
            secretos,
            repositorio_busqueda,
        )
    if argumentos.comando == "adquisicion":
        return _adquisicion(
            argumentos,
            os.environ if entorno is None else entorno,
            reloj,
            salida,
            errores,
            secretos,
            repositorio_adquisicion,
            usuario,
        )
    try:
        if argumentos.comando == "evaluacion":
            return _recalcular(argumentos.id, repositorio(), salida)
        instante = argumentos.instante if argumentos.instante is not None else reloj()
        if argumentos.comando == "config" and argumentos.accion == "exportar":
            return _config_exportar(repositorio(), instante, salida, errores)
        if argumentos.comando == "config":
            fijado = argumentos.instante is not None
            return _config_cargar(
                argumentos.archivo,
                repositorio(),
                instante,
                fijado,
                argumentos.tablero,
                salida,
                errores,
            )
        return _cargar(argumentos.archivo, repositorio(), instante, salida, errores)
    except ErrorConfiguracion as error:
        for mensaje in error.errores:
            print(f"oip: configuración inválida: {mensaje}", file=errores)
    except ErrorDeArchivo as error:
        print(f"oip: {error}", file=errores)
    except OSError as error:
        print(f"oip: no se pudo leer el archivo ({type(error).__name__})", file=errores)
    except ErrorRepositorio as error:
        print(f"oip: {error}", file=errores)
    except ErrorEnsamblador as error:
        print(f"oip: {error}", file=errores)
    return 1


def _iso(instante: dt.datetime | None) -> str | None:
    return None if instante is None else instante.astimezone(dt.UTC).isoformat()


def _adquisicion(
    argumentos: argparse.Namespace,
    entorno: Mapping[str, str],
    reloj: Reloj,
    salida: TextIO,
    errores: TextIO,
    secretos: Path,
    fabrica: FabricaAdquisicion,
    usuario: Callable[[], str],
) -> int:
    """``oip adquisicion tick|autorizar|estado`` (CTR-27)."""
    from oip.adquisicion.servicio import ServicioAdquisicion
    from oip.configurable.vigente import ConfiguracionVigente
    from oip.persistencia.repositorios import ErrorDeConexion

    ruta = (entorno.get("OIP_CONFIG") or "").strip()
    if not ruta:
        print("oip: falta la variable de entorno OIP_CONFIG", file=errores)
        return 2
    try:
        configuracion = cargar_configuracion(Path(ruta)).contenido
    except ErrorConfiguracion:
        print("oip: configuración inválida", file=errores)
        return 1
    except OSError:
        print(f"oip: no se pudo leer la configuración ({Path(ruta).name})", file=errores)
        return 1
    if configuracion.acquisition is None:
        print("oip: la parte A necesita schemaVersion 3 (acquisition)", file=errores)
        return 2
    try:
        repo = fabrica(entorno, secretos)
    except ErrorDeConexion as error:
        print(f"oip: {error}", file=errores)  # sin la URL ni la contraseña
        return 1
    servicio = ServicioAdquisicion(repo, configuracion)
    vigente = ConfiguracionVigente(_cambios_sobre(repo).activa, servicio.usar_configuracion)
    try:
        if argumentos.accion == "tick":
            ahora = argumentos.ahora if argumentos.ahora is not None else reloj()
            vigente.al_dia(ahora)
            r = servicio.tick(ahora)
            datos: dict[str, object] = {
                "at": _iso(ahora),
                "swept": r.barridos,
                "paused": list(r.pausados),
                "created": r.creados,
                "workerDown": r.worker_caido,
            }
            print(json.dumps(datos), file=salida)
            return 0
        if argumentos.accion == "autorizar":
            ahora = reloj()
            quien = (argumentos.quien or usuario() or "").strip()
            if not quien:
                print("oip: falta quién autoriza (--quien)", file=errores)
                return 2
            pausa = servicio.autorizar(argumentos.comercio, quien, ahora)
            if pausa is None:
                print(f"oip: {argumentos.comercio} no está en pausa", file=errores)
                return 1
            print(
                json.dumps(
                    {
                        "retailer": pausa.comercio,
                        "startedAt": _iso(pausa.inicio),
                        "authorizedAt": _iso(pausa.autorizada_en),
                        "authorizedBy": pausa.autorizada_por,
                    }
                ),
                file=salida,
            )
            return 0
        ahora = reloj()
        vigente.al_dia(ahora)
        estado = servicio.estado(ahora)
        print(
            json.dumps(
                {
                    "phase": estado.fase,
                    "retailers": [
                        {
                            "retailer": c.comercio,
                            "active": c.activo,
                            "paused": c.en_pausa,
                            "pausedUntil": _iso(c.pausa_hasta),
                            "requestsToday": c.consultas_hoy,
                            "openJobs": c.abiertos,
                        }
                        for c in estado.comercios
                    ],
                    "lastHeartbeat": _iso(estado.ultimo_latido),
                    "pendingNotices": estado.avisos_pendientes,
                }
            ),
            file=salida,
        )
        return 0
    except ErrorRepositorio as error:
        print(f"oip: {error}", file=errores)
        return 1
    finally:
        cerrar = getattr(repo, "cerrar_conexiones", None)
        if callable(cerrar):
            cerrar()


def _keepa(
    confirmar: bool,
    entorno: Mapping[str, str],
    salida: TextIO,
    errores: TextIO,
    secretos: Path,
    fabrica: FabricaMotor,
) -> int:
    """``oip keepa borrar`` (DEC-359; T70)."""
    from oip.persistencia.borrado import METODO_KEEPA, borrar_fuente

    motor = None
    try:
        motor = fabrica(entorno, secretos)
        borrado = borrar_fuente(motor, METODO_KEEPA, confirmar=confirmar)
    except ErrorRepositorio as error:
        print(f"oip: {error}", file=errores)  # sin la URL, la contraseña ni el SQL
        return 1
    finally:
        if motor is not None:
            motor.dispose()
    print(json.dumps(borrado.a_json()), file=salida)
    if not confirmar:
        print("oip: no se borró nada; repita con --confirmar para borrar", file=errores)
    return 0


def _json_busqueda(b: Busqueda, opciones: Sequence[OpcionGuardada]) -> dict[str, object]:
    """``oip solicitud estado`` en JSON: montos como texto, sin el alias del cliente."""
    return {
        "number": b.numero,
        "clientRequestId": str(b.solicitud),
        "items": list(b.items),
        "state": b.estado.value,
        "startedAt": _iso(b.iniciada_en),
        "finishedAt": _iso(b.terminada_en),
        "outcome": None if b.resultado is None else b.resultado.value,
        "retailers": {
            c: {"state": e.value, "text": e.texto} for c, e in (b.comercios or {}).items()
        },
        "options": [
            {
                "position": o.posicion,
                "group": o.grupo.value,
                "recommended": o.recomendada,
                "retailer": o.comercio,
                "storeCode": o.sucursal,
                "total": str(o.total),
                "availability": o.disponibilidad,
                "reason": o.motivo,
            }
            for o in opciones
        ],
    }


def _solicitud(
    argumentos: argparse.Namespace,
    entorno: Mapping[str, str],
    reloj: Reloj,
    salida: TextIO,
    errores: TextIO,
    secretos: Path,
    fabrica: FabricaBusqueda,
) -> int:
    """``oip solicitud buscar|estado`` (CTR-33)."""
    from oip.busqueda.servicio import ServicioBusqueda
    from oip.persistencia.repositorios import ErrorDeConexion

    ruta = (entorno.get("OIP_CONFIG") or "").strip()
    if not ruta:
        print("oip: falta la variable de entorno OIP_CONFIG", file=errores)
        return 2
    try:
        configuracion = cargar_configuracion(Path(ruta)).contenido
    except ErrorConfiguracion:
        print("oip: configuración inválida", file=errores)
        return 1
    except OSError:
        print(f"oip: no se pudo leer la configuración ({Path(ruta).name})", file=errores)
        return 1
    if configuracion.client_search is None or configuracion.acquisition is None:
        print(
            'oip: la búsqueda por artículo necesita schemaVersion "4" (client_search)', file=errores
        )
        return 2
    try:
        repo = fabrica(entorno, secretos)
    except ErrorDeConexion as error:
        print(f"oip: {error}", file=errores)  # sin la URL ni la contraseña
        return 1
    servicio = ServicioBusqueda(repo, None, None, configuracion)
    try:
        if argumentos.accion == "buscar":
            numero = servicio.buscar(argumentos.id, reloj())
            if numero is None:
                print("oip: no hay una solicitud con ese id", file=errores)
                return 1
            print(json.dumps({"number": numero, "state": "BUSCANDO"}), file=salida)
            return 0
        leido = servicio.estado(argumentos.numero)
        if leido is None:
            print(f"oip: no hay una búsqueda {argumentos.numero}", file=errores)
            return 1
        print(json.dumps(_json_busqueda(*leido), ensure_ascii=False), file=salida)
        return 0
    except ErrorRepositorio as error:
        print(f"oip: {error}", file=errores)
        return 1
    finally:
        cerrar = getattr(repo, "cerrar_conexiones", None)
        if callable(cerrar):
            cerrar()


_VARIABLES_INGESTA = ("OIP_INGESTA_HOST", "OIP_INGESTA_PUERTO", "OIP_INGESTA_TICK_S")


def _ingesta(
    entorno: Mapping[str, str],
    reloj: Reloj,
    servir: Callable[[object, str, int], None],
    errores: TextIO,
    secretos: Path,
    fabrica: FabricaIngesta,
) -> int:
    """``oip ingesta servir`` (CTR-27)."""
    from oip.adquisicion.servicio import ServicioAdquisicion
    from oip.configurable.locales import RecalculadorLocal
    from oip.configurable.recalculo import Recalculador
    from oip.configurable.vigente import ConfiguracionVigente
    from oip.ingesta import ErrorToken, leer_token
    from oip.ingesta.app import crear_app
    from oip.ingesta.recepcion import RecepcionIngesta
    from oip.persistencia.repositorios import ErrorDeConexion

    valores = {v: (entorno.get(v) or "").strip() for v in ("OIP_CONFIG", *_VARIABLES_INGESTA)}
    malas = [v for v, t in valores.items() if not t]
    host = valores["OIP_INGESTA_HOST"]
    puerto_texto, tick_texto = valores["OIP_INGESTA_PUERTO"], valores["OIP_INGESTA_TICK_S"]
    if puerto_texto and not (
        puerto_texto.isascii() and puerto_texto.isdigit() and 1 <= int(puerto_texto) <= 65535
    ):
        malas.append("OIP_INGESTA_PUERTO")
    if tick_texto and not (
        tick_texto.isascii() and tick_texto.isdigit() and 1 <= int(tick_texto) <= 3600
    ):
        malas.append("OIP_INGESTA_TICK_S")
    if malas:
        # solo los nombres de las variables, nunca sus valores
        print("oip: variables inválidas o ausentes: " + ", ".join(malas), file=errores)
        return 2
    ruta = Path(valores["OIP_CONFIG"])
    try:
        configuracion = cargar_configuracion(ruta).contenido
    except ErrorConfiguracion:
        print("oip: configuración inválida", file=errores)
        return 1
    except OSError:
        print(f"oip: no se pudo leer la configuración ({ruta.name})", file=errores)
        return 1
    if configuracion.acquisition is None:
        print("oip: la parte A necesita schemaVersion 3 (acquisition)", file=errores)
        return 2
    try:
        token = leer_token(secretos / "oip_ingesta_token")
    except ErrorToken as error:
        print(f"oip: {error}", file=errores)  # nombre del archivo, nunca su contenido
        return 1
    try:
        adquisicion, repo = fabrica(entorno, secretos)
    except ErrorDeConexion as error:
        print(f"oip: {error}", file=errores)  # sin la URL ni la contraseña
        return 1
    servicio = ServicioAdquisicion(adquisicion, configuracion)
    recepcion = RecepcionIngesta(servicio, adquisicion, repo, configuracion)
    busqueda = None
    if configuracion.client_search is not None:  # T73: solo con la configuración "4"
        from oip.busqueda.servicio import ServicioBusqueda

        busqueda = ServicioBusqueda(
            _busqueda_de_ingesta(adquisicion, repo),  # type: ignore[arg-type]
            adquisicion,
            repo,
            configuracion,
        )

    def usar(nueva: ConfiguracionVersionada) -> None:
        # La búsqueda va primero: es la que más pide; si no le sirve, ninguna cambia.
        if busqueda is not None:
            busqueda.usar_configuracion(nueva)
        servicio.usar_configuracion(nueva)
        recepcion.usar_configuracion(nueva.contenido)

    cambios = _cambios_sobre(adquisicion)
    tick = _tick_de_ingesta(
        servicio.tick,
        None if busqueda is None else busqueda.tick,
        configuracion=ConfiguracionVigente(cambios.activa, usar).al_dia,
        locales=RecalculadorLocal(repo, _locales_sobre(repo)).tick,
        recalculo=Recalculador(repo, cambios).tick,
    )
    app = crear_app(recepcion, token, reloj, tick=tick, cada_s=float(tick_texto))
    del token
    try:
        servir(app, host, int(puerto_texto))
    finally:
        for r in (adquisicion, repo):
            cerrar = getattr(r, "cerrar_conexiones", None)
            if callable(cerrar):
                cerrar()
    return 0


def _config_cargar(
    archivo: Path,
    repo: Repositorio,
    cargada_en: dt.datetime,
    fijado: bool,
    tablero: str | None,
    salida: TextIO,
    errores: TextIO,
) -> int:
    """Registra la versión. ``fijado``: ``cargada_en`` viene de ``--instante`` (DEC-288).
    ``tablero``: qué hacer con los valores que Jesús cambió en el tablero y el archivo trae
    distintos (DEC-361): ``conservar``, ``descartar`` o ``None``, que no carga nada y los dice."""
    from oip.configurable import archivo as del_archivo

    configuracion = cargar_configuracion(archivo)
    cambios = _cambios_sobre(repo)
    choque = None
    if tablero != "descartar":
        choque = del_archivo.revisar(cambios, configuracion, cargada_en)
    if choque is not None and tablero is None:
        print("oip: no se cargó: el archivo cambiaría valores del tablero:", file=errores)
        for c in choque.cambios:
            print(f"oip:   {c.nombre}: {c.antes} (el archivo trae {c.despues})", file=errores)
        print(
            "oip: repita con --conservar-tablero para cargarlo sin tocar esos valores, o con "
            "--descartar-tablero para usar solo los del archivo",
            file=errores,
        )
        return 1
    if choque is None:
        version, nueva = repo.guardar_version_configuracion(configuracion, cargada_en=cargada_en)
    else:
        nueva = True
        try:
            version = del_archivo.conservar(
                choque,
                configuracion,
                cargada_en,
                versiones=repo,
                cambios=cambios,
            )
        except ErrorConfiguracion as error:
            print("oip: no se cargó: el archivo no va con los valores del tablero:", file=errores)
            for mensaje in error.errores:
                print(f"oip:   {mensaje}", file=errores)
            print(
                "oip: cambie ese valor en el tablero o en el archivo, o repita con "
                "--descartar-tablero",
                file=errores,
            )
            return 1
    guardada_en = version.cargada_en.astimezone(dt.UTC)
    resultado = {
        "configVersionId": version.id,
        "version": version.configuracion.version,
        "sha256": version.configuracion.sha256,
        "created": nueva,
        "loadedAt": guardada_en.isoformat(),
    }
    print(json.dumps(resultado, ensure_ascii=False), file=salida)
    if fijado and not nueva and guardada_en != cargada_en.astimezone(dt.UTC):
        # DEC-288 b: la versión ya estaba con otro loaded_at; no se mueve (RNF-3).
        print(
            "oip: la versión ya está registrada con otro loaded_at (loadedAt en la salida); "
            "--instante no lo cambia",
            file=errores,
        )
        return 1
    return 0


def _config_exportar(
    repo: Repositorio, instante: dt.datetime, salida: TextIO, errores: TextIO
) -> int:
    activa = repo.version_configuracion_activa(instante)
    if activa is None:
        print("oip: no hay configuración activa a ese instante", file=errores)
        return 1
    guardada = activa.cargada_en.astimezone(dt.UTC).isoformat()
    print(f"# Versión {activa.configuracion.version}, activa desde {guardada}.", file=salida)
    print(texto_de_configuracion(activa.configuracion.contenido), end="", file=salida)
    return 0


def _cargar(
    archivo: Path, repo: Repositorio, instante: dt.datetime, salida: TextIO, errores: TextIO
) -> int:
    version = repo.version_configuracion_activa(instante)
    if version is None:
        print(
            "oip: no hay configuración activa a ese instante; regístrela con oip config cargar",
            file=errores,
        )
        return 1
    try:
        dia_de_carga(instante, version.configuracion.contenido)
    except ValueError as error:
        print(f"oip: {error}", file=errores)
        return 1
    reporte = cargar_archivo(archivo, repo, version, instante)
    print(json.dumps(reporte.a_json(), ensure_ascii=False, indent=2), file=salida)
    return 0


def _recalcular(id_evaluacion: UUID, repo: Repositorio, salida: TextIO) -> int:
    resultado = recalcular(repo, id_evaluacion)
    print(json.dumps(resultado.a_json(), ensure_ascii=False, indent=2), file=salida)
    return 0 if resultado.coincide else 1


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
