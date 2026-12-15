"""T58: gate de egress (design.md §15 "Estáticas" y §16 "Egress").

``scripts/check-egress.sh`` falla si una librería de red se importa fuera de
``src/oip/avisos/telegram.py`` o si ese archivo nombra un host distinto de
``https://api.telegram.org``. Cada prueba arma un árbol temporal; ninguna abre la red.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

RAIZ = Path(__file__).resolve().parents[1]
TELEGRAM = Path("oip/avisos/telegram.py")

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="sin bash")


def gate(directorio: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(  # noqa: S603
        [shutil.which("bash") or "bash", "scripts/check-egress.sh", directorio.as_posix()],
        cwd=RAIZ,
        capture_output=True,
        text=True,
        check=False,
    )


def arbol(tmp_path: Path, archivos: dict[Path | str, str]) -> Path:
    src = tmp_path / "src"
    for ruta, texto in archivos.items():
        destino = src / ruta
        destino.parent.mkdir(parents=True, exist_ok=True)
        destino.write_text(texto, "utf-8")
    return src


TELEGRAM_BIEN = (
    "import ssl\nimport urllib.request\nfrom http.client import HTTPResponse\n"
    'URL_BASE = "https://api.telegram.org"\n'
    "_log.info('x')\n"
)


def test_el_src_real_pasa():
    resultado = gate(RAIZ / "src")
    assert resultado.returncode == 0, resultado.stdout + resultado.stderr
    assert "red fuera de telegram.py" in resultado.stdout


def test_telegram_py_puede_importar_red(tmp_path):
    assert gate(arbol(tmp_path, {TELEGRAM: TELEGRAM_BIEN})).returncode == 0


@pytest.mark.parametrize(
    "linea",
    [
        "import urllib.request",
        "import urllib.request as r",
        "    import urllib.request",
        "from urllib.request import urlopen",
        "from urllib import request",
        "from urllib import parse, request",
        "from urllib import (",
        "import http.client",
        "from http.client import HTTPSConnection",
        "from http import client",
        "import socket",
        "import os, socket",
        "import os as o, ssl",
        "from socket import create_connection",
        "import ssl",
        "from ssl import create_default_context",
        "import requests",
        "import httpx",
        "import aiohttp",
        "import urllib3",
        "import smtplib",
        "from xmlrpc.client import ServerProxy",
        "m = __import__('socket')",
        'm = importlib.import_module("urllib.request")',
        "m = import_module('ssl')",
        # Revisión de seguridad del PR #114: uso por atributo y reexportación.
        "u = urllib.request.urlopen('https://otro.example')",
        "    return urllib.request.Request(url)",
        "c = http.client.HTTPSConnection('otro')",
        "telegram.urllib.request.urlopen(x)",
        "telegram._abrir_por_defecto(Request(otro), 10)",
        "f = telegram.ssl.create_default_context",
        # Imports que no empiezan la línea o siguen en la siguiente.
        "x = 1; import socket",
        "if True: import ssl",
        "try: from socket import socket",
        "import os, \\",
        "from oip.algo import a, \\",
        # Librerías con red o procesos fuera de la primera lista.
        "import asyncio",
        "from asyncio import open_connection",
        "import logging.handlers",
        "from logging.handlers import HTTPHandler",
        "from logging import handlers",
        "import subprocess",
        "import multiprocessing.connection",
        "from multiprocessing import connection",
        "os.system('curl https://otro')",
        "p = os.popen('curl x')",
        "os.execvp('curl', ['curl'])",
        "from os import system",
        "from os import getcwd, popen",
    ],
)
def test_red_fuera_de_telegram_py_falla(tmp_path, linea):
    src = arbol(tmp_path, {TELEGRAM: TELEGRAM_BIEN, "oip/web/otra.py": f"{linea}\n"})
    resultado = gate(src)
    assert resultado.returncode == 1, linea
    assert "oip/web/otra.py" in resultado.stdout
    assert "solo oip/avisos/telegram.py puede importar o usar" in resultado.stderr


def test_un_telegram_py_en_otra_carpeta_no_cuenta(tmp_path):
    src = arbol(tmp_path, {"oip/web/telegram.py": "import urllib.request\n"})
    assert gate(src).returncode == 1


@pytest.mark.parametrize(
    "linea",
    [
        "from urllib.parse import urlsplit",
        "from urllib.parse import quote, urlencode",
        "import urllib.parse",
        "from http import HTTPStatus",
        "# import socket",
        "import socketsitos_propios",
        "from oip.algo import ssl_ok",
        "import sslib",
        "import secrets",
        "x = 'socket'",
        "import urllib",
        "import logging",
        "from logging import getLogger",
        "from os import environ",
        "import os",
        "ruta = os.path.join(a, b)",
        "from oip.avisos import telegram",
        "e = telegram.EmisorTelegram(token, chat)",
        "x = mi_urllib.requestador",
        "# u = urllib.request.urlopen(x)",
        "    # os.system('x')",
    ],
)
def test_lo_que_no_es_red_pasa(tmp_path, linea):
    src = arbol(tmp_path, {TELEGRAM: TELEGRAM_BIEN, "oip/web/otra.py": f"{linea}\n"})
    resultado = gate(src)
    assert resultado.returncode == 0, resultado.stdout + resultado.stderr


@pytest.mark.parametrize(
    "texto",
    [
        'URL = "https://api.telegram.org.evil.example/x"',
        'URL = "https://evil.example/bot"',
        'URL = "http://api.telegram.org"',
        'OTRO = "wss://api.telegram.org"',
        'HOST = "proxy.telegram.org.ru"',
        'HOST = "ejemplo.com"',
        'HOST = "149.154.167.220"',
        "# ver https://core.telegram.org/bots/api",
    ],
)
def test_otro_host_en_telegram_py_falla(tmp_path, texto):
    src = arbol(tmp_path, {TELEGRAM: TELEGRAM_BIEN + texto + "\n"})
    resultado = gate(src)
    assert resultado.returncode == 1, texto
    assert "api.telegram.org" in resultado.stderr


def test_el_telegram_py_real_solo_nombra_api_telegram_org():
    texto = (RAIZ / "src" / TELEGRAM).read_text("utf-8")
    assert set(re.findall(r"[a-z][a-z0-9+.-]*://[^/\"'\s<>)`]*", texto)) == {
        "https://api.telegram.org"
    }


def test_las_reglas_anteriores_siguen(tmp_path):
    src = arbol(tmp_path, {TELEGRAM: TELEGRAM_BIEN, "oip/x.py": "import playwright\n"})
    assert gate(src).returncode == 1
    src = arbol(tmp_path / "b", {"oip/x.py": "u = 'https://www.walmart.com/'\n"})
    assert gate(src).returncode == 1


# --- Módulos puros sin reloj (design.md §15 "Estáticas") ------------------------------

PUROS = [
    *sorted((RAIZ / "src" / "oip" / "viajes").glob("*.py")),
    RAIZ / "src" / "oip" / "avisos" / "__init__.py",
    RAIZ / "src" / "oip" / "avisos" / "decision.py",
    RAIZ / "src" / "oip" / "avisos" / "ventana.py",
    RAIZ / "src" / "oip" / "avisos" / "mensajes.py",
]


@pytest.mark.parametrize("modulo", PUROS, ids=lambda p: p.relative_to(RAIZ).as_posix())
def test_los_modulos_puros_no_leen_el_reloj_ni_la_red(modulo):
    texto = modulo.read_text("utf-8")
    assert not re.search(r"\b(datetime|date)\.(now|today|utcnow)\b|\btime\.time\(", texto)
    assert "telegram" not in re.findall(r"^\s*(?:from|import)\s+(\S+)", texto, re.M)
    assert not re.search(r"^\s*(from|import)\s+oip\.avisos\.telegram\b", texto, re.M)
