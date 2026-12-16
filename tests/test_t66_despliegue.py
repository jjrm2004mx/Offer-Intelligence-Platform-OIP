"""T66 (66.2): pruebas estáticas de ``oip-ingesta`` en el servidor, sin red ni Podman.

Quadlet ``oip-ingesta.container`` (CMP-73; CTR-24, CTR-27; RNF-8; DEC-178, DEC-349 5), el perfil
``solo-base`` de ``deploy/oip-salida.sh`` (sin Telegram: ``oip-ingesta`` no sale a Internet) y el
runbook §1.16. La instalación en Rocky es la casilla 66.2 y sigue el runbook.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

import test_t23_despliegue as t23
from oip.persistencia.repositorios import url_de_conexion
from test_t61_despliegue import _SUBREDES, salida  # noqa: F401 (fixture)

RAIZ = Path(__file__).resolve().parent.parent
QUADLET = "oip-ingesta.container"
RUNBOOK = RAIZ / "docs" / "operacion" / "runbook.md"
_SECRETOS = ("oip_ingesta_password", "oip_ingesta_token")


def _valores(seccion: str, clave: str) -> list[str]:
    return t23._valores(QUADLET, seccion, clave)


def _seccion_116() -> str:
    texto = RUNBOOK.read_text(encoding="utf-8")
    inicio = texto.index("### 1.16 ")
    return texto[inicio : texto.index("## 2. Trampas conocidas", inicio)]


def test_publica_solo_127_0_0_1_8481():
    assert _valores("Container", "PublishPort") == ["127.0.0.1:8481:8481"]
    assert t23._entorno(QUADLET)["OIP_INGESTA_PUERTO"] == "8481"


def test_arranque_red_imagen_y_reinicio():
    assert _valores("Container", "ContainerName") == ["oip-ingesta"]
    assert _valores("Container", "Exec") == ["oip ingesta servir"]
    assert _valores("Container", "Image") == ["localhost/oip-core:latest"]
    assert _valores("Container", "Pull") == ["never"]
    assert _valores("Container", "Network") == ["oip-core.network"]
    assert _valores("Container", "ReadOnly") == ["true"]
    assert _valores("Container", "NoNewPrivileges") == ["true"]
    assert _valores("Container", "DropCapability") == ["all"]
    assert _valores("Container", "RunInit") == ["true"]
    assert _valores("Container", "Volume") == ["%h/oip/config:/app/config:ro,z"]
    assert _valores("Service", "RestartPreventExitStatus") == ["2"]
    assert _valores("Install", "WantedBy") == ["default.target"]


def test_la_regla_sin_internet_se_pone_en_cada_arranque():
    assert _valores("Service", "ExecStartPost") == [
        "%h/oip/bin/oip-salida.sh aplicar oip-ingesta solo-base"
    ]


def test_monta_exactamente_sus_dos_secretos():
    assert sorted(_valores("Container", "Secret")) == sorted(
        f"{n},type=mount,target=/run/secrets/{n}" for n in _SECRETOS
    )


def test_variables_de_ctr_27_y_url_sin_contrasena(tmp_path):
    entorno = t23._entorno(QUADLET)
    assert entorno == {
        "OIP_INGESTA_HOST": "0.0.0.0",  # noqa: S104 (dentro del contenedor)
        "OIP_INGESTA_PUERTO": "8481",
        "OIP_INGESTA_TICK_S": "60",
        "OIP_DATABASE_URL": "postgresql://oip_ingesta@oip-db:5432/oip",
        "OIP_CONFIG": "/app/config/oip-config.yaml",
    }
    secreto = tmp_path / "oip_ingesta_password"
    secreto.write_text("x" * 12, encoding="utf-8")
    url = url_de_conexion(entorno, archivo_secreto=secreto)
    assert (url.username, url.host, url.database) == ("oip_ingesta", "oip-db", "oip")


def test_ninguna_linea_trae_algo_con_forma_de_secreto():
    for _, clave, valor in t23._unidad(QUADLET):
        linea = f"{clave}={valor}"
        assert not re.search(r"(?i)(password|token)\w*\s*=", linea), linea
        assert not re.search(r"[A-Za-z0-9+/]{32,}={0,2}", linea), linea


def test_solo_base_deja_salir_solo_a_oip_db_y_al_dns(salida):  # noqa: F811
    codigo, out, err, llamadas, reglas = salida("aplicar", "oip-ingesta", "solo-base")
    assert codigo == 0, err
    assert "solo oip-db y DNS" in out
    assert "telegram" not in reglas
    (cadena,) = re.findall(r"chain salida {\n(.*?)\n\t}", reglas, re.S)
    assert [li.strip() for li in cadena.splitlines()] == [
        "type filter hook output priority filter; policy accept;",
        'oifname "lo" accept',
        "ct state established,related accept",
        "ip daddr 10.89.0.1 udp dport 53 accept",
        "ip daddr 10.89.0.1 tcp dport 53 accept",
        "ip daddr 10.89.0.0/24 tcp dport 5432 accept",
        "meta l4proto tcp counter reject with tcp reset",
        "counter reject with icmpx admin-prohibited",
    ]
    assert [c for c in llamadas if c.startswith("nft")] == [
        "nft -f -",
        "nft list chain inet oip_salida salida",
    ]


@pytest.mark.parametrize(
    "argumentos",
    [("aplicar", "oip-ingesta", "otro"), ("aplicar", "oip-ingesta", "solo-base", "extra")],
)
def test_un_perfil_desconocido_no_toca_nada(salida, argumentos):  # noqa: F811
    codigo, _, err, llamadas, _ = salida(*argumentos)
    assert codigo == 2 and llamadas == []
    assert "uso:" in err


def test_el_perfil_por_omision_sigue_siendo_el_de_telegram(salida):  # noqa: F811
    _, out, _, _, reglas = salida("aplicar", "oip-avisos")
    assert "telegram_v4" in reglas and "Telegram" in out
    _, _, _, _, explicito = salida("aplicar", "oip-avisos", "telegram")
    assert explicito == reglas


def test_1_16_revisa_el_puerto_instala_y_no_consulta_comercios():
    seccion = _seccion_116()
    for paso in (
        "ss -ltn | grep -c ':8481 '",
        "podman secret create oip_ingesta_password -",
        "podman secret create oip_ingesta_token",
        "shred -u ~/oip-ingesta.token",
        "cp deploy/quadlet/oip-ingesta.container ~/.config/containers/systemd/",
        "~/oip/bin/oip-salida.sh mostrar oip-ingesta",
        "1.1.1.1",
    ):
        assert paso in seccion, paso
    assert (
        re.search(r"(homedepot|walmart|target|bestbuy|gamestop|nintendo|amazon)\.com", seccion)
        is None
    )
    # cada bloque de bash empieza en el clon
    for bloque in re.findall(r"```bash\n(.*?)```", seccion, re.S):
        assert bloque.startswith("cd ~/oip-pruebas\n"), bloque[:40]
