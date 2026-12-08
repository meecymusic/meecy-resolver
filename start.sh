#!/usr/bin/env bash
# Avvio del MeeCy Stream Resolver su Render (e in Docker in generale).
# Prova ad attivare l'uscita WARP; se non riesce (es. UDP bloccato),
# il resolver parte comunque con l'uscita diretta.
set -u
cd /tmp

if [ ! -f wgcf-account.toml ]; then
  wgcf register --accept-tos >/dev/null 2>&1 || true
  wgcf generate >/dev/null 2>&1 || true
fi

if [ -f wgcf-profile.conf ]; then
  cp wgcf-profile.conf wireproxy.conf
  printf '\n[Socks5]\nBindAddress = 127.0.0.1:1080\n\n[HTTP]\nBindAddress = 127.0.0.1:8080\n' >> wireproxy.conf
  wireproxy -c wireproxy.conf >/tmp/wireproxy.log 2>&1 &
  sleep 4
  if curl -s -m 8 -x http://127.0.0.1:8080 https://www.cloudflare.com/cdn-cgi/trace 2>/dev/null | grep -q "warp=on\|warp=plus"; then
    export MEECY_PROXY=http://127.0.0.1:8080
    echo "WARP attivo: yt-dlp esce tramite WARP"
  else
    echo "WARP non raggiungibile (probabile UDP bloccato): yt-dlp esce diretto"
  fi
fi

export MEECY_RESOLVER_KEY="${MEECY_RESOLVER_KEY:-fFg8iISRusfg3JhlZO0_TBYI2AHkizpI}"
export PORT="${PORT:-10000}"
exec python3 /app/resolver.py
