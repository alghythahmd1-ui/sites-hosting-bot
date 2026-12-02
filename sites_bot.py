# -*- coding: utf-8 -*-
"""
بوت استضافة مواقع (HTML/ZIP) على تيليجرام. ملف واحد، بدون مكتبات خارجية.
- المستخدم يبعت index.html أو ZIP فيه موقع ثابت، ياخد رابط عام: <PUBLIC_URL>/s/<الاسم>/
- أسبوع تجربة مجاني من أول موقع، بعدها اشتراك بدفع يدوي (المالك بيحدد الخطط والأسعار من اللوحة).
- حماية: حدود حجم، أنواع ملفات مسموحة فقط، منع نماذج كلمات السر/الكروت، زر إبلاغ، المالك يحذف/يوقف أي موقع.
- النسخ الاحتياطي: مشفّر لـ GitHub خاص (BACKUP_GH_TOKEN + BACKUP_REPO) ويتسترجع عند كل تشغيل (القرص على Render المجاني بيتمسح).
متغيرات: BOT_TOKEN, OWNER_ID (افتراضي 8128498727), PUBLIC_URL (أو RENDER_EXTERNAL_URL), SITES_KEY (اختياري، وإلا بيتشتق من التوكن),
BACKUP_GH_TOKEN, BACKUP_REPO, BACKUP_BRANCH, BACKUP_PATH, SITES_DATA.
"""
import os, sys, io, re, json, time, math, hmac, queue, signal, sqlite3, secrets, hashlib, tarfile, base64, shutil, zipfile, tempfile, threading
import urllib.request, urllib.error, urllib.parse, http.server, socketserver
from html import escape

TOKEN = os.environ.get("BOT_TOKEN") or "YOUR_BOT_TOKEN_HERE"
OWNER_ID = int((os.environ.get("OWNER_ID", "") or "8128498727").strip() or 0)
PORT = int(os.environ.get("PORT", "10000"))
BASE_URL = (os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL") or "http://localhost:%d" % PORT).rstrip("/")
HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.environ.get("SITES_DATA", os.path.join(HERE, "data"))
SITES_DIR = os.path.join(DATA, "sites")
TMP_DIR = os.path.join(DATA, "tmp")
DB_PATH = os.path.join(DATA, "sites.db")
BK_TOKEN = os.environ.get("BACKUP_GH_TOKEN", "").strip()
BK_REPO = os.environ.get("BACKUP_REPO", "").strip()
BK_BRANCH = os.environ.get("BACKUP_BRANCH", "main").strip()
BK_PATH = os.environ.get("BACKUP_PATH", "backup/sites.tar.enc").strip()
BK_MAX_MB = int(os.environ.get("BACKUP_MAX_MB", "60"))
SECRET_KEY = (os.environ.get("SITES_KEY") or "").encode() or hashlib.sha256(b"sites-bot:" + TOKEN.encode()).digest()
HOOK_SECRET = hashlib.sha256(b"hook:" + TOKEN.encode()).hexdigest()[:24]

# حدود (قابلة للتغيير من اللوحة: max_sites / trial_days / grace_days)
MAX_UPLOAD = 3 * 1024 * 1024
MAX_UNZIPPED = 8 * 1024 * 1024
MAX_FILE = 4 * 1024 * 1024
MAX_FILES = 200
TOTAL_CAP = int(os.environ.get("SITES_TOTAL_MB", "35")) * 1024 * 1024
ALLOWED_EXT = {".html", ".htm", ".css", ".js", ".mjs", ".json", ".txt", ".md", ".svg", ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".avif",
               ".woff", ".woff2", ".ttf", ".otf", ".mp3", ".mp4", ".webm", ".ogg", ".wav", ".xml", ".map", ".pdf", ".webmanifest"}
TEXT_EXT = {".html", ".htm", ".js", ".mjs", ".css", ".svg", ".json", ".xml", ".txt", ".md"}
MIME = {".html": "text/html; charset=utf-8", ".htm": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
        ".mjs": "text/javascript; charset=utf-8", ".json": "application/json", ".txt": "text/plain; charset=utf-8", ".md": "text/plain; charset=utf-8",
        ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
        ".ico": "image/x-icon", ".avif": "image/avif", ".woff": "font/woff", ".woff2": "font/woff2", ".ttf": "font/ttf", ".otf": "font/otf",
        ".mp3": "audio/mpeg", ".mp4": "video/mp4", ".webm": "video/webm", ".ogg": "audio/ogg", ".wav": "audio/wav", ".xml": "application/xml",
        ".map": "application/json", ".pdf": "application/pdf", ".webmanifest": "application/manifest+json"}
RESERVED = {"admin", "api", "report", "tg", "s", "static", "www", "bot", "health", "login", "root", "support"}
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{2,29}$")
CSP = "sandbox allow-scripts allow-forms allow-popups allow-modals allow-downloads"

B_NEW, B_MINE, B_SUB, B_HELP, B_PANEL = "🌐 موقع جديد", "📂 مواقعي", "💳 اشتراكي", "❓ مساعدة", "⚙️ لوحة المالك"
B_BACK, B_CANCEL, B_RANDOM = "🔙 رجوع للقائمة", "❌ إلغاء", "🎲 اسم عشوائي"
P_STATS, P_SITES, P_REPORTS, P_ORDERS, P_USER, P_PLANS, P_PM, P_SET, P_BC, P_BK = "📊 إحصائيات", "🌍 كل المواقع", "🚩 البلاغات", "🧾 الطلبات المعلقة", "👤 مستخدم", "💲 الخطط والأسعار", "🏦 طرق الدفع", "⚙️ إعدادات", "📣 إذاعة", "💾 نسخة احتياطية"
DAY = 86400


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# ---------------- Telegram ----------------
def api(method, **params):
    try:
        data = json.dumps(params).encode()
        req = urllib.request.Request("https://api.telegram.org/bot%s/%s" % (TOKEN, method), data=data, headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=60) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read())
        except Exception:
            return {"ok": False, "description": "http %s" % e.code}
    except Exception as e:
        return {"ok": False, "description": type(e).__name__}


def send(chat, text, kb=None):
    p = {"chat_id": chat, "text": (text or "-")[:4000], "disable_web_page_preview": True}
    if kb:
        p["reply_markup"] = kb
    return api("sendMessage", **p)


def rkb(rows):
    return {"keyboard": [[{"text": t} for t in row] for row in rows], "resize_keyboard": True}


def ikb(rows):
    return {"inline_keyboard": [[{"text": t, "callback_data": d} for t, d in row] for row in rows]}


def answer(cb_id, text="", alert=False):
    api("answerCallbackQuery", callback_query_id=cb_id, text=text[:190], show_alert=alert)


def download_tg(file_id):
    r = api("getFile", file_id=file_id)
    if not r.get("ok"):
        return None
    url = "https://api.telegram.org/file/bot%s/%s" % (TOKEN, r["result"]["file_path"])
    with urllib.request.urlopen(url, timeout=60) as resp:
        return resp.read(MAX_UPLOAD + 1)


# ---------------- DB ----------------
LOCK = threading.RLock()
_db = None
DIRTY = threading.Event()
_LAST_DIRTY = [0.0]


def db():
    global _db
    if _db is None:
        os.makedirs(DATA, exist_ok=True)
        os.makedirs(SITES_DIR, exist_ok=True)
        os.makedirs(TMP_DIR, exist_ok=True)
        _db = sqlite3.connect(DB_PATH, check_same_thread=False)
        _db.row_factory = sqlite3.Row
        _db.executescript("""
        CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, name TEXT, username TEXT, joined INTEGER, banned INTEGER DEFAULT 0, trial_start INTEGER DEFAULT 0, paid_until INTEGER DEFAULT 0, warned INTEGER DEFAULT 0);
        CREATE TABLE IF NOT EXISTS sites(slug TEXT PRIMARY KEY, user_id INTEGER, created INTEGER, updated INTEGER, bytes INTEGER, files INTEGER, status TEXT DEFAULT 'ok');
        CREATE TABLE IF NOT EXISTS reports(id INTEGER PRIMARY KEY AUTOINCREMENT, slug TEXT, ip TEXT, reason TEXT, note TEXT, ts INTEGER, status TEXT DEFAULT 'open');
        CREATE TABLE IF NOT EXISTS orders(id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, plan TEXT, days INTEGER, price TEXT, proof TEXT, status TEXT, created INTEGER, note TEXT);
        CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT);
        CREATE TABLE IF NOT EXISTS state(user_id INTEGER PRIMARY KEY, st TEXT, data TEXT);
        """)
        _db.commit()
    return _db


def q(sql, *args):
    with LOCK:
        return db().execute(sql, args).fetchall()


def q1(sql, *args):
    with LOCK:
        return db().execute(sql, args).fetchone()


def ex(sql, *args):
    with LOCK:
        cur = db().execute(sql, args)
        db().commit()
    if "INTO STATE" not in sql.upper():
        _LAST_DIRTY[0] = time.time()
        DIRTY.set()
    return cur


def get_set(k, default=""):
    r = q1("SELECT v FROM settings WHERE k=?", k)
    return r["v"] if r else default


def set_set(k, v):
    ex("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", k, str(v))


def get_int(k, default):
    try:
        return int(get_set(k, str(default)))
    except Exception:
        return default


def get_state(uid):
    r = q1("SELECT st, data FROM state WHERE user_id=?", uid)
    if not r:
        return "", {}
    try:
        return r["st"] or "", json.loads(r["data"] or "{}")
    except Exception:
        return r["st"] or "", {}


def set_state(uid, st, data=None):
    ex("INSERT INTO state(user_id,st,data) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET st=excluded.st, data=excluded.data", uid, st, json.dumps(data or {}, ensure_ascii=False))


# ---------------- encryption (stdlib only: BLAKE2b keystream + MAC) ----------------
def _keys():
    return hashlib.blake2b(b"enc", key=SECRET_KEY[:64], digest_size=32).digest(), hashlib.blake2b(b"mac", key=SECRET_KEY[:64], digest_size=32).digest()


def _stream(k, nonce, n):
    out = bytearray()
    c = 0
    while len(out) < n:
        out += hashlib.blake2b(nonce + c.to_bytes(8, "big"), key=k, digest_size=64).digest()
        c += 1
    return bytes(out[:n])


def _xor(a, b):
    return (int.from_bytes(a, "big") ^ int.from_bytes(b, "big")).to_bytes(len(a), "big") if a else b""


def encrypt(data: bytes) -> bytes:
    ke, km = _keys()
    nonce = secrets.token_bytes(16)
    ct = _xor(data, _stream(ke, nonce, len(data)))
    tag = hmac.new(km, nonce + ct, hashlib.sha256).digest()
    return b"SB1" + nonce + tag + ct


def decrypt(blob: bytes) -> bytes:
    if blob[:3] != b"SB1" or len(blob) < 51:
        raise ValueError("bad format")
    ke, km = _keys()
    nonce, tag, ct = blob[3:19], blob[19:51], blob[51:]
    if not hmac.compare_digest(tag, hmac.new(km, nonce + ct, hashlib.sha256).digest()):
        raise ValueError("bad key or corrupted")
    return _xor(ct, _stream(ke, nonce, len(ct)))


# ---------------- GitHub backup ----------------
BK = {"enabled": bool(BK_TOKEN and BK_REPO and "/" in BK_REPO), "ok": False, "write_ok": False, "restored": "", "last_ok": 0, "last_err": "", "n": 0}
_bk_lock = threading.Lock()


def gh(method, url, body=None, raw=False):
    req = urllib.request.Request("https://api.github.com" + url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": "Bearer " + BK_TOKEN, "Accept": "application/vnd.github.raw+json" if raw else "application/vnd.github+json",
                                          "User-Agent": "sites-bot", "X-GitHub-Api-Version": "2022-11-28"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            b = r.read()
            return r.status, (b if raw else json.loads(b or b"{}"))
    except urllib.error.HTTPError as e:
        return e.code, (b"" if raw else {})
    except Exception:
        return 0, (b"" if raw else {})


def build_archive() -> bytes:
    tmpdb = os.path.join(TMP_DIR, "db_copy.sqlite")
    with LOCK:
        a = db()
        if os.path.exists(tmpdb):
            os.remove(tmpdb)
        b = sqlite3.connect(tmpdb)
        a.backup(b)
        b.close()
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        t.add(tmpdb, arcname="sites.db")
        if os.path.isdir(SITES_DIR):
            t.add(SITES_DIR, arcname="sites")
    os.remove(tmpdb)
    return buf.getvalue()


def do_backup():
    if not BK["enabled"]:
        return False
    if not BK["write_ok"]:
        BK["last_err"] = "restore not confirmed"
        return False
    with _bk_lock:
        try:
            blob = encrypt(build_archive())
            if len(blob) > BK_MAX_MB * 1024 * 1024:
                BK["last_err"] = "too big (%d MB)" % (len(blob) // 1048576)
                return False
            st, j = gh("GET", "/repos/%s/contents/%s?ref=%s" % (BK_REPO, BK_PATH, BK_BRANCH))
            sha = j.get("sha") if st == 200 and isinstance(j, dict) else None
            if st not in (200, 404):
                BK["last_err"] = "github %s" % st
                return False
            body = {"message": "backup " + time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime()), "content": base64.b64encode(blob).decode(), "branch": BK_BRANCH}
            if sha:
                body["sha"] = sha
            st, j = gh("PUT", "/repos/%s/contents/%s" % (BK_REPO, BK_PATH), body)
            if st in (200, 201):
                BK.update(ok=True, last_ok=int(time.time()), last_err="", n=BK["n"] + 1)
                return True
            BK["last_err"] = "github %s" % st
            return False
        except Exception as e:
            BK["last_err"] = type(e).__name__
            return False


def _safe_extract(tf, dest):
    for m in tf.getmembers():
        n = os.path.normpath(m.name)
        if n.startswith("..") or os.path.isabs(n) or m.issym() or m.islnk() or not (m.isfile() or m.isdir()):
            raise ValueError("unsafe archive")
    tf.extractall(dest)


def restore():
    """بيرجّع: 'restored' / 'no_backup' / 'error:...'. كتابة النسخ ما بتتفعّل إلا بعد نتيجة مؤكدة (عشان نسخة فاضية ما تمسحش نسخة سليمة)."""
    global _db
    if not BK["enabled"]:
        BK["write_ok"] = False
        return "disabled"
    st, raw = gh("GET", "/repos/%s/contents/%s?ref=%s" % (BK_REPO, BK_PATH, BK_BRANCH), raw=True)
    if st == 404:
        BK.update(restored="no_backup", write_ok=True)
        return "no_backup"
    if st != 200:
        BK["restored"] = "error:github %s" % st
        return BK["restored"]
    try:
        tarbytes = decrypt(raw)
        os.makedirs(TMP_DIR, exist_ok=True)
        tmp = tempfile.mkdtemp(dir=TMP_DIR)
        with tarfile.open(fileobj=io.BytesIO(tarbytes), mode="r:gz") as t:
            _safe_extract(t, tmp)
        with LOCK:
            if _db is not None:
                _db.close()
                _db = None
            shutil.rmtree(SITES_DIR, ignore_errors=True)
            if os.path.exists(os.path.join(tmp, "sites")):
                shutil.copytree(os.path.join(tmp, "sites"), SITES_DIR)
            shutil.copyfile(os.path.join(tmp, "sites.db"), DB_PATH)
        shutil.rmtree(tmp, ignore_errors=True)
        BK.update(restored="restored", write_ok=True)
        return "restored"
    except Exception as e:
        BK["restored"] = "error:%s" % type(e).__name__
        BK["last_err"] = str(e)[:80]
        return BK["restored"]


def backup_loop():
    while True:
        time.sleep(20)
        try:
            if BK["enabled"] and not BK["write_ok"]:
                restore()
                continue
            if DIRTY.is_set() and time.time() - _LAST_DIRTY[0] > 45:
                DIRTY.clear()
                if not do_backup():
                    DIRTY.set()
                    time.sleep(120)
        except Exception as e:
            log("backup loop:", type(e).__name__)


# ---------------- site building / validation ----------------
class Bad(Exception):
    pass


FORM_RE = re.compile(r"<form\b[^>]*>", re.I)
ACTION_RE = re.compile(r"action\s*=\s*[\"']?\s*(https?:)?//", re.I)
INPUT_RE = re.compile(r"<input\b[^>]*>", re.I)
SENS_ATTR = re.compile(r"type\s*=\s*[\"']?password|autocomplete\s*=\s*[\"']?(cc-|current-password|new-password|one-time-code)|(name|id|placeholder)\s*=\s*[\"'][^\"']*(passw|pwd|cvv|cvc|card.?num|ccnum|credit.?card|\botp\b|iban|رقم البطاقة|كلمة السر|كلمة المرور|الرقم السري)", re.I)
MINER_RE = re.compile(r"coinhive|coin-hive|cryptonight|webminer|minero\.cc|authedmine|cryptoloot|jsecoin", re.I)
TG_EXFIL = re.compile(r"api\.telegram\.org/bot|discord(app)?\.com/api/webhooks", re.I)
BRANDS = re.compile(r"facebook|instagram|paypal|binance|whatsapp|gmail|microsoft|apple\s?id|icloud|netflix|vodafone|etisalat|orange\s?cash|instapay|fawry|بنك|فودافون|اتصالات|انستا|فيسبوك|واتساب", re.I)
LOGINISH = re.compile(r"log\s?in|sign\s?in|verify|account|تسجيل الدخول|دخول|تحقق|حسابك", re.I)


def scan_text(name, text):
    if MINER_RE.search(text):
        raise Bad("الملف %s فيه كود تعدين عملات." % name)
    if TG_EXFIL.search(text):
        raise Bad("الملف %s بيبعت بيانات لتيليجرام/ديسكورد مباشرة (ممنوع)." % name)
    if name.lower().endswith((".html", ".htm")):
        for f in FORM_RE.findall(text):
            if ACTION_RE.search(f):
                raise Bad("الملف %s فيه نموذج بيبعت لموقع خارجي (ممنوع)." % name)
        inputs = INPUT_RE.findall(text)
        for i in inputs:
            if SENS_ATTR.search(i):
                raise Bad("الملف %s فيه خانة كلمة سر/كارت/كود تحقق. المواقع اللي بتجمع بيانات حساسة ممنوعة." % name)
        if inputs and BRANDS.search(text) and LOGINISH.search(text) and FORM_RE.search(text):
            raise Bad("الملف %s شكله صفحة تسجيل دخول لخدمة معروفة (احتيال/تصيّد). ممنوع." % name)


def _norm(name):
    n = name.replace("\\", "/").lstrip("/")
    parts = [p for p in n.split("/") if p not in ("", ".")]
    if any(p == ".." or "\x00" in p or ":" in p for p in parts):
        raise Bad("مسار ملف غير آمن في الـ ZIP.")
    return "/".join(parts)


def build_site(raw: bytes, fname: str, dest: str):
    """بيكتب الموقع في dest بعد التحقق. بيرجّع (عدد الملفات، الحجم). بيرمي Bad برسالة مفهومة."""
    os.makedirs(dest, exist_ok=True)
    files = {}
    lf = (fname or "").lower()
    if lf.endswith((".html", ".htm")):
        files["index.html"] = raw
    elif lf.endswith(".zip"):
        try:
            z = zipfile.ZipFile(io.BytesIO(raw))
        except Exception:
            raise Bad("ملف الـ ZIP تالف.")
        infos = [i for i in z.infolist() if not i.is_dir()]
        if len(infos) > MAX_FILES:
            raise Bad("عدد الملفات كتير (الحد %d)." % MAX_FILES)
        if sum(i.file_size for i in infos) > MAX_UNZIPPED:
            raise Bad("حجم الموقع بعد فك الضغط كبير (الحد %d ميجا)." % (MAX_UNZIPPED // 1048576))
        names = []
        for i in infos:
            if ((i.external_attr >> 16) & 0o170000) == 0o120000:
                raise Bad("الـ ZIP فيه رابط رمزي (symlink) وده ممنوع.")
            n = _norm(i.filename)
            if not n or n.startswith("__MACOSX/") or n.split("/")[-1] in (".DS_Store", "Thumbs.db"):
                continue
            names.append((i, n))
        if not names:
            raise Bad("الـ ZIP فاضي.")
        tops = {n.split("/")[0] for _, n in names}
        strip = len(tops) == 1 and all("/" in n for _, n in names)
        for i, n in names:
            if strip:
                n = n.split("/", 1)[1]
            if i.file_size > MAX_FILE:
                raise Bad("الملف %s كبير (الحد %d ميجا للملف)." % (n, MAX_FILE // 1048576))
            with z.open(i) as f:
                data = f.read(MAX_FILE + 1)
            if len(data) > MAX_FILE:
                raise Bad("الملف %s كبير." % n)
            files[n] = data
    else:
        raise Bad("ابعت ملف .html أو .zip بس.")
    bad = [n for n in files if os.path.splitext(n)[1].lower() not in ALLOWED_EXT]
    if bad:
        raise Bad("أنواع ملفات غير مسموحة: %s\nالمسموح: html/css/js/صور/خطوط/صوت/فيديو/pdf/json." % "، ".join(sorted(bad)[:4]))
    if "index.html" not in files:
        htmls = [n for n in files if n.lower().endswith((".html", ".htm")) and "/" not in n]
        if len(htmls) == 1:
            files["index.html"] = files.pop(htmls[0])
        else:
            raise Bad("لازم يكون فيه ملف index.html في أول الموقع.")
    total = 0
    for n, data in files.items():
        ext = os.path.splitext(n)[1].lower()
        if ext in TEXT_EXT:
            scan_text(n, data[:2000000].decode("utf-8", errors="replace"))
        total += len(data)
        p = os.path.join(dest, *n.split("/"))
        if not os.path.realpath(p).startswith(os.path.realpath(dest) + os.sep):
            raise Bad("مسار غير آمن.")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(data)
    return len(files), total


def disk_used():
    t = 0
    for dp, dn, fn in os.walk(SITES_DIR):
        for f in fn:
            try:
                t += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return t


# ---------------- accounts / subscription ----------------
def now():
    return int(time.time())


def upsert_user(m):
    f = m["from"]
    name = ((f.get("first_name") or "") + " " + (f.get("last_name") or "")).strip()[:60]
    if q1("SELECT 1 FROM users WHERE id=?", f["id"]):
        with LOCK:
            db().execute("UPDATE users SET name=?, username=? WHERE id=?", (name, f.get("username") or "", f["id"]))
            db().commit()
    else:
        ex("INSERT INTO users(id,name,username,joined) VALUES(?,?,?,?)", f["id"], name, f.get("username") or "", now())


def user(uid):
    return q1("SELECT * FROM users WHERE id=?", uid)


def trial_days():
    return get_int("trial_days", 7)


def expiry(uid):
    u = user(uid)
    if not u:
        return 0
    t = (u["trial_start"] + trial_days() * DAY) if u["trial_start"] else 0
    return max(t, u["paid_until"] or 0)


def is_active(uid):
    u = user(uid)
    if not u or u["banned"]:
        return False
    if not u["trial_start"] and not (u["paid_until"] or 0):
        return True  # التجربة بتبدأ مع أول موقع
    return expiry(uid) > now()


def days_left(uid):
    e = expiry(uid)
    return max(0, math.ceil((e - now()) / DAY)) if e else trial_days()


def site_url(slug):
    return "%s/s/%s/" % (BASE_URL, slug)


def plans():
    try:
        return json.loads(get_set("plans", "[]"))
    except Exception:
        return []


def pms():
    try:
        return json.loads(get_set("pm", "[]"))
    except Exception:
        return []


def sub_text(uid):
    u = user(uid)
    e = expiry(uid)
    if not u or (not u["trial_start"] and not u["paid_until"]):
        s = "🎁 عندك تجربة مجانية %d يوم بتبدأ مع أول موقع تنشره." % trial_days()
    elif e > now():
        s = "✅ اشتراكك شغال. باقي %d يوم (لحد %s)." % (days_left(uid), time.strftime("%Y-%m-%d", time.localtime(e)))
    else:
        s = "⛔ اشتراكك خلص. مواقعك متوقفة لحد ما تجدد، وهتتمسح بعد %d يوم من انتهاء الاشتراك." % get_int("grace_days", 14)
    ps = plans()
    if ps:
        s += "\n\n💲 الخطط:\n" + "\n".join("• %s: %d يوم = %s" % (p["name"], p["days"], p["price"]) for p in ps)
    else:
        s += "\n\n(الخطط والأسعار لسه ما اتحددتش.)"
    return s


# ---------------- menus ----------------
def main_menu(uid):
    rows = [[B_NEW, B_MINE], [B_SUB, B_HELP]]
    if uid == OWNER_ID:
        rows.append([B_PANEL])
    return rkb(rows)


def panel_menu():
    return rkb([[P_STATS, P_SITES], [P_REPORTS, P_ORDERS], [P_USER, P_PLANS], [P_PM, P_SET], [P_BC, P_BK], [B_BACK]])


def home(uid, text=None):
    set_state(uid, "")
    send(uid, text or "أهلا بيك 🌐\nابعت ملف index.html أو ZIP فيه موقعك وهديك رابط عام يفتحه أي حد.", main_menu(uid))


HELP = ("❓ إزاي بيشتغل؟\n1) ابعت ملف index.html أو ZIP (الحد %d ميجا).\n2) اختار اسم للرابط.\n3) خد الرابط وشاركه.\n\n"
        "📌 مواقع ثابتة بس (HTML/CSS/JS/صور). مفيش PHP ولا سيرفر.\n🚫 ممنوع: صفحات تجمع كلمات سر/كروت/أكواد، تصيّد، تعدين. أي حد يقدر يبلّغ عن موقع، والمالك بيحذف المخالف.\n"
        "⏱ الاستضافة المجانية بتنام لما مفيش زوار، فأول فتح للرابط ممكن ياخد نص دقيقة.\n\nالاشتراك: تجربة مجانية، بعدها خطة بالدفع اليدوي من 💳 اشتراكي.") % (MAX_UPLOAD // 1048576)


# ---------------- user flows ----------------
def my_sites(uid):
    rows = q("SELECT * FROM sites WHERE user_id=? ORDER BY created", uid)
    if not rows:
        return send(uid, "مفيش مواقع لسه. ابعت ملف index.html أو ZIP.", main_menu(uid))
    kb = [[("%s%s" % ("⏸ " if r["status"] != "ok" else "🌐 ", r["slug"]), "ms:" + r["slug"])] for r in rows]
    send(uid, "📂 مواقعك (%d). اختار واحد:" % len(rows), ikb(kb))


def site_card(uid, slug, admin=False):
    r = q1("SELECT * FROM sites WHERE slug=?", slug)
    if not r or (not admin and r["user_id"] != uid):
        return send(uid, "الموقع مش موجود.")
    st = "شغال ✅" if (r["status"] == "ok" and is_active(r["user_id"])) else ("موقوف من الإدارة ⏸" if r["status"] != "ok" else "موقوف (انتهى الاشتراك) ⛔")
    txt = "🌐 %s\n🔗 %s\nالحالة: %s\n📦 %d ملف، %.1f KB" % (slug, site_url(slug), st, r["files"], r["bytes"] / 1024)
    if admin:
        txt += "\n👤 صاحبه: %d" % r["user_id"]
        n = q1("SELECT COUNT(*) c FROM reports WHERE slug=? AND status='open'", slug)["c"]
        txt += "\n🚩 بلاغات مفتوحة: %d" % n
        kb = ikb([[("🗑 حذف", "adel:" + slug), ("⏸ إيقاف" if r["status"] == "ok" else "▶️ تشغيل", "asus:" + slug)], [("🚫 حظر صاحبه وحذف مواقعه", "aban:%d" % r["user_id"])]])
    else:
        kb = ikb([[("🔄 تحديث الملفات", "mu:" + slug), ("🗑 حذف", "md:" + slug)]])
    send(uid, txt, kb)


def delete_site(slug):
    ex("DELETE FROM sites WHERE slug=?", slug)
    ex("DELETE FROM reports WHERE slug=?", slug)
    shutil.rmtree(os.path.join(SITES_DIR, slug), ignore_errors=True)


def handle_document(uid, m):
    doc = m.get("document")
    st, d = get_state(uid)
    if BK["enabled"] and not BK["write_ok"]:
        return send(uid, "⏳ الخدمة بتجهّز بياناتها بعد التشغيل. جرب بعد دقيقة.", main_menu(uid))
    if not is_active(uid):
        return send(uid, "⛔ اشتراكك خلص. جدد من 💳 اشتراكي عشان ترفع أو تحدّث مواقع.", main_menu(uid))
    fname = doc.get("file_name") or ""
    if (doc.get("file_size") or 0) > MAX_UPLOAD:
        return send(uid, "الملف كبير. الحد %d ميجا." % (MAX_UPLOAD // 1048576))
    if not fname.lower().endswith((".html", ".htm", ".zip")):
        return send(uid, "ابعت ملف .html أو .zip بس.")
    slug_upd = d.get("slug") if st == "update" else None
    if not slug_upd and q1("SELECT COUNT(*) c FROM sites WHERE user_id=?", uid)["c"] >= get_int("max_sites", 3) and uid != OWNER_ID:
        return send(uid, "وصلت للحد الأقصى من المواقع (%d). احذف موقع أو حدّث واحد موجود." % get_int("max_sites", 3), main_menu(uid))
    if disk_used() > TOTAL_CAP:
        return send(uid, "مساحة الاستضافة ممتلئة حاليا. كلم الإدارة.", main_menu(uid))
    raw = download_tg(doc["file_id"])
    if raw is None or len(raw) > MAX_UPLOAD:
        return send(uid, "تعذر تحميل الملف أو هو كبير.")
    stage = tempfile.mkdtemp(dir=TMP_DIR)
    try:
        nfiles, total = build_site(raw, fname, stage)
    except Bad as e:
        shutil.rmtree(stage, ignore_errors=True)
        return send(uid, "❌ " + str(e), main_menu(uid))
    except Exception as e:
        shutil.rmtree(stage, ignore_errors=True)
        log("build error", type(e).__name__)
        return send(uid, "❌ حصل خطأ في قراءة الملف.", main_menu(uid))
    if slug_upd:
        if not q1("SELECT 1 FROM sites WHERE slug=? AND user_id=?", slug_upd, uid):
            shutil.rmtree(stage, ignore_errors=True)
            return home(uid, "الموقع مش موجود.")
        return publish(uid, slug_upd, stage, nfiles, total, update=True)
    set_state(uid, "name", {"stage": stage, "files": nfiles, "bytes": total})
    send(uid, "✅ الملف سليم (%d ملف). اكتب اسم للرابط (إنجليزي صغير وأرقام وشرطة، 3-30 حرف) أو اختار عشوائي:" % nfiles, rkb([[B_RANDOM], [B_CANCEL]]))


def publish(uid, slug, stage, nfiles, total, update=False):
    dest = os.path.join(SITES_DIR, slug)
    with LOCK:
        if os.path.exists(dest):
            shutil.rmtree(dest, ignore_errors=True)
        shutil.move(stage, dest)
        if update:
            db().execute("UPDATE sites SET updated=?, bytes=?, files=? WHERE slug=?", (now(), total, nfiles, slug))
        else:
            db().execute("INSERT INTO sites(slug,user_id,created,updated,bytes,files,status) VALUES(?,?,?,?,?,?,'ok')", (slug, uid, now(), now(), total, nfiles))
            if not user(uid)["trial_start"]:
                db().execute("UPDATE users SET trial_start=? WHERE id=?", (now(), uid))
        db().commit()
    _LAST_DIRTY[0] = time.time()
    DIRTY.set()
    set_state(uid, "")
    extra = "" if update else "\n\n" + sub_text(uid).split("\n\n")[0]
    send(uid, ("🔄 اتحدّث الموقع!" if update else "🎉 موقعك اتنشر!") + "\n🔗 %s\n\n⏱ لو الاستضافة نايمة أول فتحة ممكن تاخد نص دقيقة.%s" % (site_url(slug), extra), main_menu(uid))


def on_name(uid, d, text):
    if (text or "") == B_RANDOM:
        slug = "site-" + secrets.token_hex(3)
    else:
        slug = (text or "").strip().lower()
    if not SLUG_RE.match(slug) or slug in RESERVED:
        return send(uid, "الاسم غير صالح. إنجليزي صغير/أرقام/شرطة (3-30 حرف). جرب تاني:")
    if q1("SELECT 1 FROM sites WHERE slug=?", slug):
        return send(uid, "الاسم ده مأخوذ. جرب اسم تاني:")
    if not os.path.isdir(d.get("stage", "")):
        return home(uid, "انتهت الجلسة، ابعت الملف تاني.")
    publish(uid, slug, d["stage"], d["files"], d["bytes"])


def cancel_state(uid):
    st, d = get_state(uid)
    if st == "name" and d.get("stage"):
        shutil.rmtree(d["stage"], ignore_errors=True)
    set_state(uid, "")


def start_payment(uid, idx):
    ps = plans()
    if not (0 <= idx < len(ps)):
        return
    p = ps[idx]
    ms = pms()
    if not ms:
        return send(uid, "طرق الدفع لسه ما اتحددتش. كلم الإدارة.", main_menu(uid))
    set_state(uid, "pay", {"plan": p["name"], "days": p["days"], "price": p["price"]})
    send(uid, "💳 %s: %d يوم = %s\n\nحوّل المبلغ بإحدى الطرق دي:\n%s\n\nوبعدين ابعت هنا صورة إثبات التحويل." % (
        p["name"], p["days"], p["price"], "\n".join("• %s: %s" % (x["title"], x.get("desc", "")) for x in ms)), rkb([[B_CANCEL]]))


def create_order(uid, d, proof):
    cur = ex("INSERT INTO orders(user_id,plan,days,price,proof,status,created) VALUES(?,?,?,?,?,'pending',?)", uid, d["plan"], d["days"], d["price"], proof, now())
    oid = cur.lastrowid
    set_state(uid, "")
    u = user(uid)
    send(uid, "✅ استلمنا إثبات الدفع (طلب #%d). هنفعّل اشتراكك بعد المراجعة." % oid, main_menu(uid))
    if OWNER_ID:
        cap = "🆕 طلب اشتراك #%d\n👤 %s%s (id %d)\n📦 %s: %d يوم = %s" % (oid, u["name"] if u else "", (" @" + u["username"]) if u and u["username"] else "", uid, d["plan"], d["days"], d["price"])
        api("sendPhoto", chat_id=OWNER_ID, photo=proof, caption=cap, reply_markup=ikb([[("✅ قبول", "aord:ok:%d" % oid), ("❌ رفض", "aord:no:%d" % oid)]]))


# ---------------- reports (HTTP side) ----------------
_rl = {}


def ip_hash(ip):
    return hashlib.sha256((ip + "|salt").encode()).hexdigest()[:16]


def add_report(slug, ip, reason, note):
    r = q1("SELECT user_id FROM sites WHERE slug=?", slug)
    if not r:
        return "none"
    h = ip_hash(ip)
    t = time.time()
    hits = [x for x in _rl.get(h, []) if t - x < 3600]
    if len(hits) >= 5:
        return "limit"
    _rl[h] = hits + [t]
    if q1("SELECT 1 FROM reports WHERE slug=? AND ip=? AND status='open'", slug, h):
        return "dup"
    cur = ex("INSERT INTO reports(slug,ip,reason,note,ts) VALUES(?,?,?,?,?)", slug, h, reason[:40], (note or "")[:300], now())
    n = q1("SELECT COUNT(DISTINCT ip) c FROM reports WHERE slug=? AND status='open'", slug)["c"]
    auto = ""
    if n >= get_int("auto_suspend", 3):
        ex("UPDATE sites SET status='suspended' WHERE slug=? AND status='ok'", slug)
        auto = "\n⏸ اتوقف تلقائيا (%d بلاغات)." % n
    if OWNER_ID:
        send(OWNER_ID, "🚩 بلاغ على %s\nالسبب: %s\n%s%s\n🔗 %s" % (slug, reason, note or "", auto, site_url(slug)),
             ikb([[("🗑 حذف", "adel:" + slug), ("⏸ إيقاف", "asus:" + slug)], [("✔ تجاهل", "arep:ok:%d" % cur.lastrowid), ("🚫 حظر صاحبه", "aban:%d" % r["user_id"])]]))
    return "ok"


# ---------------- owner panel ----------------
def stats(uid):
    users = q1("SELECT COUNT(*) c FROM users")["c"]
    sites = q1("SELECT COUNT(*) c FROM sites")["c"]
    sus = q1("SELECT COUNT(*) c FROM sites WHERE status!='ok'")["c"]
    rep = q1("SELECT COUNT(*) c FROM reports WHERE status='open'")["c"]
    po = q1("SELECT COUNT(*) c FROM orders WHERE status='pending'")["c"]
    act = q1("SELECT COUNT(*) c FROM users WHERE banned=0 AND trial_start>0 AND (paid_until>? OR trial_start+?>?)", now(), trial_days() * DAY, now())["c"]
    bk = "غير مفعّل" if not BK["enabled"] else ("آخر نسخة: %s" % (time.strftime("%H:%M %d/%m", time.localtime(BK["last_ok"])) if BK["last_ok"] else "لسه") + ((" | خطأ: " + BK["last_err"]) if BK["last_err"] else ""))
    send(uid, "📊 إحصائيات\n👥 مستخدمين: %d (نشطين %d)\n🌍 مواقع: %d (موقوف %d)\n🚩 بلاغات مفتوحة: %d\n🧾 طلبات معلقة: %d\n💾 المساحة: %.1f / %d MB\n☁️ النسخ: %s\n🔁 استرجاع: %s" % (
        users, act, sites, sus, rep, po, disk_used() / 1048576, TOTAL_CAP // 1048576, bk, BK["restored"] or "-"), panel_menu())


def all_sites(uid, page=0):
    rows = q("SELECT * FROM sites ORDER BY created DESC")
    if not rows:
        return send(uid, "مفيش مواقع.", panel_menu())
    per = 15
    chunk = rows[page * per:(page + 1) * per]
    kb = [[("%s%s (%d)" % ("⏸ " if r["status"] != "ok" else "", r["slug"], r["user_id"]), "as:" + r["slug"])] for r in chunk]
    nav = []
    if page > 0:
        nav.append(("⬅️", "alist:%d" % (page - 1)))
    if (page + 1) * per < len(rows):
        nav.append(("➡️", "alist:%d" % (page + 1)))
    if nav:
        kb.append(nav)
    send(uid, "🌍 المواقع (%d):" % len(rows), ikb(kb))


def open_reports(uid):
    rows = q("SELECT * FROM reports WHERE status='open' ORDER BY id DESC LIMIT 20")
    if not rows:
        return send(uid, "مفيش بلاغات مفتوحة ✅", panel_menu())
    for r in rows:
        send(uid, "🚩 #%d على %s\nالسبب: %s\n%s\n🔗 %s" % (r["id"], r["slug"], r["reason"], r["note"] or "", site_url(r["slug"])),
             ikb([[("🗑 حذف الموقع", "adel:" + r["slug"]), ("⏸ إيقاف", "asus:" + r["slug"])], [("✔ تجاهل", "arep:ok:%d" % r["id"])]]))


def pending_orders(uid):
    rows = q("SELECT * FROM orders WHERE status='pending' ORDER BY id")
    if not rows:
        return send(uid, "مفيش طلبات معلقة ✅", panel_menu())
    for o in rows:
        api("sendPhoto", chat_id=uid, photo=o["proof"], caption="🧾 طلب #%d\n👤 %d\n📦 %s: %d يوم = %s" % (o["id"], o["user_id"], o["plan"], o["days"], o["price"]),
            reply_markup=ikb([[("✅ قبول", "aord:ok:%d" % o["id"]), ("❌ رفض", "aord:no:%d" % o["id"])]]))


def plans_manage(uid):
    ps = plans()
    kb = [[("🗑 %s: %d يوم = %s" % (p["name"], p["days"], p["price"]), "aplan:del:%d" % i)] for i, p in enumerate(ps)]
    kb.append([("➕ خطة جديدة", "aplan:add")])
    send(uid, "💲 الخطط (اضغط خطة لحذفها):", ikb(kb))


def pm_manage(uid):
    ms = pms()
    kb = [[("🗑 %s" % x["title"], "apm:del:%d" % i)] for i, x in enumerate(ms)]
    kb.append([("➕ طريقة دفع", "apm:add")])
    send(uid, "🏦 طرق الدفع (اضغط لحذف):\n" + ("\n".join("• %s: %s" % (x["title"], x.get("desc", "")) for x in ms) or "لا يوجد"), ikb(kb))


def settings_view(uid):
    send(uid, "⚙️ الإعدادات\n• أيام التجربة: %d\n• أقصى عدد مواقع للمستخدم: %d\n• أيام السماح قبل الحذف بعد انتهاء الاشتراك: %d\n• بلاغات الإيقاف التلقائي: %d" % (
        trial_days(), get_int("max_sites", 3), get_int("grace_days", 14), get_int("auto_suspend", 3)),
        ikb([[("أيام التجربة", "aset:trial_days"), ("أقصى مواقع", "aset:max_sites")], [("أيام السماح", "aset:grace_days"), ("بلاغات الإيقاف", "aset:auto_suspend")]]))


def user_card(uid, tid):
    u = user(tid)
    if not u:
        return send(uid, "المستخدم مش موجود.", panel_menu())
    n = q1("SELECT COUNT(*) c FROM sites WHERE user_id=?", tid)["c"]
    e = expiry(tid)
    send(uid, "👤 %s%s\nID: %d\n🌍 مواقع: %d\n⏳ ينتهي: %s\n🚫 محظور: %s" % (u["name"], (" @" + u["username"]) if u["username"] else "", tid, n, time.strftime("%Y-%m-%d", time.localtime(e)) if e else "لم يبدأ", "نعم" if u["banned"] else "لا"),
         ikb([[("➕ أيام", "agrant:%d" % tid), ("🚫 حظر" if not u["banned"] else "✅ فك الحظر", "abanx:%d" % tid)]]))


def ban_user(tid):
    ex("UPDATE users SET banned=1 WHERE id=?", tid)
    for r in q("SELECT slug FROM sites WHERE user_id=?", tid):
        delete_site(r["slug"])


def broadcast(d):
    ok = bad = 0
    for r in q("SELECT id FROM users WHERE banned=0"):
        x = api("sendMessage", chat_id=r["id"], text=d["text"][:4000])
        if x.get("ok"):
            ok += 1
        else:
            bad += 1
        time.sleep(0.06)
    return ok, bad


STATE_OWNER = {"plan_name", "plan_days", "plan_price", "pm_title", "pm_desc", "set", "uinfo", "grant", "bc", "reject_reason"}


def handle_state(uid, st, d, text, photo):
    if st == "name":
        return on_name(uid, d, text)
    if st == "update":
        return send(uid, "ابعت ملف index.html أو ZIP الجديد (أو ❌ إلغاء).")
    if st == "pay":
        if photo:
            return create_order(uid, d, photo)
        return send(uid, "ابعت صورة إثبات التحويل، أو ❌ إلغاء.")
    if st in STATE_OWNER and uid != OWNER_ID:
        set_state(uid, "")
        return home(uid)
    if st == "plan_name":
        d["name"] = (text or "").strip()[:30]
        set_state(uid, "plan_days", d)
        return send(uid, "عدد الأيام (رقم):")
    if st == "plan_days":
        try:
            d["days"] = int((text or "").strip())
            assert 1 <= d["days"] <= 3650
        except Exception:
            return send(uid, "اكتب رقم أيام صحيح.")
        set_state(uid, "plan_price", d)
        return send(uid, "السعر (نص، مثال: 50 جنيه):")
    if st == "plan_price":
        ps = plans()
        ps.append({"name": d["name"], "days": d["days"], "price": (text or "").strip()[:30]})
        set_set("plans", json.dumps(ps, ensure_ascii=False))
        set_state(uid, "")
        return send(uid, "✅ اتضافت الخطة.", panel_menu())
    if st == "pm_title":
        d["title"] = (text or "").strip()[:40]
        set_state(uid, "pm_desc", d)
        return send(uid, "تفاصيل التحويل (رقم/حساب):")
    if st == "pm_desc":
        ms = pms()
        ms.append({"title": d["title"], "desc": (text or "").strip()[:200]})
        set_set("pm", json.dumps(ms, ensure_ascii=False))
        set_state(uid, "")
        return send(uid, "✅ اتضافت طريقة الدفع.", panel_menu())
    if st == "set":
        try:
            v = int((text or "").strip())
            assert 0 <= v <= 3650
        except Exception:
            return send(uid, "اكتب رقم صحيح.")
        set_set(d["key"], v)
        set_state(uid, "")
        return send(uid, "✅ تم.", panel_menu())
    if st == "uinfo":
        t = (text or "").strip()
        set_state(uid, "")
        if not t.isdigit():
            return send(uid, "ابعت ID رقمي.", panel_menu())
        return user_card(uid, int(t))
    if st == "grant":
        try:
            n = int((text or "").strip())
            assert -3650 <= n <= 3650
        except Exception:
            return send(uid, "اكتب عدد أيام (رقم).")
        tid = d["uid"]
        u = user(tid)
        if not u:
            set_state(uid, "")
            return send(uid, "المستخدم مش موجود.", panel_menu())
        base = max(now(), u["paid_until"] or 0) if n > 0 else (u["paid_until"] or 0)
        ex("UPDATE users SET paid_until=? WHERE id=?", base + n * DAY, tid)
        set_state(uid, "")
        if n > 0:
            send(tid, "🎁 اتضاف %d يوم لاشتراكك." % n, main_menu(tid))
        return send(uid, "✅ تم.", panel_menu())
    if st == "bc":
        set_state(uid, "")
        ok, bad = broadcast({"text": text or "-"})
        return send(uid, "📣 وصلت %d، فشلت %d." % (ok, bad), panel_menu())
    if st == "reject_reason":
        o = q1("SELECT * FROM orders WHERE id=?", d["id"])
        set_state(uid, "")
        if o and o["status"] == "pending":
            reason = "" if (text or "").strip() == "/skip" else (text or "").strip()[:200]
            ex("UPDATE orders SET status='rejected', note=? WHERE id=?", reason, o["id"])
            send(o["user_id"], "❌ تم رفض طلب الاشتراك #%d.%s" % (o["id"], ("\nالسبب: " + reason) if reason else ""), main_menu(o["user_id"]))
        return send(uid, "تم.", panel_menu())
    set_state(uid, "")
    return home(uid)


def on_message(m):
    if m.get("chat", {}).get("type") != "private" or "from" not in m:
        return
    uid = m["from"]["id"]
    upsert_user(m)
    u = user(uid)
    text = (m.get("text") or m.get("caption") or "").strip()
    photo = m["photo"][-1]["file_id"] if m.get("photo") else ""
    if u and u["banned"]:
        return send(uid, "⛔ حسابك محظور.")
    if text.startswith("/start") or text == B_BACK:
        cancel_state(uid)
        return home(uid)
    if text == B_CANCEL:
        cancel_state(uid)
        return home(uid, "اتلغى.")
    st, d = get_state(uid)
    if st and text in (B_NEW, B_MINE, B_SUB, B_HELP):
        cancel_state(uid)
        st, d = "", {}
    if m.get("document"):
        if st not in ("", "update", "name"):
            return send(uid, "خلّص الخطوة الحالية الأول أو اضغط ❌ إلغاء.")
        if st == "name":
            cancel_state(uid)
            st, d = "", {}
        return handle_document(uid, m)
    if st == "support":
        set_state(uid, "")
        if OWNER_ID:
            api("copyMessage", chat_id=OWNER_ID, from_chat_id=m["chat"]["id"], message_id=m["message_id"])
            send(OWNER_ID, "📩 دعم من %s (id %d)" % (u["name"] if u else "", uid), ikb([[("💬 رد", "sup:%d" % uid)]]))
        return send(uid, "✅ وصلت رسالتك.", main_menu(uid))
    if st == "reply" and uid == OWNER_ID:
        set_state(uid, "")
        r = api("copyMessage", chat_id=d["to"], from_chat_id=m["chat"]["id"], message_id=m["message_id"])
        return send(uid, "✅ وصلت." if r.get("ok") else "❌ تعذر الإرسال.", panel_menu())
    if st:
        return handle_state(uid, st, d, text, photo)
    if text == B_NEW:
        return send(uid, "ابعت ملف index.html أو ZIP فيه موقعك (الحد %d ميجا)." % (MAX_UPLOAD // 1048576), main_menu(uid))
    if text == B_MINE:
        return my_sites(uid)
    if text == B_SUB:
        ps = plans()
        kb = [[("%s: %d يوم = %s" % (p["name"], p["days"], p["price"]), "pl:%d" % i)] for i, p in enumerate(ps)]
        return send(uid, sub_text(uid), ikb(kb) if kb else main_menu(uid))
    if text == B_HELP:
        set_state(uid, "support", {})
        return send(uid, HELP + "\n\n✍️ لو عندك سؤال اكتبه دلوقتي وهيوصل للإدارة (أو ❌ إلغاء).", rkb([[B_CANCEL]]))
    if uid == OWNER_ID:
        if text == B_PANEL:
            return send(uid, "⚙️ لوحة المالك", panel_menu())
        if text == P_STATS:
            return stats(uid)
        if text == P_SITES:
            return all_sites(uid)
        if text == P_REPORTS:
            return open_reports(uid)
        if text == P_ORDERS:
            return pending_orders(uid)
        if text == P_USER:
            set_state(uid, "uinfo", {})
            return send(uid, "ابعت ID المستخدم:", rkb([[B_CANCEL]]))
        if text == P_PLANS:
            return plans_manage(uid)
        if text == P_PM:
            return pm_manage(uid)
        if text == P_SET:
            return settings_view(uid)
        if text == P_BC:
            set_state(uid, "bc", {})
            return send(uid, "اكتب نص الإذاعة:", rkb([[B_CANCEL]]))
        if text == P_BK:
            ok = do_backup()
            return send(uid, ("✅ اتعملت نسخة احتياطية." if ok else "❌ فشلت النسخة: %s" % (BK["last_err"] or "غير مفعّل")), panel_menu())
    if photo or text:
        send(uid, "ابعت ملف index.html أو ZIP عشان أنشر موقعك، أو اختار من القائمة 👇", main_menu(uid))


def on_callback(c):
    uid = c["from"]["id"]
    data = c.get("data") or ""
    msg = c.get("message") or {}
    cid, mid = msg.get("chat", {}).get("id"), msg.get("message_id")
    owner = uid == OWNER_ID
    u = user(uid)
    if u and u["banned"]:
        return answer(c["id"], "محظور", True)
    if data == "noop":
        return answer(c["id"])
    kind, _, arg = data.partition(":")
    if kind == "pl":
        answer(c["id"])
        return start_payment(uid, int(arg))
    if kind in ("ms", "mu", "md", "md2"):
        if not q1("SELECT 1 FROM sites WHERE slug=? AND user_id=?", arg, uid):
            return answer(c["id"], "الموقع مش موجود", True)
        answer(c["id"])
        if kind == "ms":
            return site_card(uid, arg)
        if kind == "mu":
            set_state(uid, "update", {"slug": arg})
            return send(uid, "ابعت ملف index.html أو ZIP الجديد لـ %s:" % arg, rkb([[B_CANCEL]]))
        if kind == "md":
            return send(uid, "متأكد من حذف %s؟" % arg, ikb([[("🗑 نعم احذف", "md2:" + arg), ("إلغاء", "noop")]]))
        delete_site(arg)
        return send(uid, "🗑 اتحذف.", main_menu(uid))
    if not owner:
        return answer(c["id"], "غير مسموح", True)
    if kind == "sup":
        set_state(uid, "reply", {"to": int(arg)})
        answer(c["id"])
        return send(uid, "اكتب ردك:", rkb([[B_CANCEL]]))
    if kind == "alist":
        answer(c["id"])
        return all_sites(uid, int(arg))
    if kind == "as":
        answer(c["id"])
        return site_card(uid, arg, admin=True)
    if kind == "adel":
        answer(c["id"])
        return send(uid, "حذف الموقع %s نهائيا؟" % arg, ikb([[("🗑 نعم", "adel2:" + arg), ("إلغاء", "noop")]]))
    if kind == "adel2":
        delete_site(arg)
        return answer(c["id"], "اتحذف", True)
    if kind == "asus":
        r = q1("SELECT status FROM sites WHERE slug=?", arg)
        if not r:
            return answer(c["id"], "مش موجود", True)
        ex("UPDATE sites SET status=? WHERE slug=?", "ok" if r["status"] != "ok" else "suspended", arg)
        if r["status"] != "ok":
            ex("UPDATE reports SET status='done' WHERE slug=?", arg)
        return answer(c["id"], "اتغيّرت الحالة", True)
    if kind == "aban":
        ban_user(int(arg))
        return answer(c["id"], "اتحظر وحُذفت مواقعه", True)
    if kind == "abanx":
        tid = int(arg)
        t = user(tid)
        if t and t["banned"]:
            ex("UPDATE users SET banned=0 WHERE id=?", tid)
            return answer(c["id"], "اتفك الحظر", True)
        ban_user(tid)
        return answer(c["id"], "اتحظر وحُذفت مواقعه", True)
    if kind == "agrant":
        set_state(uid, "grant", {"uid": int(arg)})
        answer(c["id"])
        return send(uid, "اكتب عدد الأيام (سالب للخصم):", rkb([[B_CANCEL]]))
    if kind == "arep":
        _, _, rid = arg.partition(":")
        ex("UPDATE reports SET status='done' WHERE id=?", int(rid))
        return answer(c["id"], "تم تجاهله")
    if kind == "aplan":
        if arg == "add":
            set_state(uid, "plan_name", {})
            answer(c["id"])
            return send(uid, "اسم الخطة (مثال: شهري):", rkb([[B_CANCEL]]))
        ps = plans()
        i = int(arg.split(":")[1])
        if 0 <= i < len(ps):
            ps.pop(i)
            set_set("plans", json.dumps(ps, ensure_ascii=False))
        answer(c["id"], "تم الحذف")
        return plans_manage(uid)
    if kind == "apm":
        if arg == "add":
            set_state(uid, "pm_title", {})
            answer(c["id"])
            return send(uid, "اسم طريقة الدفع (مثال: فودافون كاش):", rkb([[B_CANCEL]]))
        ms = pms()
        i = int(arg.split(":")[1])
        if 0 <= i < len(ms):
            ms.pop(i)
            set_set("pm", json.dumps(ms, ensure_ascii=False))
        answer(c["id"], "تم الحذف")
        return pm_manage(uid)
    if kind == "aset":
        if arg not in ("trial_days", "max_sites", "grace_days", "auto_suspend"):
            return answer(c["id"])
        set_state(uid, "set", {"key": arg})
        answer(c["id"])
        return send(uid, "اكتب القيمة الجديدة (رقم):", rkb([[B_CANCEL]]))
    if kind == "aord":
        act, _, oid = arg.partition(":")
        o = q1("SELECT * FROM orders WHERE id=?", int(oid))
        if not o or o["status"] != "pending":
            return answer(c["id"], "اتعالج قبل كده", True)
        if act == "ok":
            tu = user(o["user_id"])
            base = max(now(), (tu["paid_until"] or 0)) if tu else now()
            ex("UPDATE users SET paid_until=? WHERE id=?", base + o["days"] * DAY, o["user_id"])
            ex("UPDATE orders SET status='approved' WHERE id=?", o["id"])
            send(o["user_id"], "✅ تم تفعيل اشتراكك: +%d يوم. باقي %d يوم." % (o["days"], days_left(o["user_id"])), main_menu(o["user_id"]))
            api("editMessageReplyMarkup", chat_id=cid, message_id=mid, reply_markup=ikb([[("✅ اتفعّل", "noop")]]))
            return answer(c["id"], "اتفعّل")
        api("editMessageReplyMarkup", chat_id=cid, message_id=mid, reply_markup=ikb([[("❌ جاري الرفض", "noop")]]))
        set_state(uid, "reject_reason", {"id": o["id"]})
        answer(c["id"])
        return send(uid, "اكتب سبب الرفض (أو /skip):", rkb([[B_CANCEL]]))
    answer(c["id"])


def handle_update(u):
    try:
        if "message" in u:
            on_message(u["message"])
        elif "callback_query" in u:
            on_callback(u["callback_query"])
    except Exception as e:
        log("update error:", type(e).__name__, str(e)[:200])


# ---------------- janitor ----------------
def janitor_once():
    grace = get_int("grace_days", 14) * DAY
    for u in q("SELECT * FROM users WHERE trial_start>0 OR paid_until>0"):
        e = expiry(u["id"])
        n = q1("SELECT COUNT(*) c FROM sites WHERE user_id=?", u["id"])["c"]
        if n and e and now() > e + grace:
            for r in q("SELECT slug FROM sites WHERE user_id=?", u["id"]):
                delete_site(r["slug"])
            send(u["id"], "🗑 اتمسحت مواقعك بعد انتهاء الاشتراك بـ %d يوم." % (grace // DAY), main_menu(u["id"]))
        elif n and e and 0 < e - now() < 2 * DAY and u["warned"] != e:
            ex("UPDATE users SET warned=? WHERE id=?", e, u["id"])
            send(u["id"], "⏰ اشتراكك هيخلص قريب (%d يوم). جدد من 💳 اشتراكي عشان مواقعك تفضل شغالة." % days_left(u["id"]), main_menu(u["id"]))
    if os.path.isdir(TMP_DIR):
        for name in os.listdir(TMP_DIR):
            p = os.path.join(TMP_DIR, name)
            try:
                if os.path.isdir(p) and time.time() - os.path.getmtime(p) > 3600:
                    shutil.rmtree(p, ignore_errors=True)
            except OSError:
                pass


def janitor_loop():
    while True:
        time.sleep(3600)
        try:
            janitor_once()
        except Exception as e:
            log("janitor:", type(e).__name__)


# ---------------- HTTP ----------------
def page(title, body, code=200):
    h = ("<!doctype html><html lang=ar dir=rtl><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'><title>%s</title>"
         "<body style='font-family:system-ui,sans-serif;max-width:560px;margin:12vh auto;padding:0 16px;text-align:center;color:#222'>%s</body></html>") % (escape(title), body)
    return code, h.encode(), "text/html; charset=utf-8"


REPORT_REASONS = ["تصيّد / احتيال", "محتوى مخالف", "برمجيات خبيثة", "أخرى"]
BADGE = '<a href="/report/%s" style="position:fixed;bottom:6px;left:6px;z-index:2147483647;font:12px sans-serif;background:#fff;color:#555;border:1px solid #ddd;border-radius:6px;padding:3px 8px;text-decoration:none;opacity:.85">🚩 إبلاغ</a>'


def serve_site(slug, rel):
    r = q1("SELECT * FROM sites WHERE slug=?", slug)
    if not r:
        return page("غير موجود", "<h2>الموقع ده مش موجود</h2>", 404)
    if r["status"] != "ok":
        return page("موقوف", "<h2>⏸ الموقع ده موقوف من الإدارة</h2>", 403)
    if not is_active(r["user_id"]):
        return page("منتهي", "<h2>⛔ اشتراك صاحب الموقع انتهى</h2>", 402)
    base = os.path.realpath(os.path.join(SITES_DIR, slug))
    rel = urllib.parse.unquote(rel).replace("\\", "/")
    if "\x00" in rel:
        return page("خطأ", "<h2>طلب غير صالح</h2>", 400)
    p = os.path.realpath(os.path.join(base, rel.lstrip("/")))
    if os.path.isdir(p):
        p = os.path.join(p, "index.html")
    if not (p == base or p.startswith(base + os.sep)) or not os.path.isfile(p):
        return page("غير موجود", "<h2>الصفحة دي مش موجودة</h2>", 404)
    ext = os.path.splitext(p)[1].lower()
    with open(p, "rb") as f:
        body = f.read()
    ctype = MIME.get(ext, "application/octet-stream")
    if ext in (".html", ".htm"):
        b = (BADGE % slug).encode()
        i = body.lower().rfind(b"</body>")
        body = (body[:i] + b + body[i:]) if i >= 0 else body + b
    return 200, body, ctype


class Handler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "sites"

    def log_message(self, *a):
        pass

    def _send(self, code, body, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", CSP)
        self.send_header("Cache-Control", "public, max-age=60")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _ip(self):
        xf = self.headers.get("X-Forwarded-For", "")
        return (xf.split(",")[0].strip() if xf else self.client_address[0]) or "?"

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        try:
            path = self.path.split("?")[0]
            if path in ("/", "/health"):
                return self._send(*page("sites", "<h2>🌐 Sites hosting bot</h2><p>ok</p>"))
            if path.startswith("/s/"):
                rest = path[3:]
                slug, _, rel = rest.partition("/")
                if "/" not in rest:
                    self.send_response(301)
                    self.send_header("Location", "/s/%s/" % slug)
                    self.send_header("Content-Length", "0")
                    self.end_headers()
                    return
                return self._send(*serve_site(slug.lower(), rel))
            if path.startswith("/report/"):
                slug = path[8:].strip("/").lower()
                if not SLUG_RE.match(slug) or not q1("SELECT 1 FROM sites WHERE slug=?", slug):
                    return self._send(*page("غير موجود", "<h2>الموقع مش موجود</h2>", 404))
                opts = "".join("<option>%s</option>" % escape(x) for x in REPORT_REASONS)
                body = ("<h2>🚩 إبلاغ عن موقع</h2><p>%s</p><form method=post><select name=reason style='font-size:16px;padding:6px;width:100%%'>%s</select><br><br>"
                        "<textarea name=note maxlength=300 rows=4 placeholder='تفاصيل (اختياري)' style='width:100%%;font-size:16px'></textarea><br><br>"
                        "<button style='font-size:16px;padding:8px 20px'>إرسال البلاغ</button></form>") % (escape(slug), opts)
                return self._send(*page("إبلاغ", body), {"Cache-Control": "no-store"})
            return self._send(*page("غير موجود", "<h2>404</h2>", 404))
        except Exception as e:
            log("http error", type(e).__name__)
            try:
                self._send(*page("خطأ", "<h2>خطأ</h2>", 500))
            except Exception:
                pass

    def do_POST(self):
        try:
            path = self.path.split("?")[0]
            n = min(int(self.headers.get("Content-Length") or 0), 1 << 20)
            raw = self.rfile.read(n) if n else b""
            if path == "/tg/" + HOOK_SECRET:
                try:
                    UPDATES.put_nowait(json.loads(raw))
                except Exception:
                    pass
                return self._send(200, b"ok", "text/plain")
            if path.startswith("/report/"):
                slug = path[8:].strip("/").lower()
                f = urllib.parse.parse_qs(raw.decode("utf-8", errors="replace"))
                res = add_report(slug, self._ip(), (f.get("reason", ["أخرى"])[0] or "أخرى"), (f.get("note", [""])[0]))
                msg = {"ok": "✅ وصل بلاغك. شكرا.", "dup": "✅ بلاغك مسجّل بالفعل.", "limit": "كتير بلاغات. حاول بعدين.", "none": "الموقع مش موجود."}[res]
                return self._send(*page("إبلاغ", "<h2>%s</h2>" % msg), {"Cache-Control": "no-store"})
            return self._send(*page("غير موجود", "<h2>404</h2>", 404))
        except Exception as e:
            log("http post error", type(e).__name__)
            try:
                self._send(*page("خطأ", "<h2>خطأ</h2>", 500))
            except Exception:
                pass


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    allow_reuse_address = True


UPDATES = queue.Queue(maxsize=500)


def worker():
    while True:
        u = UPDATES.get()
        handle_update(u)


def poll_loop():
    offset = 0
    api("deleteWebhook", drop_pending_updates=False)
    while True:
        r = api("getUpdates", offset=offset, timeout=30, allowed_updates=["message", "callback_query"])
        if not r.get("ok"):
            time.sleep(3)
            continue
        for u in r["result"]:
            offset = u["update_id"] + 1
            UPDATES.put(u)


def shutdown(*a):
    log("shutting down: final backup")
    try:
        if DIRTY.is_set():
            do_backup()
    finally:
        os._exit(0)


def main():
    if ":" not in TOKEN:
        print("ضع توكن البوت: متغير BOT_TOKEN.")
        sys.exit(1)
    os.makedirs(DATA, exist_ok=True)
    os.makedirs(TMP_DIR, exist_ok=True)
    srv = Server(("0.0.0.0", PORT), Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    log("http on", PORT)
    for i in range(3):
        res = restore()
        log("backup restore:", res)
        if not res.startswith("error"):
            break
        time.sleep(5)
    db()
    for p in (signal.SIGTERM, signal.SIGINT):
        signal.signal(p, shutdown)
    threading.Thread(target=worker, daemon=True).start()
    threading.Thread(target=backup_loop, daemon=True).start()
    threading.Thread(target=janitor_loop, daemon=True).start()
    if os.environ.get("PUBLIC_URL") or os.environ.get("RENDER_EXTERNAL_URL"):
        r = api("setWebhook", url="%s/tg/%s" % (BASE_URL, HOOK_SECRET), allowed_updates=["message", "callback_query"], drop_pending_updates=False)
        log("webhook:", r.get("ok"), r.get("description", ""))
        while True:
            time.sleep(3600)
    else:
        poll_loop()


if __name__ == "__main__":
    main()
