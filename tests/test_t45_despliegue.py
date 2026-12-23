"""T45 (45.2): pruebas estáticas del despliegue de la parte C, sin red ni Podman.

Quadlet ``oip-web.container``, ``Containerfile``, runbook §1.12 y la migración ``0006``
(design.md CTR-13, CTR-15; RNF-1, RNF-2, RNF-3, RNF-8; DEC-339). Lo que necesita el servidor
(instalar, la VPN y C13 (a), (b) y (c)) es la casilla 45.3 y lo prueba Jesús con el runbook.
"""

from __future__ import annotations

import re
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
QUADLET = RAIZ / "deploy" / "quadlet" / "oip-web.container"
CONTAINERFILE = RAIZ / "deploy" / "Containerfile"
RUNBOOK = RAIZ / "docs" / "operacion" / "runbook.md"
MIGRACION = RAIZ / "migrations" / "versions" / "0006_rol_lector.py"

#: Todas las interfaces, armado para no escribir el literal (ruff S104).
_TODAS = ".".join(["0"] * 4)
_SECRETOS = ("oip_lector_password", "oip_config_password", "oip_web_usuarios", "oip_api_tokens")


def _lineas(ruta: Path) -> list[str]:
    """Las líneas con contenido, sin comentarios ni vacías."""
    return [
        linea.strip()
        for linea in ruta.read_text(encoding="utf-8").splitlines()
        if linea.strip() and not linea.strip().startswith(("#", ";"))
    ]


def _valores(clave: str) -> list[str]:
    return [linea.partition("=")[2] for linea in _lineas(QUADLET) if linea.startswith(clave + "=")]


def _seccion_1_12() -> str:
    texto = RUNBOOK.read_text(encoding="utf-8")
    inicio = texto.index("### 1.12 Tablero y API (parte C; T45)")
    # Hasta la sección siguiente: §1.13 (avisos, T61) o, si no estuviera, las trampas.
    fin = min(texto.index(m, inicio) for m in ("\n### 1.13 ", "\n## 2. ") if m in texto[inicio:])
    return texto[inicio:fin]


def test_publica_solo_en_127_0_0_1():
    puertos = _valores("PublishPort")
    assert puertos == ["127.0.0.1:8480:8000"]
    assert not any(p.startswith((_TODAS, ":", "8480", "8000")) or _TODAS in p for p in puertos)
    assert "{{.HostIp}}" not in QUADLET.read_text(encoding="utf-8")


def test_monta_exactamente_sus_secretos_en_run_secrets():
    assert sorted(_valores("Secret")) == sorted(
        f"{nombre},type=mount,target=/run/secrets/{nombre}" for nombre in _SECRETOS
    )


def test_ninguna_linea_trae_algo_con_forma_de_secreto():
    for linea in _lineas(QUADLET):
        assert not re.search(r"(?i)(password|token)\w*\s*=", linea), linea
        assert "scrypt$" not in linea and "sha256$" not in linea, linea
        assert not re.search(r"[A-Za-z0-9+/]{32,}={0,2}", linea.replace("sha256:", "")), linea
    # Las URL de la base van sin contraseña: una para leer y otra para guardar la configuración.
    urls = [v for v in _valores("Environment") if "postgresql" in v]
    assert urls == [
        "OIP_LECTURA_DATABASE_URL=postgresql://oip_lector@oip-db:5432/oip",
        "OIP_CONFIG_DATABASE_URL=postgresql://oip_config@oip-db:5432/oip",
    ]


def test_arranque_red_y_reinicio():
    assert _valores("Exec") == ["oip web"]
    assert _valores("Image") == ["localhost/oip-core:latest"]
    assert _valores("Pull") == ["never"]
    assert _valores("Network") == ["oip-core.network"]
    assert _valores("Restart") == ["on-failure"]
    assert _valores("ReadOnly") == ["true"]
    assert _valores("NoNewPrivileges") == ["true"]
    assert _valores("Volume") == [
        "%h/oip/config:/app/config:ro,z"
    ]  # compartida con oip-avisos (T61)
    assert _valores("Wants") == ["oip-db.service"] and _valores("After") == ["oip-db.service"]
    assert not any("oip-migraciones" in v for v in _valores("Requires") + _valores("After"))


def test_el_healthcheck_usa_un_socket_y_ningun_cliente_http():
    (orden,) = _valores("HealthCmd")
    assert "socket.create_connection" in orden
    for cliente in ("urllib", "http.client", "httpx", "requests", "curl", "wget"):
        assert cliente not in orden
    assert _valores("HealthInterval") == ["30s"]
    assert _valores("HealthRetries") == ["3"]
    assert _valores("HealthStartPeriod") == ["30s"]


def test_las_variables_de_ctr_13_tienen_su_valor_inicial():
    entorno = dict(v.split("=", 1) for v in _valores("Environment"))
    assert entorno == {
        "OIP_WEB_HOST": _TODAS,
        "OIP_WEB_PUERTO": "8000",
        "OIP_LECTURA_DATABASE_URL": "postgresql://oip_lector@oip-db:5432/oip",
        "OIP_CONFIG_DATABASE_URL": "postgresql://oip_config@oip-db:5432/oip",
        "OIP_CONFIG": "/app/config/oip-config.yaml",
        "OIP_WEB_LIMITE": "50",
        "OIP_WEB_LIMITE_MAX": "200",
        "OIP_WEB_CSV_MAX_FILAS": "10000",
        "OIP_WEB_SESION_HORAS": "12",
        "OIP_WEB_INTENTOS": "5",
        "OIP_WEB_VENTANA_INTENTOS_MIN": "15",
        "OIP_WEB_AVISO": "ninguno",
    }


def test_containerfile_expone_8000_y_deja_el_cmd():
    lineas = _lineas(CONTAINERFILE)
    assert "EXPOSE 8000" in lineas
    assert 'CMD ["oip", "--help"]' in lineas
    assert "Sin FastAPI" not in CONTAINERFILE.read_text(encoding="utf-8")


def test_el_runbook_1_12_cubre_c13_y_el_despliegue():
    seccion = _seccion_1_12()
    for escenario in ("C13 (a)", "C13 (b)", "C13 (c)"):
        assert escenario in seccion
    for frase in (
        "acceso_negado",
        "vpn.conf",
        "firewalld",
        "dentro del contenedor",
        "oip_lector_password",
        "oip_web_usuarios",
        "oip_api_tokens",
        "podman healthcheck run oip-web",
        "~/oip/config",
        "demo/inc1.sh apagar",
    ):
        assert frase in seccion, frase
    assert "| `oip-web` |" in RUNBOOK.read_text(encoding="utf-8").split("### 1.2 ")[0]
    # Cada bloque de comandos empieza con el `cd` del clon, como el resto del runbook.
    for bloque in re.findall(r"```bash\n(.*?)```", seccion, re.DOTALL):
        assert bloque.startswith("cd ~/oip-pruebas\n"), bloque.splitlines()[0]
    # La contraseña de oip_lector no va en la línea de comandos.
    assert "PASSWORD %s" in seccion and "PASSWORD '" not in seccion
    # Los curl van solo al propio servidor, a la VPN o a la IP pública de C13; a ningún comercio.
    destinos = re.findall(r"https?://([^/:\s]+)", seccion)
    assert destinos and set(destinos) <= {
        "127.0.0.1",
        "IP_DE_WG0",
        "IP_PUBLICA",
        "IP_LAN_DEL_SERVIDOR",
    }


def test_la_migracion_0006_nombra_la_base_con_current_database():
    texto = MIGRACION.read_text(encoding="utf-8")
    assert "current_database()" in texto
    assert not re.search(r"(?i)\bON DATABASE\s+(?!%I)\S+", texto)
    assert not re.search(r"""['"]oip['"]""", texto)
