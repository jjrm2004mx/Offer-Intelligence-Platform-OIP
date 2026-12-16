#!/usr/bin/env bash
# Regla de salida de oip-avisos y oip-bot (CMP-58, CMP-57; T61, T62; arquitectura §3.6,
# ADR-024; design.md "Egress"). docs/operacion/runbook.md §1.13 y §1.14.
#
#   ~/oip/bin/oip-salida.sh aplicar oip-avisos   # la pone; lo hace ExecStartPost de oip-avisos
#   ~/oip/bin/oip-salida.sh aplicar oip-bot      # lo mismo para oip-bot (ExecStartPost)
#   ~/oip/bin/oip-salida.sh mostrar oip-avisos   # la tabla con sus contadores
#   ~/oip/bin/oip-salida.sh aplicar oip-ingesta solo-base   # T66: sin Telegram (ExecStartPost)
#
# Por qué aquí y no en firewalld: con Podman rootless, lo que sale de un contenedor llega al host
# por pasta como conexiones del propio usuario: firewalld no distingue un contenedor de otro ni
# de las demás aplicaciones del servidor. La regla va en el espacio de red **del propio
# contenedor** (cadena output), que es suyo y dura lo mismo que él: no toca el espacio de red
# rootless compartido ni a las otras aplicaciones, y se vuelve a poner en cada arranque. El
# contenedor corre como el usuario oip (uid 10001) sin capacidades: no la puede quitar.
#
# Deja salir solo: lo local, las respuestas, el DNS de la red (aardvark-dns en la puerta de
# enlace, puerto 53), oip-db (TCP 5432 en la subred de oip-core) y TCP 443 hacia los rangos
# publicados de Telegram (api.telegram.org). Todo lo demás se rechaza y se cuenta.
#
# Perfil (tercer argumento): "telegram" (por omisión: oip-avisos, oip-bot) o "solo-base"
# (oip-ingesta, T66): lo mismo **sin** Telegram. oip-ingesta solo responde al Worker por el
# puerto publicado (las respuestas salen por "established") y habla con oip-db: nunca abre una
# conexión hacia Internet, así que Rocky sigue sin poder consultar comercios (DEC-349 5).
#
# Rangos de Telegram: la lista CIDR que publica Telegram (resources/cidr.txt de su sitio para
# desarrolladores), revisada el 2026-12-15. Si Telegram cambia de rangos, oip-avisos deja de
# entregar (el aviso queda "no entregado" en el tablero) y se actualiza esta lista en un PR.
#
# Variables (solo pruebas): OIP_PODMAN (/usr/bin/podman), OIP_NFT (/usr/sbin/nft),
# OIP_NSENTER (/usr/bin/nsenter), OIP_RED (oip-core).
set -euo pipefail

podman="${OIP_PODMAN:-/usr/bin/podman}"
nft="${OIP_NFT:-/usr/sbin/nft}"
nsenter="${OIP_NSENTER:-/usr/bin/nsenter}"
red="${OIP_RED:-oip-core}"
accion="${1:-}"
contenedor="${2:-}"
perfil="${3:-telegram}"

TELEGRAM_V4="91.105.192.0/23, 91.108.4.0/22, 91.108.8.0/22, 91.108.12.0/22, 91.108.16.0/22,
                     91.108.20.0/22, 91.108.56.0/22, 149.154.160.0/20, 185.76.151.0/24"
TELEGRAM_V6="2001:67c:4e8::/48, 2001:b28:f23c::/48, 2001:b28:f23d::/48, 2001:b28:f23f::/48,
                     2a0a:f280::/32"

_IPV4='(25[0-5]|2[0-4][0-9]|1[0-9][0-9]|[1-9]?[0-9])'
_IPV4="${_IPV4}\.${_IPV4}\.${_IPV4}\.${_IPV4}"

if [[ "${accion}" != "aplicar" && "${accion}" != "mostrar" ]] || [[ -z "${contenedor}" ]] \
    || [[ "${perfil}" != "telegram" && "${perfil}" != "solo-base" ]] || [[ $# -gt 3 ]]; then
    echo "uso: $0 aplicar|mostrar <contenedor> [telegram|solo-base]" >&2
    exit 2
fi
if [[ ! "${contenedor}" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]{0,62}$ ]]; then
    echo "oip-salida: nombre de contenedor no válido" >&2
    exit 2
fi

pid="$("$podman" inspect --format '{{.State.Pid}}' "${contenedor}")"
if [[ ! "${pid}" =~ ^[1-9][0-9]*$ ]]; then
    echo "oip-salida: ${contenedor} no está corriendo" >&2
    exit 1
fi

en_su_red() {
    "$podman" unshare "$nsenter" -t "${pid}" -n "$nft" "$@"
}

if [[ "${accion}" == "mostrar" ]]; then
    en_su_red list table inet oip_salida
    exit 0
fi

subredes="$("$podman" network inspect "${red}" \
    --format '{{range .Subnets}}{{.Subnet}} {{.Gateway}} {{end}}')"
read -r subred puerta _ <<< "${subredes}"
if [[ ! "${subred:-}" =~ ^${_IPV4}/([0-9]|[12][0-9]|3[0-2])$ ]] \
    || [[ ! "${puerta:-}" =~ ^${_IPV4}$ ]]; then
    echo "oip-salida: la red ${red} no tiene una subred IPv4 válida" >&2
    exit 1
fi

# Una sola transacción de nft: crear la tabla vacía (si no estaba), borrarla y volver a crearla
# completa. Si algo falla, el script sale con error y systemd detiene el servicio.
if [[ "${perfil}" == "solo-base" ]]; then
    en_su_red -f - <<EOF
table inet oip_salida
delete table inet oip_salida
table inet oip_salida {
	chain salida {
		type filter hook output priority filter; policy accept;
		oifname "lo" accept
		ct state established,related accept
		ip daddr ${puerta} udp dport 53 accept
		ip daddr ${puerta} tcp dport 53 accept
		ip daddr ${subred} tcp dport 5432 accept
		meta l4proto tcp counter reject with tcp reset
		counter reject with icmpx admin-prohibited
	}
}
EOF
    en_su_red list chain inet oip_salida salida > /dev/null
    echo "oip-salida: regla puesta en ${contenedor}: solo oip-db y DNS"
    exit 0
fi
en_su_red -f - <<EOF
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
		type filter hook output priority filter; policy accept;
		oifname "lo" accept
		ct state established,related accept
		ip daddr ${puerta} udp dport 53 accept
		ip daddr ${puerta} tcp dport 53 accept
		ip daddr ${subred} tcp dport 5432 accept
		ip daddr @telegram_v4 tcp dport 443 counter accept
		ip6 daddr @telegram_v6 tcp dport 443 counter accept
		meta l4proto tcp counter reject with tcp reset
		counter reject with icmpx admin-prohibited
	}
}
EOF
# Comprobación: la tabla quedó puesta en el espacio de red del contenedor.
en_su_red list chain inet oip_salida salida > /dev/null
echo "oip-salida: regla puesta en ${contenedor}: solo oip-db, DNS y TCP 443 a Telegram"
