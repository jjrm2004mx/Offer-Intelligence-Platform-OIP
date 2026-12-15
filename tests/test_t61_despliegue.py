"""T61 (61.1): pruebas estáticas de ``oip-avisos`` en el servidor, sin red ni Podman.

Quadlet ``oip-avisos.container`` (CMP-58; CTR-20, CTR-21; RNF-8), la regla de salida
``deploy/oip-salida.sh`` (ADR-024; design.md "Egress") y el runbook §1.13. Lo que necesita el
servidor (instalar, el mensaje 🧪 y el primer aviso real) es la casilla 61.2 y lo prueba Jesús con
el runbook. Una prueba arma un "router" con espacios de red de Linux y comprueba que la regla
deja pasar solo TCP 443 a Telegram; solo corre como root con ``ip``, ``nft`` y ``unshare``.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import textwrap
import uuid
from pathlib import Path

import pytest

import test_t23_despliegue as t23
from oip.persistencia.repositorios import url_de_conexion

RAIZ = Path(__file__).resolve().parent.parent
QUADLET = "oip-avisos.container"
SCRIPT = RAIZ / "deploy" / "oip-salida.sh"
RUNBOOK = RAIZ / "docs" / "operacion" / "runbook.md"

_SECRETOS = ("oip_avisos_password", "oip_telegram_token")
#: Lista CIDR que publica Telegram (revisada el 2026-12-15).
TELEGRAM_V4 = {
    "91.105.192.0/23",
    "91.108.4.0/22",
    "91.108.8.0/22",
    "91.108.12.0/22",
    "91.108.16.0/22",
    "91.108.20.0/22",
    "91.108.56.0/22",
    "149.154.160.0/20",
    "185.76.151.0/24",
}
TELEGRAM_V6 = {
    "2001:67c:4e8::/48",
    "2001:b28:f23c::/48",
    "2001:b28:f23d::/48",
    "2001:b28:f23f::/48",
    "2a0a:f280::/32",
}


def _valores(seccion: str, clave: str) -> list[str]:
    return t23._valores(QUADLET, seccion, clave)


# --- Quadlet -----------------------------------------------------------------------------


def test_el_quadlet_es_ini_valido_y_no_publica_puertos():
    secciones = {s for s, _, _ in t23._unidad(QUADLET)}
    assert secciones == {"Unit", "Container", "Service", "Install"}
    assert _valores("Container", "PublishPort") == []
    texto = (t23.QUADLET / QUADLET).read_text(encoding="utf-8")
    assert "PublishPort" not in texto.replace("SIN puertos publicados", "")
    assert t23._TODAS not in texto and "HostIp" not in texto


def test_arranque_red_imagen_y_reinicio():
    assert _valores("Container", "ContainerName") == ["oip-avisos"]
    assert _valores("Container", "Exec") == ["oip avisos correr"]
    assert _valores("Container", "Image") == ["localhost/oip-core:latest"]
    assert _valores("Container", "Pull") == ["never"]
    assert _valores("Container", "Network") == ["oip-core.network"]
    assert _valores("Container", "ReadOnly") == ["true"]
    assert _valores("Container", "NoNewPrivileges") == ["true"]
    assert _valores("Container", "Volume") == ["%h/oip/config:/app/config:ro,Z"]
    assert _valores("Unit", "Wants") == ["oip-db.service"]
    assert _valores("Unit", "After") == ["oip-db.service"]
    assert _valores("Service", "Restart") == ["on-failure"]
    # Un error de configuración (código 2: chat_id 0, esquema "1") no se reintenta en bucle.
    assert _valores("Service", "RestartPreventExitStatus") == ["2"]
    assert _valores("Service", "RestartSec") == ["30"]
    assert _valores("Install", "WantedBy") == ["default.target"]
    assert not any("oip-migraciones" in v for v in _valores("Unit", "Requires"))


def test_la_regla_de_salida_se_pone_antes_de_arrancar():
    # ExecStartPre que falla = el contenedor no arranca (systemd): sin regla, sin servicio.
    assert _valores("Service", "ExecStartPre") == ["%h/oip/bin/oip-salida.sh aplicar"]
    assert not any(v.startswith("-") for v in _valores("Service", "ExecStartPre"))


def test_monta_exactamente_sus_dos_secretos_en_run_secrets():
    assert sorted(_valores("Container", "Secret")) == sorted(
        f"{n},type=mount,target=/run/secrets/{n}" for n in _SECRETOS
    )


def test_las_variables_de_ctr_20_tienen_su_valor_inicial():
    entorno = t23._entorno(QUADLET)
    assert entorno == {
        "OIP_DATABASE_URL": "postgresql://oip_avisos@oip-db:5432/oip",
        "OIP_CONFIG": "/app/config/oip-config.yaml",
        "OIP_AVISOS_PAUSA_S": "30",
        "OIP_AVISOS_MODO": "real",
        "OIP_AVISOS_URL_TABLERO": "http://127.0.0.1:8480",
    }
    # OIP_AVISOS_DESDE va en el drop-in que el runbook escribe una sola vez (no en el Quadlet:
    # su valor es el momento de la instalación).
    assert "OIP_AVISOS_DESDE" not in entorno


def test_la_url_va_sin_contrasena_y_la_acepta_la_conexion(tmp_path):
    secreto = tmp_path / "oip_avisos_password"
    secreto.write_text("x" * 12, encoding="utf-8")
    url_texto = t23._entorno(QUADLET)["OIP_DATABASE_URL"]
    url = url_de_conexion({"OIP_DATABASE_URL": url_texto}, archivo_secreto=secreto)
    assert (url.username, url.host, url.port, url.database) == ("oip_avisos", "oip-db", 5432, "oip")
    assert ":" not in url_texto.split("//", 1)[1].split("@", 1)[0]


def test_ninguna_linea_trae_algo_con_forma_de_secreto():
    for _, clave, valor in t23._unidad(QUADLET):
        linea = f"{clave}={valor}"
        assert not re.search(r"(?i)(password|token)\w*\s*=", linea), linea
        assert not re.search(r"\d{6,}:[A-Za-z0-9_-]{20,}", linea), linea  # forma de token de bot
        assert not re.search(r"[A-Za-z0-9+/]{32,}={0,2}", linea), linea


@pytest.mark.skipif(shutil.which("git") is None, reason="sin git")
def test_git_aplica_eol_lf_a_lo_que_se_copia_a_rocky():
    archivos = ["deploy/quadlet/oip-avisos.container", "deploy/oip-salida.sh"]
    salida = subprocess.run(  # noqa: S603
        ["git", "check-attr", "eol", "--", *archivos],  # noqa: S607
        cwd=RAIZ,
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    if salida.returncode != 0:
        pytest.skip("no es un clon de git")
    assert salida.stdout.splitlines() == [f"{a}: eol: lf" for a in archivos]
    for archivo in archivos:
        assert b"\r" not in (RAIZ / archivo).read_bytes(), archivo


# --- Regla de salida (deploy/oip-salida.sh) ------------------------------------------------

_PODMAN_FALSO = """#!/bin/sh
printf '%s\\n' "$*" >> "$REGISTRO"
case "$1" in
    network) printf '%s\\n' "$PUENTE" ;;
    unshare) shift 2; exec "$@" ;;
esac
"""
_NFT_FALSO = """#!/bin/sh
printf 'nft %s\\n' "$*" >> "$REGISTRO"
if [ "$1" = "-f" ]; then cat > "$REGLAS"; fi
"""


@pytest.fixture
def salida(tmp_path):
    """Corre ``oip-salida.sh`` con ``podman`` y ``nft`` falsos. Devuelve una función
    ``(argumentos, puente) -> (código, salida, error, llamadas, reglas)``."""
    if shutil.which("bash") is None:
        pytest.skip("sin bash")
    podman = tmp_path / "podman"
    podman.write_text(_PODMAN_FALSO, encoding="utf-8")
    nft = tmp_path / "nft"
    nft.write_text(_NFT_FALSO, encoding="utf-8")
    for archivo in (podman, nft):
        archivo.chmod(0o755)
    registro, reglas = tmp_path / "registro", tmp_path / "reglas"

    def correr(*argumentos: str, puente: str = "podman1"):
        for archivo in (registro, reglas):
            archivo.unlink(missing_ok=True)
        resultado = subprocess.run(  # noqa: S603
            ["bash", str(SCRIPT), *argumentos],  # noqa: S607
            env={
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "OIP_PODMAN": str(podman),
                "OIP_NFT": str(nft),
                "REGISTRO": str(registro),
                "REGLAS": str(reglas),
                "PUENTE": puente,
            },
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        llamadas = registro.read_text(encoding="utf-8").splitlines() if registro.exists() else []
        texto = reglas.read_text(encoding="utf-8") if reglas.exists() else ""
        return resultado.returncode, resultado.stdout, resultado.stderr, llamadas, texto

    return correr


def test_el_script_es_bash_valido_y_se_detiene_al_primer_fallo():
    if shutil.which("bash") is None:
        pytest.skip("sin bash")
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True, timeout=30)  # noqa: S603, S607
    texto = SCRIPT.read_text(encoding="utf-8")
    assert texto.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in texto


def _elementos(reglas: str, conjunto: str) -> set[str]:
    (cuerpo,) = re.findall(rf"set {conjunto} {{.*?elements = {{(.*?)}}", reglas, re.S)
    return {e.strip() for e in cuerpo.split(",")}


def test_aplicar_pone_la_regla_en_el_espacio_de_red_rootless(salida):
    codigo, out, _, llamadas, reglas = salida("aplicar")
    assert codigo == 0, out
    assert llamadas == [
        "network inspect oip-core --format {{.NetworkInterface}}",
        f"unshare --rootless-netns {Path(llamadas[1].split()[2])} -f -",
        "nft -f -",
    ]
    assert "solo TCP 443 a Telegram" in out
    # Una sola transacción que reemplaza la tabla (se puede correr en cada arranque).
    assert reglas.splitlines()[:3] == [
        "table inet oip_salida",
        "delete table inet oip_salida",
        "table inet oip_salida {",
    ]
    assert _elementos(reglas, "telegram_v4") == TELEGRAM_V4
    assert _elementos(reglas, "telegram_v6") == TELEGRAM_V6


def test_la_cadena_solo_deja_pasar_tcp_443_a_telegram_desde_oip_core(salida):
    _, _, _, _, reglas = salida("aplicar", puente="podman7")
    (cadena,) = re.findall(r"chain salida {\n(.*?)\n\t}", reglas, re.S)
    lineas = [li.strip() for li in cadena.splitlines()]
    assert lineas == [
        "type filter hook forward priority filter - 10; policy accept;",
        'iifname != "podman7" accept',  # otras redes del usuario: no se tocan
        'oifname "podman7" accept',  # entre contenedores de oip-core
        "ct state established,related accept",
        "ip daddr @telegram_v4 tcp dport 443 counter accept",
        "ip6 daddr @telegram_v6 tcp dport 443 counter accept",
        "meta l4proto tcp counter reject with tcp reset",
        "counter reject with icmpx admin-prohibited",
    ]


@pytest.mark.parametrize("puente", ["", "podman1; drop", 'a"b', "x" * 16, "$(id)"])
def test_un_puente_raro_no_llega_a_nft(salida, puente):
    codigo, _, err, llamadas, reglas = salida("aplicar", puente=puente)
    assert codigo == 1
    assert "interfaz puente válida" in err
    assert not any(c.startswith(("unshare", "nft")) for c in llamadas)
    assert reglas == ""


def test_mostrar_quitar_y_uso(salida):
    codigo, _, _, llamadas, _ = salida("mostrar")
    assert codigo == 0 and llamadas[-1] == "nft list table inet oip_salida"
    codigo, out, _, llamadas, _ = salida("quitar")
    assert codigo == 0 and llamadas[-1] == "nft delete table inet oip_salida"
    assert "regla quitada" in out
    for argumentos in ((), ("borrar",)):
        codigo, _, err, llamadas, _ = salida(*argumentos)
        assert codigo == 2 and "uso:" in err and llamadas == []


def _puede_crear_espacios_de_red() -> bool:
    if os.geteuid() != 0:
        return False
    return all(shutil.which(h) for h in ("ip", "nft", "bash", "python3"))


def _reglas_reales(tmp_path: Path, puente: str) -> Path:
    """El script con ``podman`` falso que ejecuta ``nft`` de verdad en el espacio de red
    actual."""
    podman = tmp_path / "podman-real"
    podman.write_text(
        textwrap.dedent(f"""\
            #!/bin/sh
            case "$1" in
                network) echo {puente} ;;
                unshare) shift 2; exec "$@" ;;
            esac
            """),
        encoding="utf-8",
    )
    podman.chmod(0o755)
    return podman


@pytest.mark.skipif(not _puede_crear_espacios_de_red(), reason="requiere root, ip y nft")
def test_la_regla_de_verdad_deja_pasar_solo_tcp_443_a_telegram(tmp_path):
    """Un "router" (el espacio de red rootless) con el puente ``podman1``, un "contenedor"
    detrás y un "internet" con una dirección de Telegram y ``1.1.1.1``, escuchando en 443 y 80."""
    sufijo = uuid.uuid4().hex[:6]
    r, c, o = (f"t61{n}{sufijo}" for n in "rco")
    podman = _reglas_reales(tmp_path, "podman1")
    servidor = textwrap.dedent("""\
        import socket, threading, time
        def srv(a, p):
            s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            s.bind((a, p)); s.listen()
            while True: s.accept()[0].close()
        for a in ("149.154.167.220", "1.1.1.1"):
            for p in (443, 80): threading.Thread(target=srv, args=(a, p), daemon=True).start()
        time.sleep(60)
        """)
    cliente = textwrap.dedent("""\
        import socket, sys
        try:
            socket.create_connection((sys.argv[1], int(sys.argv[2])), 3).close(); print("conecta")
        except OSError:
            print("negada")
        """)
    guion = textwrap.dedent(f"""\
        set -e
        for n in {r} {c} {o}; do ip netns add $n; done
        ip netns exec {r} sysctl -qw net.ipv4.ip_forward=1
        ip netns exec {r} ip link add podman1 type bridge
        ip netns exec {r} ip addr add 10.89.0.1/24 dev podman1
        ip netns exec {r} ip link set podman1 up
        ip link add c0{sufijo} netns {c} type veth peer name rc{sufijo} netns {r}
        ip netns exec {r} ip link set rc{sufijo} master podman1 up
        ip netns exec {c} ip addr add 10.89.0.2/24 dev c0{sufijo}
        ip netns exec {c} ip link set c0{sufijo} up
        ip netns exec {c} ip route add default via 10.89.0.1
        ip link add ro{sufijo} netns {r} type veth peer name o0{sufijo} netns {o}
        ip netns exec {r} ip addr add 192.0.2.1/24 dev ro{sufijo}
        ip netns exec {r} ip link set ro{sufijo} up
        ip netns exec {o} ip addr add 192.0.2.2/24 dev o0{sufijo}
        ip netns exec {o} ip link set o0{sufijo} up
        ip netns exec {o} ip link set lo up
        ip netns exec {o} ip addr add 149.154.167.220/32 dev lo
        ip netns exec {o} ip addr add 1.1.1.1/32 dev lo
        ip netns exec {r} ip route add 149.154.167.220/32 via 192.0.2.2
        ip netns exec {r} ip route add 1.1.1.1/32 via 192.0.2.2
        ip netns exec {o} ip route add 10.89.0.0/24 via 192.0.2.1
        ip netns exec {o} python3 -c '{servidor}' > /dev/null 2>&1 &
        srv=$!
        trap 'kill $srv' EXIT
        sleep 1
        p() {{ ip netns exec {c} python3 -c '{cliente}' "$1" "$2"; }}
        echo "antes $(p 1.1.1.1 443)"
        ip netns exec {r} env OIP_PODMAN={podman} bash {SCRIPT} aplicar > /dev/null
        ip netns exec {r} env OIP_PODMAN={podman} bash {SCRIPT} aplicar > /dev/null
        echo "telegram-443 $(p 149.154.167.220 443)"
        echo "otro-443 $(p 1.1.1.1 443)"
        echo "telegram-80 $(p 149.154.167.220 80)"
        """)
    try:
        resultado = subprocess.run(  # noqa: S603
            ["bash", "-c", guion],  # noqa: S607
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
    finally:
        for n in (r, c, o):
            subprocess.run(["ip", "netns", "del", n], capture_output=True, check=False)  # noqa: S603, S607
    if resultado.returncode != 0 and "Operation not permitted" in resultado.stderr:
        pytest.skip("este entorno no deja crear espacios de red")
    assert resultado.returncode == 0, resultado.stderr
    assert resultado.stdout.splitlines() == [
        "antes conecta",
        "telegram-443 conecta",
        "otro-443 negada",
        "telegram-80 negada",
    ]


# --- Runbook §1.13 -------------------------------------------------------------------------


def _seccion_1_13() -> str:
    return t23._seccion("### 1.13 Avisos por Telegram (parte C; T61)")


def test_cada_bloque_de_1_13_empieza_en_el_clon_y_sin_la_plantilla_hostip():
    seccion = _seccion_1_13()
    bloques = t23._bloques(seccion)
    assert len(bloques) >= 12
    for bloque in bloques:
        assert bloque.splitlines()[0] == t23.DESDE_EL_CLON, bloque
    assert "HostIp" not in seccion


def test_1_13_cubre_el_despliegue_de_la_tarea():
    seccion = _seccion_1_13()
    for frase in (
        "0007_avisos_y_viajes",  # MIG-0007 aplicada
        "podman secret create oip_avisos_password -",
        "ALTER ROLE oip_avisos LOGIN PASSWORD %s",
        "podman secret create oip_telegram_token -",
        "~/oip/bin/oip-salida.sh aplicar",
        "chat_id",
        "stores",
        "oip avisos prueba",
        "🧪",
        "OIP_AVISOS_DESDE",
        "cp deploy/quadlet/oip-avisos.container ~/.config/containers/systemd/",
        "systemctl --user start oip-avisos",
        "systemctl --user stop oip-avisos",
        "ALTER ROLE oip_avisos NOLOGIN",
        "pg_try_advisory_lock",
        "ya está corriendo",
        "podman port oip-avisos",
    ):
        assert frase in seccion, frase
    # La contraseña va como parámetro, nunca interpolada.
    assert "PASSWORD '" not in seccion
    # El token se lee sin eco y no queda en una variable al terminar.
    (bloque,) = [b for b in t23._bloques(seccion) if "oip_telegram_token -" in b]
    assert "read -rsp" in bloque and "unset T" in bloque and "echo $T" not in bloque
    # OIP_AVISOS_DESDE se escribe una sola vez: si ya existe, no se toca.
    (bloque,) = [b for b in t23._bloques(seccion) if "desde.conf" in b]
    assert 'if [ ! -e "$d/desde.conf" ]; then' in bloque
    assert bloque.index("desde.conf") < bloque.index("systemctl --user start oip-avisos")
    # La regla se pone y se prueba antes del mensaje de prueba y del arranque.
    assert (
        seccion.index("oip-salida.sh aplicar")
        < seccion.index("oip avisos prueba")
        < seccion.index("systemctl --user start oip-avisos")
    )
    assert "| `oip-avisos` |" in RUNBOOK.read_text(encoding="utf-8").split("### 1.2 ")[0]


def test_1_13_solo_habla_con_telegram_y_no_consulta_comercios():
    seccion = _seccion_1_13()
    destinos = set(re.findall(r"https?://([^/:\s\"']+)", seccion))
    assert destinos <= {"api.telegram.org", "127.0.0.1", "IP_DE_WG0"}
    conexiones = re.findall(r'\(\("?([\w.]+)"?, (\d+)\)', seccion) + re.findall(
        r'\("([\w.]+)", (\d+)\)', seccion
    )
    assert conexiones
    assert {h for h, _ in conexiones} <= {"api.telegram.org", "1.1.1.1"}
    for bloque in t23._bloques(seccion):
        assert not re.search(r"\b(curl|wget)\b", bloque), bloque


def test_1_13_no_trae_secretos_y_la_evidencia_cuenta_sus_dos_secretos():
    seccion = _seccion_1_13()
    assert not re.search(r"\d{6,}:[A-Za-z0-9_-]{20,}", seccion)  # forma de token de bot
    assert not re.search(r"postgresql(\+psycopg)?://[^@\s/]+:[^@\s/]+@", seccion)
    (bloque,) = [b for b in t23._bloques(seccion) if "for s in" in b]
    assert "for s in oip_avisos_password oip_telegram_token; do" in bloque
    assert bloque.count("grep -cF -f") == 2
