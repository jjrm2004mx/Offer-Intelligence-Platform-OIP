#!/usr/bin/env bash
# Regla de salida de los contenedores de la red oip-core (CMP-58; T61; arquitectura §3.6,
# ADR-024; design.md "Egress"). docs/operacion/runbook.md §1.13.
#
#   ~/oip/bin/oip-salida.sh aplicar   # la pone (o la reemplaza); lo hace ExecStartPre de oip-avisos
#   ~/oip/bin/oip-salida.sh mostrar   # la tabla con sus contadores
#   ~/oip/bin/oip-salida.sh quitar    # la quita (vuelta atrás)
#
# Por qué aquí y no en firewalld: con Podman rootless, lo que sale de un contenedor por una red
# puente pasa por el espacio de red rootless del usuario y llega al host por pasta como sockets
# del propio usuario: firewalld no distingue un contenedor de otro ni de los demás programas del
# usuario. La regla va dentro de ese espacio de red (podman unshare --rootless-netns), en la
# cadena forward, y solo toca lo que entra por el puente de oip-core:
#
# - Permite las respuestas (conexiones ya establecidas), lo que va de un contenedor de oip-core a
#   otro y TCP 443 hacia los rangos publicados de Telegram (api.telegram.org). Todo lo demás se
#   rechaza y se cuenta. El DNS de los contenedores (aardvark-dns, en la puerta de enlace de la
#   red) no pasa por forward.
# - Las otras redes del usuario (otras aplicaciones del servidor) no se tocan.
# - El espacio de red rootless se borra cuando no queda ningún contenedor en una red puente; por
#   eso oip-avisos la vuelve a poner en cada arranque (ExecStartPre) y, si no puede, no arranca.
#
# Rangos de Telegram: la lista CIDR que publica Telegram (resources/cidr.txt de su sitio para
# desarrolladores), revisada el 2026-12-15. Si Telegram cambia de rangos, oip-avisos deja de
# entregar (el aviso queda "no entregado" en el tablero) y se actualiza esta lista en un PR.
#
# Variables (solo pruebas): OIP_PODMAN (/usr/bin/podman), OIP_NFT (/usr/sbin/nft), OIP_RED (oip-core).
set -euo pipefail

podman="${OIP_PODMAN:-/usr/bin/podman}"
nft="${OIP_NFT:-/usr/sbin/nft}"
red="${OIP_RED:-oip-core}"
accion="${1:-}"

TELEGRAM_V4="91.105.192.0/23, 91.108.4.0/22, 91.108.8.0/22, 91.108.12.0/22, 91.108.16.0/22,
                     91.108.20.0/22, 91.108.56.0/22, 149.154.160.0/20, 185.76.151.0/24"
TELEGRAM_V6="2001:67c:4e8::/48, 2001:b28:f23c::/48, 2001:b28:f23d::/48, 2001:b28:f23f::/48,
                     2a0a:f280::/32"

en_la_red() {
    "$podman" unshare --rootless-netns "$nft" "$@"
}

case "${accion}" in
aplicar)
    puente="$("$podman" network inspect "${red}" --format '{{.NetworkInterface}}')"
    if [[ ! "${puente}" =~ ^[A-Za-z0-9_.-]{1,15}$ ]]; then
        echo "oip-salida: la red ${red} no tiene una interfaz puente válida" >&2
        exit 1
    fi
    # Una sola transacción de nft: crear la tabla vacía (si no estaba), borrarla y volver a
    # crearla completa. Si algo falla, queda la regla anterior.
    en_la_red -f - <<EOF
table inet oip_salida
delete table inet oip_salida
table inet oip_salida {
	set telegram_v4 {
		type ipv4_addr
		flags interval
		elements = { ${TELEGRAM_V4} }
	}
	set telegram_v6 {
		type ipv6_addr
		flags interval
		elements = { ${TELEGRAM_V6} }
	}
	chain salida {
		type filter hook forward priority filter - 10; policy accept;
		iifname != "${puente}" accept
		oifname "${puente}" accept
		ct state established,related accept
		ip daddr @telegram_v4 tcp dport 443 counter accept
		ip6 daddr @telegram_v6 tcp dport 443 counter accept
		meta l4proto tcp counter reject with tcp reset
		counter reject with icmpx admin-prohibited
	}
}
EOF
    echo "oip-salida: regla puesta en ${red} (${puente}): solo TCP 443 a Telegram"
    ;;
mostrar)
    en_la_red list table inet oip_salida
    ;;
quitar)
    en_la_red delete table inet oip_salida
    echo "oip-salida: regla quitada"
    ;;
*)
    echo "uso: $0 aplicar|mostrar|quitar" >&2
    exit 2
    ;;
esac
