#!/usr/bin/env bash
# Gate estático de egress del Core (DEC-041, DEC-122, DEC-173).
# Falla si src/ contiene spiders, navegadores automatizados o dominios de comercios
# (en Python, plantillas HTML, CSS y JS), si un módulo distinto de oip/avisos/telegram.py
# importa una librería de red (urllib.request, http.client, socket, ssl y otras), o si
# telegram.py nombra un host distinto de https://api.telegram.org (design.md §16, T58).
# Los dominios autorizados de cada comercio viven en la configuración versionada,
# fuera de src/; este gate solo mira el código.
#
# Es la parte estática del gate (EXT-016): la prueba del firewall de casa es una
# prueba de host, con el runbook, y no corre en GitHub Actions.
set -euo pipefail

src="${1:-src}"
src="${src%/}"
fail=0

dominios='(homedepot|walmart|target|bestbuy|gamestop|nintendo|amazon)\.com'
if grep -rEniI --include='*.py' --include='*.html' --include='*.css' --include='*.js' "$dominios" "$src"; then
  echo "ERROR: el Core menciona dominios de comercios en código, plantillas o estáticos (DEC-173)." >&2
  fail=1
fi

librerias='^[[:space:]]*(import|from)[[:space:]]+(scrapy|scrapy_playwright|playwright|selenium|undetected_chromedriver|pyppeteer)\b'
if grep -rEnI --include='*.py' "$librerias" "$src"; then
  echo "ERROR: el Core importa una librería de scraping o de navegador (DEC-173)." >&2
  fail=1
fi

# Red solo en el cliente de Telegram (CMP-52). Se buscan las formas de importar en una línea
# (import a.b, import x, a.b as c, from a.b import, from a import b, from a import (b)) y la
# importación dinámica (__import__, importlib.import_module). Comentarios excluidos.
telegram="$src/oip/avisos/telegram.py"
red='urllib\.request|urllib\.error|http\.client|http\.server|socket|socketserver|ssl|ftplib|smtplib|poplib|imaplib|telnetlib|xmlrpc|requests|httpx|aiohttp|urllib3|pycurl|websockets?'
importa="^[[:space:]]*import[[:space:]]+([[:alnum:]_.]+([[:space:]]+as[[:space:]]+[[:alnum:]_]+)?[[:space:]]*,[[:space:]]*)*($red)([[:space:]]|,|;|\.|$)"
desde="^[[:space:]]*from[[:space:]]+($red)([[:space:]]|\.)"
desde_paquete='^[[:space:]]*from[[:space:]]+(urllib|http|xmlrpc)[[:space:]]+import[[:space:]]+(.*[^[:alnum:]_])?(request|error|client|server|\()([^[:alnum:]_]|$)'
dinamica="(__import__|import_module)[[:space:]]*\([[:space:]]*['\"]($red|urllib|http)['\"]"
red_fuera=$(grep -rEnI --include='*.py' -e "$importa" -e "$desde" -e "$desde_paquete" -e "$dinamica" "$src" \
  | grep -v -F "$telegram:" || true)
if [ -n "$red_fuera" ]; then
  echo "$red_fuera"
  echo "ERROR: solo oip/avisos/telegram.py puede importar librerías de red (design.md §16)." >&2
  fail=1
fi

if [ -f "$telegram" ]; then
  hosts=$(grep -noEI '[[:alpha:]][[:alnum:]+.-]*://[^/"'"'"'[:space:]<>)]*' "$telegram" \
    | grep -v -E ':https://api\.telegram\.org$' || true)
  # Hosts sin esquema (dominios con TLD común o direcciones IPv4).
  hosts="$hosts"$'\n'$(grep -noEI '([[:alnum:]-]+\.)+(com|org|net|io|mx|ru|cn|xyz|biz)([^[:alnum:]_-]|$)|(^|[^[:alnum:].])[0-9]{1,3}(\.[0-9]{1,3}){3}([^[:alnum:].]|$)' "$telegram" \
    | grep -v -E ':api\.telegram\.org([^[:alnum:]_-]|$)' || true)
  hosts=$(printf '%s\n' "$hosts" | sed '/^$/d')
  if [ -n "$hosts" ]; then
    echo "$hosts"
    echo "ERROR: telegram.py solo puede nombrar https://api.telegram.org (design.md §16)." >&2
    fail=1
  fi
fi

if [ "$fail" -eq 0 ]; then
  echo "Egress estático: OK ($src sin spiders, navegadores, dominios de comercios ni red fuera de telegram.py)."
fi
exit "$fail"
