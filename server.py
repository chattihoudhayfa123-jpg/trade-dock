"""Site Trade Dock : affiche les values et les demandes, et les donne a trade_labels.pyw.

    py server.py          ->  http://localhost:8765

En ligne, l'hebergeur donne le port dans la variable PORT.
Une future cle d'API doit rester ici, dans une variable d'environnement, jamais dans index.html.
"""
import json
import os
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SOURCE_URL = "https://ftc-live-api.xuhp630.workers.dev/api/values.json"
SOURCE_NAME, SOURCE_LINK = "FruitTradeCalc", "https://fruittradecalc.org"
PERIOD_S, RETRY_S = 30 * 60, 60
FIELDS = ("slug", "name", "category", "value", "perm_value", "demand", "trend", "aliases")
PAGE = Path(__file__).with_name("index.html")

latest = None  # derniere liste valable, deja en JSON


def clean(data):
    items = [{f: item.get(f) for f in FIELDS} for item in data["items"]
             if item.get("name") and isinstance(item.get("value"), (int, float)) and item["value"] > 0]
    if not items:
        raise ValueError("liste vide")
    return json.dumps({"updatedAt": data["updatedAt"], "source": SOURCE_NAME,
                       "sourceUrl": SOURCE_LINK, "items": items}).encode()


def refresh_forever():
    global latest
    while True:
        try:
            request = urllib.request.Request(SOURCE_URL, headers={"User-Agent": "trade-dock/1.0"})
            with urllib.request.urlopen(request, timeout=20) as answer:
                latest = clean(json.load(answer))
            wait = PERIOD_S
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            print("values pas recues :", error, flush=True)  # on garde la derniere liste
            wait = RETRY_S
        time.sleep(wait)


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            self.reply(200, "text/html; charset=utf-8", PAGE.read_bytes())
        elif path == "/api/values.json" and latest:
            self.reply(200, "application/json; charset=utf-8", latest)
        elif path == "/api/values.json":
            self.reply(503, "application/json", b'{"error": "values not loaded yet"}')
        else:
            self.reply(404, "text/plain", b"Not found")

    do_HEAD = do_GET

    def reply(self, code, kind, body):
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, *args):
        pass  # ne garde aucune trace des visiteurs


def probe_ip():  # TEMPORAIRE : trouver l'adresse de sortie de l'hebergeur
    from collections import Counter
    seen = Counter()
    for _ in range(40):
        try:
            with urllib.request.urlopen("https://checkip.amazonaws.com", timeout=10) as answer:
                seen[answer.read().decode().strip()] += 1
        except OSError as error:
            seen[type(error).__name__] += 1
        time.sleep(0.5)
    print("SORTIE", dict(seen), flush=True)


if __name__ == "__main__":
    port = os.environ.get("PORT")
    address = ("0.0.0.0", int(port)) if port else ("127.0.0.1", 8765)
    threading.Thread(target=refresh_forever, daemon=True).start()
    threading.Thread(target=probe_ip, daemon=True).start()
    print(f"Site ouvert : http://localhost:{address[1]}", flush=True)
    ThreadingHTTPServer(address, Site).serve_forever()
