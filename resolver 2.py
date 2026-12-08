#!/usr/bin/env python3
"""MeeCy Stream Resolver.

Ricava il flusso audio di un video YouTube (yt-dlp) e lo inoltra all'app.
L'indirizzo del flusso che YouTube rilascia e' legato all'IP di chi lo chiede:
per questo il servizio fa entrambe le cose, risolvere e inoltrare lo stream,
cosi' l'app puo' suonarlo da qualsiasi rete, anche in background.

Uso:
  MEECY_RESOLVER_KEY=chiave PORT=8905 python3 resolver.py

Endpoint:
  GET /health           -> {"ok": true}
  GET /probe?v=VIDEOID  -> verifica che il brano si possa suonare
  GET /stream?v=VIDEOID -> il flusso audio (supporta Range, per saltare nel brano)
Se MEECY_RESOLVER_KEY e' impostata, /probe e /stream richiedono &k=CHIAVE.
"""
import json, os, re, threading, time, urllib.request, urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

import yt_dlp

KEY = os.environ.get("MEECY_RESOLVER_KEY", "")
PORT = int(os.environ.get("PORT", "8905"))
VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{6,20}$")
CACHE = {}
LOCK = threading.Lock()


def resolve(video_id):
    now = time.time()
    with LOCK:
        hit = CACHE.get(video_id)
        if hit and hit["exp"] > now + 60:
            return hit
    opts = {"format": "bestaudio[ext=m4a]/bestaudio/best", "quiet": True,
            "no_warnings": True, "noplaylist": True, "socket_timeout": 20,
            # YouTube tratta i client in modo diverso: dagli IP "sospetti"
            # il client web viene bloccato, tv/android/ios spesso passano.
            # yt-dlp li prova in ordine finche' uno restituisce i formati.
            "extractor_args": {"youtube": {"player_client":
                ["tv", "android", "ios", "web_safari", "web"]}}}
    # Su un VPS l'IP da datacenter viene spesso bloccato da YouTube:
    # MEECY_PROXY puo' puntare a un proxy WARP/residenziale (es. socks5://127.0.0.1:1080).
    proxy = os.environ.get("MEECY_PROXY", "")
    if proxy:
        opts["proxy"] = proxy
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info("https://www.youtube.com/watch?v=" + video_id, download=False)
    url = info.get("url")
    if not url:
        raise RuntimeError("nessun flusso audio trovato")
    m = re.search(r"[?&]expire=(\d+)", url)
    exp = int(m.group(1)) if m else int(now) + 3600
    ext = (info.get("ext") or "m4a").lower()
    entry = {"url": url, "exp": exp, "headers": info.get("http_headers") or {},
             "mime": "audio/mp4" if ext == "m4a" else "audio/" + ext}
    with LOCK:
        CACHE[video_id] = entry
    return entry


def upstream(entry, range_header=None):
    headers = dict(entry["headers"])
    if range_header:
        headers["Range"] = range_header
    req = urllib.request.Request(entry["url"], headers=headers)
    return urllib.request.urlopen(req, timeout=30)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def _cors(self):
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Range")

    def _json(self, code, obj):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self._cors()
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_OPTIONS(self):
        self.send_response(204)
        self._cors()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == "/health":
            return self._json(200, {"ok": True})
        if KEY and (q.get("k") or [""])[0] != KEY:
            return self._json(403, {"error": "chiave non valida"})
        video_id = (q.get("v") or [""])[0]
        if not VIDEO_ID.match(video_id):
            return self._json(400, {"error": "videoId non valido"})
        try:
            entry = resolve(video_id)
        except Exception as e:
            return self._json(502, {"error": "risoluzione fallita", "detail": str(e)[:200]})
        if u.path == "/probe":
            try:
                with upstream(entry, "bytes=0-0") as r:
                    return self._json(200, {"ok": r.status in (200, 206), "mime": entry["mime"]})
            except Exception as e:
                return self._json(502, {"error": "flusso non raggiungibile", "detail": str(e)[:200]})
        if u.path == "/stream":
            try:
                r = upstream(entry, self.headers.get("Range"))
            except urllib.error.HTTPError as e:
                return self._json(e.code if e.code in (403, 404, 416) else 502, {"error": "upstream " + str(e.code)})
            except Exception as e:
                return self._json(502, {"error": "upstream non raggiungibile", "detail": str(e)[:200]})
            self.send_response(r.status)
            self._cors()
            self.send_header("Content-Type", r.headers.get("Content-Type") or entry["mime"])
            for h in ("Content-Length", "Content-Range"):
                if r.headers.get(h):
                    self.send_header(h, r.headers[h])
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            try:
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                r.close()
            return
        return self._json(404, {"error": "endpoint sconosciuto"})


if __name__ == "__main__":
    print(f"MeeCy Stream Resolver in ascolto sulla porta {PORT} (chiave: {'si' if KEY else 'no'})")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
