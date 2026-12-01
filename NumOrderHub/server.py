#!/usr/bin/env python3
"""
Num Order Hub - table ordering, POS and ticket printing over the restaurant's own Wi-Fi.
No internet, no hosting costs, no extra installs: uses only Python's standard library.

Run:  python server.py            (default port 8000)
      python server.py 8080       (choose another port)
"""
import base64
import hashlib
import json
import math
import os
import queue
import re
import secrets
import socket
import subprocess
import sys
import textwrap
import threading
import time
import unicodedata
from datetime import datetime
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

BASE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(BASE, "web")
DATA = os.path.join(BASE, "data")
IMG = os.path.join(DATA, "img")
DB_FILE = os.path.join(DATA, "db.json")
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
LOCK = threading.Lock()
STATUSES = ["new", "preparing", "ready", "served"]
ROLES = ["kitchen", "bar", "receipt"]
MAX_BODY = 3 * 1024 * 1024

os.makedirs(IMG, exist_ok=True)


def today():
    return datetime.now().strftime("%Y-%m-%d")


def new_id(n=10):
    return secrets.token_urlsafe(n)[:n]


def r2(v):
    """Round half up to 2 decimals (same as the browser's Math.round)."""
    return math.floor(float(v) * 100 + 0.5 + 1e-9) / 100


def round_half_up(v):
    return float(math.floor(float(v) + 0.5 + 1e-9))


DEFAULT_SETTINGS = {
    "name": "Himalayan Kitchen", "currency": "NPR", "pin": "", "recovery": "", "setupDone": False,
    "wifiName": "Restaurant-WiFi", "wifiPass": "", "tables": 12,
    "welcome": "Order from your table — pay at the counter when you leave.",
    "serviceCharge": 10, "vat": 13, "pricesIncludeVat": False, "roundTotal": True,
    "address": "", "phone": "", "pan": "", "footer": "Thank you! Please visit again.",
    "autoPrint": True,
    "printers": {
        "kitchen": {"type": "none", "addr": "", "width": 80},
        "bar": {"type": "same", "addr": "", "width": 80},
        "receipt": {"type": "none", "addr": "", "width": 80},
    },
}


def demo_db():
    def item(name, price, cat, station, veg, desc=""):
        return {"id": new_id(8), "name": name, "price": price, "cat": cat, "station": station,
                "veg": veg, "available": True, "desc": desc, "img": ""}
    return {
        "settings": json.loads(json.dumps(DEFAULT_SETTINGS)),
        "categories": ["Starters", "Mains", "Momo", "Drinks", "Desserts"],
        "items": [
            item("Chicken Momo (10 pcs)", 220, "Momo", "kitchen", False, "Steamed dumplings with tomato achar"),
            item("Veg Momo (10 pcs)", 180, "Momo", "kitchen", True, "Steamed dumplings with tomato achar"),
            item("Jhol Momo", 250, "Momo", "kitchen", False, "Momo in warm sesame-tomato soup"),
            item("Chicken Chilli", 350, "Starters", "kitchen", False, "Crispy chicken, peppers, onion"),
            item("Aloo Sadeko", 160, "Starters", "kitchen", True, "Spiced potato salad"),
            item("Dal Bhat Set (Veg)", 350, "Mains", "kitchen", True, "Rice, dal, curry, saag, achar"),
            item("Dal Bhat Set (Chicken)", 450, "Mains", "kitchen", False, "Rice, dal, chicken curry, saag, achar"),
            item("Chicken Chowmein", 280, "Mains", "kitchen", False, "Stir-fried noodles"),
            item("Thukpa", 260, "Mains", "kitchen", False, "Noodle soup"),
            item("Masala Tea", 60, "Drinks", "bar", True, ""),
            item("Sweet Lassi", 150, "Drinks", "bar", True, ""),
            item("Coke (330 ml)", 90, "Drinks", "bar", True, ""),
            item("Local Beer", 450, "Drinks", "bar", True, ""),
            item("Mineral Water", 40, "Drinks", "bar", True, ""),
            item("Gulab Jamun", 120, "Desserts", "kitchen", True, "Two pieces"),
        ],
        "orders": [], "seq": {}, "bills": [], "bseq": {},
    }


def hash_secret(secret):
    salt = secrets.token_hex(8)
    h = hashlib.pbkdf2_hmac("sha256", str(secret).encode(), bytes.fromhex(salt), 120000).hex()
    return "pbkdf2$%s$%s" % (salt, h)


def check_secret(secret, stored):
    try:
        _, salt, h = str(stored).split("$")
        return secrets.compare_digest(hashlib.pbkdf2_hmac("sha256", str(secret).encode(), bytes.fromhex(salt), 120000).hex(), h)
    except Exception:
        return False


def new_recovery_code():
    raw = "".join(secrets.choice("ABCDEFGHJKLMNPQRSTUVWXYZ23456789") for _ in range(12))
    return "-".join(raw[i:i + 4] for i in range(0, 12, 4))


def norm_code(c):
    return re.sub(r"[^A-Z0-9]", "", str(c).upper())


def migrate(db):
    s = db.setdefault("settings", {})
    if "setupDone" not in s:  # data from an older version
        s["setupDone"] = bool(s.get("pin")) and s.get("pin") != "1234"
    if s.get("pin") and not str(s["pin"]).startswith("pbkdf2$"):
        s["pin"] = hash_secret(s["pin"])
    for k, v in DEFAULT_SETTINGS.items():
        if k not in s:
            s[k] = json.loads(json.dumps(v))
    for role, cfg in DEFAULT_SETTINGS["printers"].items():
        s["printers"].setdefault(role, dict(cfg))
    for k in ("orders", "bills", "items", "categories"):
        db.setdefault(k, [])
    db.setdefault("seq", {})
    db.setdefault("bseq", {})
    return db


def load_db():
    if os.path.exists(DB_FILE):
        try:
            with open(DB_FILE, "r", encoding="utf-8") as f:
                return migrate(json.load(f))
        except Exception:
            os.replace(DB_FILE, DB_FILE + ".broken-" + str(int(time.time())))
    db = demo_db()
    save_db(db)
    return db


def save_db(db):
    tmp = DB_FILE + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(db, f, ensure_ascii=False, indent=1)
    os.replace(tmp, DB_FILE)


DB = load_db()


PIN_OK = set()            # sha256 of PINs already verified (avoids re-hashing on every request)
FAILS = {}                # ip -> [count, locked_until]
RESET = {"code": "", "until": 0, "last": 0}


def pin_ok(pin):
    if not pin or not DB["settings"].get("pin"):
        return False
    key = hashlib.sha256(("%s|%s" % (DB["settings"]["pin"], pin)).encode()).hexdigest()
    if key in PIN_OK:
        return True
    if check_secret(pin, DB["settings"]["pin"]):
        PIN_OK.add(key)
        return True
    return False


def set_pin(pin):
    if not re.fullmatch(r"\d{4,8}", str(pin)):
        raise ValueError("PIN must be 4 to 8 numbers")
    if str(pin) in ("0000", "1111", "1234", "12345", "123456", "4321"):
        raise ValueError("That PIN is too easy to guess. Please choose another one.")
    DB["settings"]["pin"] = hash_secret(pin)
    PIN_OK.clear()


def set_recovery():
    code = new_recovery_code()
    DB["settings"]["recovery"] = hash_secret(norm_code(code))
    return code


def public_settings():
    return {k: v for k, v in DB["settings"].items() if k not in ("pin", "recovery")}


def bump():
    DB["rev"] = DB.get("rev", 0) + 1


def local_ips():
    ips = []
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))  # no packet is sent; just picks the LAN interface
        ips.append(s.getsockname()[0])
        s.close()
    except Exception:
        pass
    try:
        for ip in socket.gethostbyname_ex(socket.gethostname())[2]:
            if ip not in ips and not ip.startswith("127."):
                ips.append(ip)
    except Exception:
        pass
    return ips or ["127.0.0.1"]


def public_menu():
    s = DB["settings"]
    return {"name": s["name"], "currency": s["currency"], "welcome": s.get("welcome", ""),
            "serviceCharge": s.get("serviceCharge", 0), "vat": s.get("vat", 0),
            "pricesIncludeVat": s.get("pricesIncludeVat", False),
            "categories": DB["categories"], "items": [dict(it) for it in DB["items"]]}


def overall(order):
    st = order["stations"]
    if order.get("cancelled"):
        return "cancelled"
    idx = min(STATUSES.index(v) for v in st.values()) if st else 0
    return STATUSES[idx]


# ------------------------------------------------------------------ billing maths
def calc_bill(subtotal, dtype, dval, s):
    """Subtotal -> discount -> service charge -> VAT -> rounding. Same formula as the staff screen."""
    sub = r2(subtotal)
    dval = max(0.0, float(dval or 0))
    disc = r2(sub * min(dval, 100) / 100) if dtype == "pct" else r2(min(dval, sub))
    after = r2(sub - disc)
    scp, vatp = float(s.get("serviceCharge") or 0), float(s.get("vat") or 0)
    sc = r2(after * scp / 100)
    if s.get("pricesIncludeVat"):
        gross = r2(after + sc)
        vat = r2(gross - gross / (1 + vatp / 100)) if vatp else 0.0
        total = gross
    else:
        vat = r2((after + sc) * vatp / 100)
        total = r2(after + sc + vat)
    rounded = round_half_up(total) if s.get("roundTotal") else total
    return {"subtotal": sub, "dtype": dtype, "dval": dval, "discount": disc, "afterDiscount": after,
            "scPct": scp, "serviceCharge": sc, "vatPct": vatp, "vat": vat,
            "vatIncluded": bool(s.get("pricesIncludeVat")), "rounding": r2(rounded - total), "total": r2(rounded)}


# ------------------------------------------------------------------ printing
PSTATUS = {r: {"ok": None, "msg": "Not used yet", "time": 0} for r in ROLES}
BROWSER_JOBS = []          # jobs for printers set to "browser" (printed by a staff screen)
PQ = queue.Queue()


def asc(text):
    text = str(text).replace("×", "x").replace("·", "-").replace("—", "-").replace("–", "-").replace("’", "'")
    text = unicodedata.normalize("NFKD", text)
    return "".join(c if 32 <= ord(c) < 127 else ("" if unicodedata.combining(c) else "?") for c in text)


def cols(width):
    return 32 if int(width or 80) <= 58 else 48


def money_txt(v):
    return "{:,.2f}".format(v)


class Ticket:
    """A printable ticket as simple styled lines; turned into ESC/POS bytes or shown in a browser."""
    def __init__(self, width):
        self.w = cols(width)
        self.lines = []  # [style, text]  style: l c r b B (big) - (separator)

    def add(self, text, style="l"):
        w = self.w // 2 if "B" in style else self.w
        for part in (textwrap.wrap(asc(text), w) or [""]):
            self.lines.append([style, part])

    def sep(self):
        self.lines.append(["-", "-" * self.w])

    def row(self, left, right, style="l"):
        left, right = asc(left), asc(right)
        w = self.w // 2 if "B" in style else self.w
        space = w - len(right) - 1
        wrapped = textwrap.wrap(left, max(8, space)) or [""]
        for p in wrapped[:-1]:
            self.lines.append([style, p])
        self.lines.append([style, wrapped[-1].ljust(space) + " " + right])

    def escpos(self):
        out = bytearray(b"\x1b@")
        for style, text in self.lines:
            out += b"\x1ba" + (b"\x01" if "c" in style else b"\x02" if "r" in style else b"\x00")
            out += b"\x1bE" + (b"\x01" if ("b" in style or "B" in style) else b"\x00")
            out += b"\x1d!" + (b"\x11" if "B" in style else b"\x00")
            out += text.encode("ascii", "replace") + b"\n"
        out += b"\x1d!\x00\x1bE\x00\x1ba\x00" + b"\x1bd\x04" + b"\x1dVB\x00"
        return bytes(out)


def printer_for(role):
    p = DB["settings"]["printers"].get(role, {"type": "none"})
    if role == "bar" and p.get("type") == "same":
        return "kitchen", DB["settings"]["printers"]["kitchen"]
    return role, p


def send_to_printer(p, data):
    t, addr = p.get("type"), str(p.get("addr", "")).strip()
    if t == "network":
        host, _, port = addr.partition(":")
        if not host:
            raise ValueError("No printer IP address set")
        with socket.create_connection((host, int(port or 9100)), timeout=5) as s:
            s.sendall(data)
    elif t == "windows":
        if not addr:
            raise ValueError("No Windows printer share name set")
        path = addr if addr.startswith("\\\\") else "\\\\localhost\\" + addr
        with open(path, "wb") as f:
            f.write(data)
    elif t == "system":
        cmd = ["lp", "-o", "raw"] + (["-d", addr] if addr else [])
        r = subprocess.run(cmd, input=data, capture_output=True, timeout=15)
        if r.returncode != 0:
            raise RuntimeError((r.stderr or b"lp failed").decode("utf-8", "replace").strip())
    else:
        raise ValueError("Printer is not set up")


def print_worker():
    while True:
        role, ticket_lines, width, title = PQ.get()
        real_role, p = printer_for(role)
        t = Ticket(width)
        t.lines = ticket_lines
        ok, msg = False, ""
        for attempt in range(3):
            try:
                send_to_printer(p, t.escpos())
                ok, msg = True, "Printed: " + title
                break
            except Exception as e:
                msg = "Print failed (%s): %s" % (title, e)
                time.sleep(1.5)
        PSTATUS[real_role] = {"ok": ok, "msg": msg, "time": time.time()}
        PQ.task_done()


def queue_print(role, ticket, title):
    """Send a ticket to the printer for this role. Returns 'sent', 'browser' or 'none'."""
    real_role, p = printer_for(role)
    t = p.get("type", "none")
    if t in ("none", "", None):
        return "none"
    if t == "browser":
        BROWSER_JOBS.append({"id": new_id(8), "role": real_role, "lines": ticket.lines,
                             "width": p.get("width", 80), "title": title, "time": time.time()})
        del BROWSER_JOBS[:-200]
        return "browser"
    PQ.put((role, ticket.lines, p.get("width", 80), title))
    return "sent"


def kitchen_ticket(order, station, width, reprint=False):
    t = Ticket(width)
    label = "TAKEAWAY" if str(order["table"]).lower().startswith("take") else "TABLE " + str(order["table"])
    t.add(label, "cB")
    t.add("%s  -  Order #%s%s" % ("BAR" if station == "bar" else "KITCHEN", order["no"], "  (REPRINT)" if reprint else ""), "cb")
    t.add(datetime.fromtimestamp(order["created"]).strftime("%d %b %Y  %H:%M"), "c")
    t.sep()
    for l in order["lines"]:
        if l["station"] != station:
            continue
        t.add("%s x %s" % (l["qty"], l["name"]), "b")
        if l.get("note"):
            t.add("   >> " + l["note"])
    if order.get("note"):
        t.sep()
        t.add("NOTE: " + order["note"], "b")
    if order.get("name"):
        t.add("Name: " + order["name"])
    t.sep()
    return t


def print_order(order, reprint=False, only=None):
    results = {}
    for st in sorted({l["station"] for l in order["lines"]}):
        if only and st != only:
            continue
        _, p = printer_for(st)
        results[st] = queue_print(st, kitchen_ticket(order, st, p.get("width", 80), reprint),
                                  "Table %s #%s %s" % (order["table"], order["no"], st))
    return results


def receipt_ticket(bill, paid=True):
    s = DB["settings"]
    _, p = printer_for("receipt")
    t = Ticket(p.get("width", 80))
    t.add(s["name"], "cB")
    for extra in (s.get("address"), s.get("phone") and "Tel: " + s["phone"], s.get("pan") and "PAN/VAT: " + s["pan"]):
        if extra:
            t.add(extra, "c")
    t.sep()
    t.add("TAX INVOICE / RECEIPT" if paid else "BILL - NOT PAID YET", "cb")
    t.row("Bill: " + (bill.get("no") or "DRAFT"), bill["table"] if str(bill["table"]).lower().startswith("take") else "Table " + str(bill["table"]))
    t.add(datetime.fromtimestamp(bill.get("created", time.time())).strftime("Date: %d %b %Y  %H:%M"))
    t.sep()
    for l in bill["lines"]:
        t.add(l["name"])
        t.row("   %s x %s" % (l["qty"], money_txt(l["price"])), money_txt(l["qty"] * l["price"]))
    t.sep()
    c = bill["calc"]
    t.row("Subtotal", money_txt(c["subtotal"]))
    if c["discount"]:
        t.row("Discount" + (" (%g%%)" % c["dval"] if c["dtype"] == "pct" else ""), "-" + money_txt(c["discount"]))
    if c["serviceCharge"]:
        t.row("Service charge (%g%%)" % c["scPct"], money_txt(c["serviceCharge"]))
    if c["vat"]:
        t.row("VAT (%g%%)%s" % (c["vatPct"], " incl." if c["vatIncluded"] else ""), money_txt(c["vat"]))
    if c["rounding"]:
        t.row("Rounding", money_txt(c["rounding"]))
    t.row("TOTAL " + s["currency"], money_txt(c["total"]), "B")
    if paid:
        t.sep()
        t.row("Paid by", bill.get("method", ""))
        if bill.get("method") == "Cash" and bill.get("tendered"):
            t.row("Cash received", money_txt(bill["tendered"]))
            t.row("Change", money_txt(bill.get("change", 0)), "b")
    t.sep()
    if s.get("footer"):
        t.add(s["footer"], "c")
    return t


threading.Thread(target=print_worker, daemon=True).start()


# ------------------------------------------------------------------ orders & bills
def create_order(data, source):
    table = str(data.get("table", "")).strip()[:20]
    if not table:
        raise ValueError("Please choose a table number")
    lines = []
    items = {x["id"]: x for x in DB["items"]}
    for line in data.get("items", [])[:80]:
        it = items.get(line.get("id"))
        qty = int(line.get("qty") or 0)
        if not it or qty <= 0:
            continue
        if not it.get("available", True):
            raise ValueError("Sorry, %s is no longer available. Please remove it." % it["name"])
        lines.append({"id": it["id"], "name": it["name"], "qty": min(qty, 99), "price": it["price"],
                      "station": it.get("station", "kitchen"), "note": str(line.get("note", ""))[:120]})
    if not lines:
        raise ValueError("The order is empty")
    day = today()
    DB["seq"][day] = DB["seq"].get(day, 0) + 1
    order = {"id": new_id(12), "no": DB["seq"][day], "day": day, "table": table, "source": source,
             "name": str(data.get("name", "")).strip()[:40], "note": str(data.get("note", ""))[:200],
             "lines": lines, "total": r2(sum(l["qty"] * l["price"] for l in lines)),
             "stations": {st: "new" for st in sorted({l["station"] for l in lines})},
             "paid": False, "billId": "", "cancelled": False, "created": time.time(), "updated": time.time()}
    DB["orders"].append(order)
    bump()
    save_db(DB)
    return order


def merge_lines(orders):
    merged = {}
    for o in orders:
        for l in o["lines"]:
            k = (l["id"], l["price"])
            if k in merged:
                merged[k]["qty"] += l["qty"]
            else:
                merged[k] = {"id": l["id"], "name": l["name"], "qty": l["qty"], "price": l["price"]}
    return list(merged.values())


def checkout(data):
    ids = data.get("orderIds") or []
    orders = [o for o in DB["orders"] if o["id"] in ids and not o.get("cancelled")]
    if not orders:
        raise ValueError("No orders selected")
    if any(o["paid"] for o in orders):
        raise ValueError("Some of these orders are already paid")
    lines = merge_lines(orders)
    sub = sum(l["qty"] * l["price"] for l in lines)
    dtype = "amt" if data.get("dtype") == "amt" else "pct"
    c = calc_bill(sub, dtype, data.get("dval"), DB["settings"])
    tables = sorted({o["table"] for o in orders})
    bill = {"id": new_id(10), "no": "", "day": today(), "table": ", ".join(tables), "orderIds": [o["id"] for o in orders],
            "lines": lines, "calc": c, "created": time.time(), "void": False,
            "discountNote": str(data.get("discountNote", ""))[:80]}
    if not data.get("pay"):
        return bill, None
    method = str(data.get("method") or "Cash")[:20]
    tendered = r2(data.get("tendered") or 0) if method == "Cash" else 0.0
    if method == "Cash" and tendered and tendered < c["total"]:
        raise ValueError("Cash received is less than the total")
    day = today()
    DB["bseq"][day] = DB["bseq"].get(day, 0) + 1
    bill.update({"no": "B-%04d" % DB["bseq"][day], "method": method, "tendered": tendered,
                 "change": r2(tendered - c["total"]) if tendered else 0.0})
    DB["bills"].append(bill)
    for o in orders:
        o["paid"] = True
        o["billId"] = bill["id"]
        o["billNo"] = bill["no"]
        o["updated"] = time.time()
    bump()
    save_db(DB)
    return bill, True


MIME = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8", ".json": "application/json", ".jpg": "image/jpeg",
        ".png": "image/png", ".svg": "image/svg+xml", ".ico": "image/x-icon"}


class Handler(BaseHTTPRequestHandler):
    server_version = "NumOrderHub/2.0"

    def log_message(self, fmt, *args):
        pass  # keep the console clean for staff

    def send_json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def error(self, msg, code=400):
        self.send_json({"error": msg}, code)

    def send_file(self, path, cache=False):
        if not os.path.isfile(path):
            return self.error("Not found", 404)
        ext = os.path.splitext(path)[1].lower()
        with open(path, "rb") as f:
            body = f.read()
        self.send_response(200)
        self.send_header("Content-Type", MIME.get(ext, "application/octet-stream"))
        self.send_header("Cache-Control", "max-age=86400" if cache else "no-cache")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        if n > MAX_BODY:
            raise ValueError("Request too large")
        raw = self.rfile.read(n) if n else b"{}"
        return json.loads(raw.decode("utf-8") or "{}")

    def locked(self):
        f = FAILS.get(self.client_address[0])
        return bool(f and f[1] > time.time())

    def note_fail(self):
        ip = self.client_address[0]
        f = FAILS.setdefault(ip, [0, 0])
        f[0] += 1
        if f[0] >= 5:
            f[0], f[1] = 0, time.time() + 60

    def is_staff(self):
        if self.locked():
            return False
        ok = pin_ok(str(self.headers.get("X-PIN", "")))
        if not ok and self.headers.get("X-PIN"):
            self.note_fail()
        elif ok:
            FAILS.pop(self.client_address[0], None)
        return ok

    def staff_denied(self):
        if self.locked():
            return self.error("Too many wrong tries. Please wait 1 minute.", 429)
        return self.error("Wrong PIN", 401)

    # ---------- GET ----------
    def do_GET(self):
        u = urlparse(self.path)
        p = u.path
        q = parse_qs(u.query)
        if p in ("/", "/menu", "/menu/"):
            return self.send_file(os.path.join(WEB, "menu.html"))
        if p in ("/staff", "/staff/"):
            return self.send_file(os.path.join(WEB, "staff.html"))
        if p.startswith("/web/"):
            return self.send_file(os.path.join(WEB, os.path.basename(p)), cache=True)
        if p.startswith("/img/"):
            name = os.path.basename(p)
            if not re.fullmatch(r"[A-Za-z0-9_-]+\.jpg", name):
                return self.error("Not found", 404)
            return self.send_file(os.path.join(IMG, name), cache=True)
        if p == "/api/menu":
            with LOCK:
                return self.send_json(public_menu())
        m = re.fullmatch(r"/api/order/([A-Za-z0-9_-]+)", p)
        if m:
            with LOCK:
                o = next((x for x in DB["orders"] if x["id"] == m.group(1)), None)
                if not o:
                    return self.error("Order not found", 404)
                return self.send_json({"id": o["id"], "no": o["no"], "table": o["table"], "lines": o["lines"],
                                       "total": o["total"], "stations": o["stations"], "status": overall(o),
                                       "paid": o["paid"], "created": o["created"], "currency": DB["settings"]["currency"]})
        if p == "/api/setup-status":
            return self.send_json({"setupDone": bool(DB["settings"].get("setupDone")), "name": DB["settings"]["name"]})
        if p.startswith("/api/staff/"):
            if not self.is_staff():
                return self.staff_denied()
            if p == "/api/staff/check":
                return self.send_json({"ok": True})
            if p == "/api/staff/info":
                return self.send_json({"ips": local_ips(), "port": PORT})
            if p == "/api/staff/settings":
                with LOCK:
                    return self.send_json(public_settings())
            if p == "/api/staff/orders":
                day = (q.get("day") or [today()])[0]
                with LOCK:
                    lst = [dict(o, status=overall(o)) for o in DB["orders"] if o["day"] == day]
                    bills = [b for b in DB["bills"] if b["day"] == day]
                    return self.send_json({"day": day, "orders": lst, "bills": bills, "rev": DB.get("rev", 0),
                                           "printers": PSTATUS, "jobs": len(BROWSER_JOBS)})
            if p == "/api/staff/jobs":
                roles = set((q.get("roles") or [""])[0].split(","))
                with LOCK:
                    mine = [j for j in BROWSER_JOBS if j["role"] in roles]
                    BROWSER_JOBS[:] = [j for j in BROWSER_JOBS if j["role"] not in roles]
                return self.send_json({"jobs": mine})
            if p == "/api/staff/export":
                with LOCK:
                    body = json.dumps(DB, ensure_ascii=False, indent=1).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Disposition", 'attachment; filename="order-hub-backup-%s.json"' % today())
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return
        return self.error("Not found", 404)

    # ---------- POST ----------
    def do_POST(self):
        p = urlparse(self.path).path
        try:
            data = self.body()
        except Exception as e:
            return self.error("Bad request: %s" % e)
        if p == "/api/order":
            try:
                with LOCK:
                    order = create_order(data, "qr")
                    if DB["settings"].get("autoPrint"):
                        print_order(order)
                return self.send_json({"id": order["id"], "no": order["no"]})
            except ValueError as e:
                return self.error(str(e))
        if p in ("/api/setup", "/api/pin-reset", "/api/pin-reset/console"):
            try:
                with LOCK:
                    return self.public_post(p, data)
            except ValueError as e:
                return self.error(str(e))
        if not p.startswith("/api/staff/"):
            return self.error("Not found", 404)
        if not self.is_staff():
            return self.staff_denied()
        try:
            with LOCK:
                return self.staff_post(p, data)
        except ValueError as e:
            return self.error(str(e))
        except Exception as e:
            return self.error("Something went wrong: %s" % e, 500)

    def public_post(self, p, data):
        s = DB["settings"]
        if p == "/api/setup":
            if s.get("setupDone"):
                return self.error("Setup is already finished. Please log in.", 403)
            if str(data.get("pin")) != str(data.get("pin2")):
                raise ValueError("The two PINs don't match")
            set_pin(data.get("pin"))
            s["name"] = str(data.get("name") or "My Restaurant").strip()[:80]
            s["currency"] = str(data.get("currency") or "NPR")[:3]
            for k in ("address", "phone", "wifiName", "wifiPass"):
                s[k] = str(data.get(k, "")).strip()[:120]
            s["serviceCharge"] = max(0.0, min(100.0, float(data.get("serviceCharge") or 0)))
            s["vat"] = max(0.0, min(100.0, float(data.get("vat") or 0)))
            s["pricesIncludeVat"] = bool(data.get("pricesIncludeVat"))
            s["tables"] = max(1, min(300, int(data.get("tables") or 10)))
            if data.get("emptyMenu") and not DB["orders"]:  # never wipe a menu that has been used
                DB["items"] = []
            code = set_recovery()
            s["setupDone"] = True
            bump()
            save_db(DB)
            print("\n  Setup finished for %s. Staff PIN and recovery code are set.\n" % s["name"])
            return self.send_json({"ok": True, "recoveryCode": code})
        if p == "/api/pin-reset/console":
            if time.time() - RESET["last"] < 20:
                return self.error("Please wait a few seconds and try again.", 429)
            RESET.update({"code": "".join(secrets.choice("0123456789") for _ in range(6)),
                          "until": time.time() + 600, "last": time.time()})
            print("\n" + "*" * 62)
            print("  PIN RESET CODE:  %s   (valid for 10 minutes)" % RESET["code"])
            print("  Someone asked to reset the staff PIN. Only type this code")
            print("  if it was you or your manager.")
            print("*" * 62 + "\n", flush=True)
            return self.send_json({"ok": True})
        if p == "/api/pin-reset":
            if self.locked():
                return self.error("Too many wrong tries. Please wait 1 minute.", 429)
            method, code = data.get("method"), str(data.get("code", "")).strip()
            ok = False
            if method == "recovery" and s.get("recovery"):
                ok = check_secret(norm_code(code), s["recovery"])
            elif method == "console" and RESET["code"] and time.time() < RESET["until"]:
                ok = secrets.compare_digest(code, RESET["code"])
            if not ok:
                self.note_fail()
                return self.error("That code is not correct" + (" or has expired" if method == "console" else ""))
            if str(data.get("pin")) != str(data.get("pin2")):
                raise ValueError("The two PINs don't match")
            set_pin(data.get("pin"))
            RESET.update({"code": "", "until": 0})
            FAILS.pop(self.client_address[0], None)
            new_code = set_recovery()
            bump()
            save_db(DB)
            return self.send_json({"ok": True, "recoveryCode": new_code})
        return self.error("Not found", 404)

    def staff_post(self, p, data):
        s = DB["settings"]
        m = re.fullmatch(r"/api/staff/order/([A-Za-z0-9_-]+)", p)
        if m:
            o = next((x for x in DB["orders"] if x["id"] == m.group(1)), None)
            if not o:
                return self.error("Order not found", 404)
            st = data.get("station")
            if data.get("status") in STATUSES:
                if st == "all":
                    for k in o["stations"]:
                        o["stations"][k] = data["status"]
                elif st in o["stations"]:
                    o["stations"][st] = data["status"]
            if "cancelled" in data and not o["paid"]:
                o["cancelled"] = bool(data["cancelled"])
            o["updated"] = time.time()
            bump()
            save_db(DB)
            return self.send_json(dict(o, status=overall(o)))
        if p == "/api/staff/pos-order":
            order = create_order(data, "pos")
            printed = print_order(order) if s.get("autoPrint") else {}
            return self.send_json({"order": dict(order, status=overall(order)), "printed": printed})
        if p == "/api/staff/checkout":
            bill, paid = checkout(data)
            t = receipt_ticket(bill, paid=bool(paid))
            how = "none"
            if data.get("print", True):
                how = queue_print("receipt", t, ("Receipt " if paid else "Bill ") + str(bill.get("no") or bill["table"]))
            return self.send_json({"bill": bill, "paid": bool(paid), "printed": how, "ticket": t.lines, "width": t.w})
        if p == "/api/staff/void-bill":
            b = next((x for x in DB["bills"] if x["id"] == data.get("id")), None)
            if not b or b.get("void"):
                return self.error("Bill not found")
            b["void"] = True
            b["voidedAt"] = time.time()
            for o in DB["orders"]:
                if o.get("billId") == b["id"]:
                    o["paid"], o["billId"], o["billNo"] = False, "", ""
            bump()
            save_db(DB)
            return self.send_json({"ok": True})
        if p == "/api/staff/reprint":
            if data.get("type") == "bill":
                b = next((x for x in DB["bills"] if x["id"] == data.get("id")), None)
                if not b:
                    return self.error("Bill not found")
                t = receipt_ticket(b, paid=True)
                return self.send_json({"printed": queue_print("receipt", t, "Receipt " + b["no"]), "ticket": t.lines, "width": t.w})
            o = next((x for x in DB["orders"] if x["id"] == data.get("id")), None)
            if not o:
                return self.error("Order not found")
            res = print_order(o, reprint=True, only=data.get("station"))
            tickets = []
            for st in sorted({l["station"] for l in o["lines"]}):
                if not data.get("station") or st == data.get("station"):
                    _, pr = printer_for(st)
                    t = kitchen_ticket(o, st, pr.get("width", 80), reprint=True)
                    tickets.append({"lines": t.lines, "width": t.w, "how": res.get(st, "none")})
            return self.send_json({"printed": res, "tickets": tickets})
        if p == "/api/staff/print-test":
            role = data.get("role")
            if role not in ROLES:
                return self.error("Unknown printer")
            _, pr = printer_for(role)
            t = Ticket(pr.get("width", 80))
            t.add(s["name"], "cB")
            t.add("TEST PRINT - " + role.upper(), "cb")
            t.add(datetime.now().strftime("%d %b %Y  %H:%M"), "c")
            t.sep()
            t.row("If you can read this,", "OK")
            t.row("the printer works!", "OK")
            t.sep()
            return self.send_json({"printed": queue_print(role, t, "Test " + role), "ticket": t.lines, "width": t.w})
        if p == "/api/staff/settings":
            for k in ("name", "currency", "wifiName", "wifiPass", "welcome", "address", "phone", "pan", "footer"):
                if k in data:
                    s[k] = str(data[k])[:200]
            for k in ("serviceCharge", "vat"):
                if k in data:
                    s[k] = max(0.0, min(100.0, float(data[k] or 0)))
            for k in ("pricesIncludeVat", "roundTotal", "autoPrint"):
                if k in data:
                    s[k] = bool(data[k])
            if "tables" in data:
                s["tables"] = max(1, min(300, int(data["tables"] or 1)))
            if data.get("pin"):
                set_pin(data["pin"])
            if isinstance(data.get("printers"), dict):
                for role in ROLES:
                    cfg = data["printers"].get(role)
                    if isinstance(cfg, dict):
                        allowed = ("none", "network", "windows", "system", "browser") + (("same",) if role == "bar" else ())
                        s["printers"][role] = {"type": cfg.get("type") if cfg.get("type") in allowed else "none",
                                               "addr": str(cfg.get("addr", ""))[:120],
                                               "width": 58 if int(cfg.get("width") or 80) <= 58 else 80}
            if "categories" in data and isinstance(data["categories"], list):
                DB["categories"] = [str(c)[:40] for c in data["categories"] if str(c).strip()][:40]
            bump()
            save_db(DB)
            return self.send_json(public_settings())
        if p == "/api/staff/recovery-new":
            code = set_recovery()
            save_db(DB)
            return self.send_json({"recoveryCode": code})
        if p == "/api/staff/item":
            it = next((x for x in DB["items"] if x["id"] == data.get("id")), None)
            if it is None:
                it = {"id": new_id(8), "img": ""}
                DB["items"].append(it)
            name = str(data.get("name", "")).strip()[:80]
            if not name:
                return self.error("Name is required")
            it.update({"name": name, "desc": str(data.get("desc", ""))[:160],
                       "price": r2(data.get("price") or 0), "cat": str(data.get("cat", ""))[:40],
                       "station": "bar" if data.get("station") == "bar" else "kitchen",
                       "veg": bool(data.get("veg")), "available": bool(data.get("available", True))})
            if "img" in data:
                it["img"] = data["img"] if re.fullmatch(r"([A-Za-z0-9_-]+\.jpg)?", str(data["img"])) else ""
            bump()
            save_db(DB)
            return self.send_json(it)
        if p == "/api/staff/item-delete":
            DB["items"] = [x for x in DB["items"] if x["id"] != data.get("id")]
            bump()
            save_db(DB)
            return self.send_json({"ok": True})
        if p == "/api/staff/upload":
            m2 = re.fullmatch(r"data:image/jpeg;base64,([A-Za-z0-9+/=]+)", str(data.get("data", "")))
            if not m2:
                return self.error("Please upload a JPEG image")
            raw = base64.b64decode(m2.group(1))
            if len(raw) > 1500 * 1024:
                return self.error("Image too large")
            name = new_id(10) + ".jpg"
            with open(os.path.join(IMG, name), "wb") as f:
                f.write(raw)
            return self.send_json({"img": name})
        if p == "/api/staff/import":
            if not isinstance(data, dict) or not all(k in data for k in ("settings", "items", "orders", "categories")):
                return self.error("That is not a valid backup file")
            DB.clear()
            DB.update(migrate(data))
            PIN_OK.clear()
            bump()
            save_db(DB)
            return self.send_json({"ok": True})
        return self.error("Not found", 404)


def main():
    srv = ThreadingHTTPServer(("0.0.0.0", PORT), Handler)
    ips = local_ips()
    line = "=" * 62
    print(line)
    print("  Num Order Hub is running  (keep this window open)")
    print(line)
    print("  Staff screen on this laptop:   http://localhost:%d/staff" % PORT)
    for ip in ips:
        print("  Customers / staff phones:      http://%s:%d/menu" % (ip, PORT))
    if not DB["settings"].get("setupDone"):
        print("  FIRST TIME: the staff screen will guide you through setup.")
    else:
        print("  Forgot the PIN? Click 'Forgot PIN?' on the login screen.")
    print(line)
    print("  Press Ctrl + C to stop.")
    if not os.environ.get("NOHUB_NO_BROWSER"):
        try:
            import webbrowser
            threading.Timer(1.2, lambda: webbrowser.open("http://localhost:%d/staff" % PORT)).start()
        except Exception:
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
