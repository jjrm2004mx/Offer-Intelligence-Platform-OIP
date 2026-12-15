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

# Red solo en el cliente de Telegram (CMP-52). Fuera de oip/avisos/telegram.py se rechaza:
# - importar una librería de red, en cualquier forma de una línea (import a.b, import x, y,
#   a.b as c, from a.b import, from a import b, from a import ( ), también después de ";" o
#   ":" (x = 1; import socket, if True: import ssl), y la importación dinámica
#   (__import__, importlib.import_module);
# - una línea de import que sigue en la siguiente con "\";
# - usar por atributo lo que otro módulo ya cargó (import urllib y luego urllib.request...,
#   telegram.urllib..., telegram._abrir_por_defecto) o lanzar procesos (os.system, os.popen...).
# Es un gate por líneas, no un análisis completo: el firewall de oip-avisos sigue siendo la
# barrera real (design.md §16). Las líneas que son solo comentario no cuentan.
telegram="$src/oip/avisos/telegram.py"
red='urllib\.request|urllib\.error|http\.client|http\.server|socket|socketserver|ssl|asyncio|subprocess|multiprocessing|logging\.handlers|pty|ftplib|smtplib|poplib|imaplib|telnetlib|xmlrpc|requests|httpx|aiohttp|urllib3|pycurl|websockets?'
inicio='(^|[;:])[[:space:]]*'
importa="${inicio}import[[:space:]]+([[:alnum:]_.]+([[:space:]]+as[[:space:]]+[[:alnum:]_]+)?[[:space:]]*,[[:space:]]*)*($red)([[:space:]]|,|;|\.|$)"
desde="${inicio}from[[:space:]]+($red)([[:space:]]|\.)"
desde_paquete="${inicio}from[[:space:]]+(urllib|http|xmlrpc|logging|multiprocessing)[[:space:]]+import[[:space:]]+(.*[^[:alnum:]_])?(request|error|client|server|handlers|connection|\()([^[:alnum:]_]|$)"
desde_os="${inicio}from[[:space:]]+os[[:space:]]+import[[:space:]]+(.*[^[:alnum:]_])?(system|popen|exec[a-z]*|spawn[a-z]*|posix_spawnp?|fork[a-z]*|\()([^[:alnum:]_]|$)"
continua="${inicio}(import|from)[[:space:]].*\\\\[[:space:]]*$"
dinamica="(__import__|import_module)[[:space:]]*\([[:space:]]*['\"]($red|urllib|http|logging|multiprocessing)['\"]"
atributo='(^|[^[:alnum:]_.])(urllib\.(request|error)|http\.(client|server)|telegram\.(urllib|ssl|http|_[[:alnum:]_]*)|os\.(system|popen|exec[a-z]*|spawn[a-z]*|posix_spawnp?|fork[a-z]*))([^[:alnum:]_]|$)'
red_fuera=$(grep -rEnI --include='*.py' -e "$importa" -e "$desde" -e "$desde_paquete" \
  -e "$desde_os" -e "$continua" -e "$dinamica" -e "$atributo" "$src" \
  | grep -v -F "$telegram:" | grep -v -E '^[^:]+:[0-9]+:[[:space:]]*#' || true)
if [ -n "$red_fuera" ]; then
  echo "$red_fuera"
  echo "ERROR: solo oip/avisos/telegram.py puede importar o usar librerías de red (design.md §16)." >&2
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
