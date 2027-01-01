"""Site Trade Dock : affiche les values et les demandes, et les donne a trade_labels.pyw.

    py server.py          ->  http://localhost:8765

Les values viennent de l'API officielle de Gameful (Blox Fruits Values) quand la cle est dans la
variable d'environnement GAMEFUL_API_KEY. Regles : https://gameful.com/developers/rules
  - une reponse est gardee 5 minutes au plus, en memoire, jamais sur le disque ;
  - le credit est ecrit dans la page envoyee par le serveur ;
  - la cle ne va jamais dans index.html, dans le code ni dans les messages.
Sans cle, ou si Gameful ne repond pas, le site montre FruitTradeCalc et le dit.
En ligne, l'hebergeur donne le port dans la variable PORT.
"""
import hashlib
import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

GAMEFUL_URL = "https://api.gameful.com/v1/games/blox-fruits/items"
GAMEFUL_KEY = os.environ.get("GAMEFUL_API_KEY", "").strip()
PICTURE_HOST = "https://gameful.com/"
# La page et le bot gardent ensuite leur copie 1 minute au plus : moins de 5 minutes en tout.
FRESH_S, MAX_HOLD_S, RETRY_S = 30, 230, 60
SPARE = 300  # demandes de la journee a partir desquelles on ralentit, pour tenir jusqu'a minuit
BACKUP_URL = "https://ftc-live-api.xuhp630.workers.dev/api/values.json"
BACKUP_PERIOD_S = 30 * 60
BACKUP_CREDIT = '<p>Values from <a href="https://fruittradecalc.org">FruitTradeCalc</a></p>'
FIELDS = ("slug", "name", "category", "value", "perm_value", "demand", "trend", "aliases")
AGENT = "trade-dock/1.0"

HERE = Path(__file__).parent
PAGE = HERE / "index.html"
TYPES = {".webp": "image/webp", ".woff2": "font/woff2", ".txt": "text/plain; charset=utf-8"}
FILES = {"/img/" + f.name: (TYPES[f.suffix], f.read_bytes())
         for f in (HERE / "img").iterdir() if f.suffix in TYPES}


def as_json(items, source, updated, credit):
    if not items:
        raise ValueError("liste vide")
    return json.dumps({"updatedAt": updated, "source": source, "credit": credit, "items": items}).encode()


def number(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0 else None


def read_form(form):
    """(value, [bas, haut] ou None) : certaines values sont une fourchette."""
    value = number(form.get("value"))
    ends = sorted(v for v in map(number, (form.get("range") or {}).values()) if v)
    ends = [ends[0], ends[-1]] if ends and ends[0] != ends[-1] else None
    return value or (sum(ends) / 2 if ends else None), ends


def convert(answer):
    """Liste de Gameful -> (articles du site, adresse de chaque image)."""
    items, pictures = [], {}
    for item in answer["items"]:
        slug, forms = str(item.get("slug") or item["id"]), item.get("forms") or []
        perm = next((read_form(f)[0] for f in forms if f.get("form") == "Permanent"), None)
        for n, form in enumerate(forms):
            value, ends = read_form(form)
            if not value:
                continue
            kind, picture = form.get("form") or "Regular", form.get("image") or item.get("image") or ""
            key = f"{item['id']}-{n}"
            if picture.startswith(PICTURE_HOST):
                pictures[key] = picture
            demand = re.match(r"\d+(\.\d+)?", str(form.get("demand") or ""))
            fruit = item.get("type") in ("Fruits", "Fruit")
            items.append({
                "slug": {"Regular": slug, "Permanent": "perm-" + slug}.get(kind, f"{slug}-{kind.lower()}"),
                "name": form.get("name") or item["name"],
                "category": "Permanent" if kind == "Permanent" else (fruit and item.get("rarity")) or item.get("type"),
                "fruit": fruit and kind == "Regular",
                "value": value, "range": ends,
                "perm_value": perm if kind == "Regular" else None,
                "demand": float(demand[0]) if demand and float(demand[0]) else None,
                "trend": form.get("trend"),
                "picture": f"/pic/{key}" if key in pictures else None,
            })
    return items, pictures


def tag_of(items):
    """Change seulement quand une value, une demande ou un objet change."""
    return '"' + hashlib.sha256(json.dumps(items).encode()).hexdigest()[:20] + '"'


class Gameful:
    """Demande la liste seulement quand quelqu'un en a besoin."""

    def __init__(self):
        self.lock = threading.Lock()
        self.body, self.credit, self.etag, self.pictures = None, "", None, {}
        self.asked, self.wait_until, self.status = 0.0, 0.0, None
        self.loaded, self.few, self.limits = {}, threading.Semaphore(3), []
        self.tag, self.pace = "", FRESH_S

    def say(self, status):
        if status != self.status:  # une ligne par changement, sans la cle ni les values
            self.status = status
            print("gameful :", status, flush=True)

    def slow_down(self, headers):
        """Une demande toutes les 30 secondes, moins souvent s'il en reste peu pour la journee."""
        day = re.search(r'"day";r=(\d+);t=(\d+)', headers.get("RateLimit") or "")
        left, seconds = map(int, day.groups()) if day else (0, 0)
        self.pace = FRESH_S if left > SPARE else max(FRESH_S, seconds / max(left, 1)) if day else 150

    def ask(self):
        headers = {"Authorization": f"Bearer {GAMEFUL_KEY}", "User-Agent": AGENT}
        if self.body and self.etag:
            headers["If-None-Match"] = self.etag
        try:
            with urllib.request.urlopen(urllib.request.Request(GAMEFUL_URL, headers=headers), timeout=12) as reply:
                answer, etag = json.load(reply), reply.headers.get("ETag")
                self.slow_down(reply.headers)
                limits = [f"{k}: {v}" for k, v in reply.headers.items() if "ratelimit" in k.lower()]
        except urllib.error.HTTPError as error:
            if error.code != 304:
                raise
            self.slow_down(error.headers)
            error.close()
            answer = None
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        if answer is None:  # rien n'a change : la liste gardee est confirmee
            self.body = json.dumps(json.loads(self.body) | {"updatedAt": now}).encode()
        else:
            items, pictures = convert(answer)
            url = str((answer.get("attribution") or {}).get("url") or PICTURE_HOST)
            url = url if re.match(r"https://([\w-]+\.)*(gameful|bloxfruitsvalues)\.com(/|$)", url) else PICTURE_HOST
            credit = f'<p class="gameful-credit">Values from <a href="{html.escape(url)}">Gameful</a></p>'
            self.body = as_json(items, "Gameful", now, credit)
            self.credit, self.etag, self.pictures, self.tag = credit, etag, pictures, tag_of(items)
            self.say(f"ok, {len(answer['items'])} objets, {len(items)} values, {len(pictures)} images")
            if limits and not self.limits:  # une fois : dit si la cle est d'essai ou definitive
                print("limites :", " | ".join(limits), flush=True)
            self.limits = self.limits or limits
        self.asked = time.monotonic()

    def get(self):
        """(json, credit, marque), ou None si Gameful n'a pas de reponse assez recente."""
        if not GAMEFUL_KEY:
            return None
        with self.lock:
            now = time.monotonic()
            if (not self.body or now - self.asked > self.pace) and now >= self.wait_until:
                try:
                    self.ask()
                except urllib.error.HTTPError as error:
                    try:
                        code = json.loads(error.read())["error"]["code"]
                    except (OSError, ValueError, KeyError, TypeError):
                        code = "?"
                    pause = error.headers.get("Retry-After") or ""
                    self.wait_until = now + max(RETRY_S, int(pause) if pause.isdigit() else 0)
                    self.say(f"refus {error.code} {re.sub('[^a-z_?]', '', str(code))}")
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
                    self.wait_until = now + RETRY_S
                    self.say(f"panne {type(error).__name__}")
            if self.body and time.monotonic() - self.asked > MAX_HOLD_S:
                self.body, self.credit, self.etag = None, "", None
            return (self.body, self.credit, self.tag) if self.body else None

    def picture(self, key):
        """Image d'un objet de la liste : les navigateurs ne peuvent pas la prendre eux-memes."""
        url = self.pictures.get(key)
        if not url:
            return None
        if url not in self.loaded:
            with self.few:
                if url not in self.loaded:
                    try:
                        with urllib.request.urlopen(
                                urllib.request.Request(url, headers={"User-Agent": AGENT}), timeout=12) as reply:
                            kind, body = reply.headers.get_content_type(), reply.read(2_000_000)
                    except OSError:
                        return None
                    if kind not in ("image/webp", "image/png", "image/jpeg", "image/avif"):
                        return None
                    self.loaded[url] = (kind, body)
        return self.loaded[url]


class Backup:
    """FruitTradeCalc : API ouverte, relue toutes les 30 minutes au plus."""

    def __init__(self):
        self.lock, self.body, self.next, self.tag = threading.Lock(), None, 0.0, ""

    def get(self):
        with self.lock:
            if time.monotonic() >= self.next:
                try:
                    request = urllib.request.Request(BACKUP_URL, headers={"User-Agent": AGENT})
                    with urllib.request.urlopen(request, timeout=20) as reply:
                        data = json.load(reply)
                    items = [{f: i.get(f) for f in FIELDS} for i in data["items"] if i.get("name") and number(i.get("value"))]
                    fruits = ("Mythical", "Legendary", "Rare", "Uncommon", "Common")
                    for item in items:
                        item["fruit"] = item["category"] in fruits
                    self.body = as_json(items, "FruitTradeCalc", data["updatedAt"], BACKUP_CREDIT)
                    self.tag = tag_of(items)
                    self.next = time.monotonic() + BACKUP_PERIOD_S
                except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
                    print("secours : panne", type(error).__name__, flush=True)  # on garde la derniere liste
                    self.next = time.monotonic() + RETRY_S
            return (self.body, BACKUP_CREDIT, self.tag) if self.body else None


gameful, backup = Gameful(), Backup()


def current():
    return gameful.get() or backup.get()


class Site(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            found = current()
            page = PAGE.read_text(encoding="utf-8").replace("<!--credit-->", found[1] if found else "")
            self.reply(200, "text/html; charset=utf-8", page.encode())
        elif path in FILES:
            self.reply(200, *FILES[path], "public, max-age=86400")
        elif path == "/api/values.json":
            found = current()
            if found and (self.headers.get("If-None-Match") or "").removeprefix("W/") == found[2]:
                self.reply(304, None, b"", "no-store", found[2])  # rien n'a change
            elif found:
                self.reply(200, "application/json; charset=utf-8", found[0], "no-store", found[2])
            else:
                self.reply(503, "application/json", b'{"error": "values not loaded yet"}')
        elif path.startswith("/pic/"):
            found = gameful.picture(path[5:])
            if found:
                self.reply(200, *found, "public, max-age=3600")
            else:
                self.reply(404, "text/plain", b"Not found")
        else:
            self.reply(404, "text/plain", b"Not found")

    do_HEAD = do_GET

    def reply(self, code, kind, body, cache="no-cache", tag=None):
        self.send_response(code)
        if kind:
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
        if tag:
            self.send_header("ETag", tag)
        self.send_header("Cache-Control", cache)
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, *args):
        pass  # ne garde aucune trace des visiteurs


if __name__ == "__main__":
    port = os.environ.get("PORT")
    address = ("0.0.0.0", int(port)) if port else ("127.0.0.1", 8765)
    print(f"Site ouvert : http://localhost:{address[1]}", flush=True)
    ThreadingHTTPServer(address, Site).serve_forever()
