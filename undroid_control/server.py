"""Persistent host-side Android sessions. Start with the project venv."""
import asyncio
import hashlib
import hmac
import os
import re
import secrets
import shutil
import sqlite3
import time
import uuid
import zipfile
from pathlib import Path
from urllib.parse import unquote

from aiohttp import web
from playwright.async_api import async_playwright
from relay import relay
from screen_video import stream
from direct_video import direct_video

HERE = Path(__file__).resolve().parent
STORE = Path(os.environ.get("UNDROID_STORE", Path(os.environ["LOCALAPPDATA"]) / "UndroidControl"))
SITE = Path.home() / "Undroid-T9/.build/site"
ORIGIN = "http://127.0.0.1:8793"
PUBLIC = "https://undroid.bbear.kr"
MAX_APK = 500_000_000
PART_SIZE = 8 * 1024**2
WIDTH, HEIGHT = 540, 960
COOKIE = "__Secure-undroid_control"
KEYS = {"back": "Escape", "enter": "Enter", "backspace": "Backspace", "tab": "Tab",
        "left": "ArrowLeft", "right": "ArrowRight", "up": "ArrowUp", "down": "ArrowDown",
        "space": "Space"}
live = {}
guard = asyncio.Lock()
runtime_token = secrets.token_urlsafe(32)


def fail(status, message):
    raise {400: web.HTTPBadRequest, 401: web.HTTPUnauthorized, 404: web.HTTPNotFound,
           409: web.HTTPConflict}[status](text=message)


def session(sid):
    row = db.execute("SELECT name, cpus, memory_mib FROM sessions WHERE id=?", (sid,)).fetchone()
    if not row:
        fail(404, "세션을 찾을 수 없습니다.")
    return {"id": sid, "name": row[0], "running": sid in live, "cpus": row[1], "memoryMiB": row[2]}


def profile(sid):
    return STORE / "profiles" / sid


@web.middleware
async def authenticate(req, handler):
    if req.method == "POST" and (req.headers.get("Origin", PUBLIC) != PUBLIC or
                                 req.headers.get("Sec-Fetch-Site") == "cross-site"):
        raise web.HTTPForbidden()
    token = req.cookies.get(COOKIE, "")
    digest = hashlib.sha256(token.encode()).digest()
    allowed = db.execute("SELECT 1 FROM logins WHERE hash=? AND expires>?", (digest, time.time())).fetchone()
    if not allowed and req.path not in ("/control", "/control/", "/control/login"):
        fail(401, "로그인이 필요합니다.")
    req["allowed"] = bool(allowed)
    response = await handler(req)
    response.headers.update({"Cache-Control": "private, no-store", "X-Frame-Options": "DENY",
                             "X-Content-Type-Options": "nosniff", "Referrer-Policy": "no-referrer"})
    return response


async def index(req):
    return web.Response(text=(HERE / ("panel.html" if req["allowed"] else "login.html")).read_text("utf-8"),
                        content_type="text/html")


async def login(req):
    data = await body(req)
    value = data.get("password")
    if not isinstance(value, str) or not hmac.compare_digest(password.encode(), value.encode()):
        fail(401, "비밀번호를 확인해 주세요.")
    token = secrets.token_urlsafe(32)
    db.execute("DELETE FROM logins WHERE expires<=?", (time.time(),))
    db.execute("INSERT INTO logins VALUES (?,?)", (hashlib.sha256(token.encode()).digest(), time.time()+259200))
    res = web.Response(status=204)
    res.set_cookie(COOKIE, token, max_age=259200, path="/control", secure=True, httponly=True, samesite="Strict")
    return res


async def logout(req):
    db.execute("DELETE FROM logins WHERE hash=?", (hashlib.sha256(req.cookies[COOKIE].encode()).digest(),))
    res = web.Response(status=204)
    res.del_cookie(COOKIE, path="/control")
    return res


async def body(req):
    if req.content_type != "application/json" or req.content_length and req.content_length > 8192:
        fail(400, "작은 JSON 객체를 보내세요.")
    try:
        value = await req.json()
    except ValueError:
        fail(400, "JSON 형식을 확인하세요.")
    if not isinstance(value, dict):
        fail(400, "JSON 객체가 필요합니다.")
    return value


async def listing(req):
    return web.json_response([session(sid) for sid, in db.execute("SELECT id FROM sessions ORDER BY name")])


def valid_name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 64 or not value.isprintable():
        fail(400, "이름은 1~64자로 입력하세요.")
    return value.strip()


def default_name():
    used = {name for name, in db.execute("SELECT name FROM sessions")}
    name = "기본 세션"
    index = 1
    while name in used:
        index += 1
        name = f"기본 세션 {index}"
    return name


async def create(req):
    data = await body(req)
    source = req.match_info.get("sid")
    async with guard:
        value = data.get("name")
        name = default_name() if not source and value in (None, "") else valid_name(value)
        if db.execute("SELECT 1 FROM sessions WHERE name=? COLLATE NOCASE", (name,)).fetchone():
            fail(409, "이미 사용 중인 이름입니다.")
        sid = uuid.uuid4().hex
        if source:
            session(source)
            if source in live:
                fail(409, "원본을 저장하고 닫은 뒤 복제하세요.")
        target = profile(sid)
        try:
            if source and profile(source).exists():
                await asyncio.to_thread(shutil.copytree, profile(source), target,
                    ignore=shutil.ignore_patterns("Cache", "Code Cache", "GPUCache", "Crashpad", "ShaderCache"))
            else:
                target.mkdir(parents=True)
            settings = session(source) if source else {"cpus": 4, "memoryMiB": 2048}
            db.execute("INSERT INTO sessions(id,name,cpus,memory_mib) VALUES (?,?,?,?)",
                       (sid, name, settings["cpus"], settings["memoryMiB"]))
        except BaseException:
            if target.exists():
                await asyncio.to_thread(shutil.rmtree, target)
            raise
    return web.json_response(session(sid), status=201)


async def rename(req):
    sid = req.match_info["sid"]
    name = valid_name((await body(req)).get("name"))
    async with guard:
        session(sid)
        try:
            db.execute("UPDATE sessions SET name=? WHERE id=?", (name, sid))
        except sqlite3.IntegrityError:
            fail(409, "이미 사용 중인 이름입니다.")
        return web.json_response(session(sid))


async def purge_deleted(sid):
    if not re.fullmatch("[0-9a-f]{32}", sid):
        raise ValueError("Invalid session ID")
    for parent in ("profiles", "uploads"):
        root = (STORE / parent).resolve()
        target = (root / sid).resolve()
        if target.parent != root or target.name != sid:
            raise ValueError("Invalid session path")
        if target.exists():
            await asyncio.to_thread(shutil.rmtree, target)
    db.execute("DELETE FROM pending_deletions WHERE id=?", (sid,))


async def delete_session(req):
    sid = req.match_info["sid"]
    expected = (await body(req)).get("name")
    async with guard:
        pending = db.execute("SELECT 1 FROM pending_deletions WHERE id=?", (sid,)).fetchone()
        if not pending:
            if session(sid)["name"] != expected:
                fail(409, "세션 이름이 바뀌었습니다. 다시 선택하세요.")
            if sid in live:
                await stop(sid)
            db.execute("DELETE FROM sessions WHERE id=?", (sid,))
        await purge_deleted(sid)
    return web.Response(status=204)


async def opened(req):
    sid = req.match_info["sid"]
    options = await body(req) if req.can_read_body else {}
    async with guard:
        saved = session(sid)
        cpus = options.get("cpus", saved["cpus"])
        memory = options.get("memoryMiB", saved["memoryMiB"])
        if type(cpus) is not int or cpus not in (2, 4):
            fail(400, "CPU는 2 또는 4 vCPU를 선택하세요.")
        if type(memory) is not int or memory not in (1024, 2048, 4096):
            fail(400, "RAM은 1, 2, 4 GiB 중에서 선택하세요.")
        if sid in live and (cpus != saved["cpus"] or memory != saved["memoryMiB"]):
            fail(409, "실행 중인 세션은 저장하고 닫은 뒤 설정을 바꿀 수 있습니다.")
        if sid not in live:
            if len(live) >= 2:
                fail(409, "동시에 두 세션까지 실행할 수 있습니다. 다른 세션을 먼저 닫으세요.")
            ctx = await pw.chromium.launch_persistent_context(str(profile(sid)), channel="chrome",
                headless=True, chromium_sandbox=True, viewport={"width": WIDTH, "height": HEIGHT},
                args=["--enable-unsafe-swiftshader", "--disable-background-timer-throttling",
                      "--auto-accept-this-tab-capture"])
            try:
                await ctx.add_cookies([{"name":"renderer", "value":runtime_token, "url":ORIGIN,
                                        "httpOnly":True, "sameSite":"Strict"}])
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                variant = "&googlePlay=1" if (profile(sid) / "google-play.enabled").is_file() else ""
                await page.goto(f"{ORIGIN}/?view=control&phone=1&cpus={cpus}&mem={memory}{variant}", wait_until="domcontentloaded")
                db.execute("UPDATE sessions SET cpus=?, memory_mib=? WHERE id=?", (cpus, memory, sid))
                live[sid] = (ctx, page, asyncio.Lock())
                ctx.on("close", lambda _: live.pop(sid, None) if sid in live and live[sid][0] is ctx else None)
            except BaseException:
                await ctx.close()
                raise
    return web.json_response(session(sid))


def active(sid):
    session(sid)
    if sid not in live:
        fail(409, "세션을 먼저 여세요.")
    return live[sid]


async def stop(sid):
    ctx, page, lock = active(sid)
    async with lock:
        saved = await page.evaluate("async () => window.KW ? await window.KW.sync({timeout:60000}) : true")
        if saved is False:
            fail(409, "디스크 동기화가 완료되지 않았습니다. 잠시 후 다시 닫으세요.")
        await ctx.close()
        live.pop(sid, None)
        await asyncio.to_thread(clear_uploads, sid)


async def closed(req):
    sid = req.match_info["sid"]
    async with guard:
        session(sid)
        if sid in live:
            await stop(sid)
    return web.json_response(session(sid))


async def status(req):
    sid = req.match_info["sid"]
    result = session(sid)
    if sid in live:
        result.update(await live[sid][1].evaluate("""() => ({
            ready: boot.hidden && document.getElementById('error').hidden,
            stage: !document.getElementById('error').hidden ? document.getElementById('error-text').textContent
                : boot.hidden ? 'Android' : document.getElementById('boot-stage').textContent,
            cpus: Number(new URLSearchParams(location.search).get('cpus')),
            memoryMiB: Number(new URLSearchParams(location.search).get('mem')),
            apk: document.getElementById('apk-status').textContent,
            internet: window.undroidInternet ?? null
        })"""))
    return web.json_response(result)


async def frame(req):
    _, page, lock = active(req.match_info["sid"])
    async with lock:
        image = await page.screenshot(type="jpeg", quality=72, timeout=15000)
    return web.Response(body=image, content_type="image/jpeg")


async def video(req):
    _, page, _ = active(req.match_info["sid"])
    digest = hashlib.sha256(req.cookies[COOKIE].encode()).digest()
    def authorized():
        return db.execute("SELECT 1 FROM logins WHERE hash=? AND expires>?", (digest, time.time())).fetchone()
    if req.method == "POST":
        return await direct_video(req, page, (await body(req)).get("sdp"), authorized)
    return await stream(req, page, authorized)


def coord(data, key, limit):
    value = data.get(key)
    if type(value) is not int or not 0 <= value < limit:
        fail(400, f"{key} 좌표 범위는 0~{limit-1}입니다.")
    return value


async def action(req):
    data = await body(req)
    _, page, lock = active(req.match_info["sid"])
    kind = req.match_info["kind"]
    if kind == "pointer":
        token = data.get("gesture")
        phase = data.get("phase")
        if not isinstance(token, str) or not re.fullmatch(r"[a-f0-9]{32}", token) or phase not in ("down", "move", "up", "cancel", "hold"):
            fail(400, "Invalid pointer event")
        owner = hashlib.sha256((req.cookies[COOKIE] + token).encode()).hexdigest()
        point = [owner, phase, coord(data, "x", WIDTH), coord(data, "y", HEIGHT)]
        if not await page.evaluate("point => window.undroidTouch?.(...point) === true", point):
            fail(409, "Android touch unavailable")
        return web.Response(status=204)
    async with lock:
        if kind == "key":
            key = data.get("key")
            if not isinstance(key, str) or key not in KEYS:
                fail(400, "지원하지 않는 키입니다.")
            await page.keyboard.press(KEYS[key])
        elif kind == "text":
            value = data.get("text")
            if not isinstance(value, str) or not value.isascii() or not value.isprintable() or len(value)>1024:
                fail(400, "키보드 입력은 표시 가능한 영문·숫자·기호 1~1024자입니다.")
            plain = "1234567890-`=[]\\;',./"
            shifted = "!@#$%^&*()_~+{}|:\"<>?"
            for char in value:
                if char.isupper():
                    await page.keyboard.press("Shift+Key" + char)
                elif char in shifted:
                    await page.keyboard.press("Shift+" + plain[shifted.index(char)])
                else:
                    await page.keyboard.press("Space" if char == " " else char)
        else:
            x, y = coord(data, "x", WIDTH), coord(data, "y", HEIGHT)
            if kind == "tap":
                await page.mouse.click(x,y)
            else:
                ex, ey = coord(data, "toX", WIDTH), coord(data, "toY", HEIGHT)
                await page.mouse.move(x,y)
                await page.mouse.down()
                try:
                    for i in range(1,13):
                        await page.mouse.move(x+(ex-x)*i/12, y+(ey-y)*i/12)
                        await asyncio.sleep(.022)
                finally:
                    await page.mouse.up()
    return web.Response(status=204)


def clear_uploads(sid):
    folder = STORE / "uploads" / sid
    if folder.exists():
        shutil.rmtree(folder)


PACKAGE_TYPES = ("apk", "xapk", "apks", "apkm")


def package_type(path, hint):
    if hint in PACKAGE_TYPES:
        return hint
    try:
        with zipfile.ZipFile(path) as package:
            names = package.namelist()
            if "AndroidManifest.xml" not in names and any(name.lower().endswith(".apk") for name in names):
                return "xapk"
    except zipfile.BadZipFile:
        pass
    return "apk"


async def apk(req):
    sid = req.match_info["sid"]
    _, page, lock = active(sid)
    if req.content_type != "application/vnd.android.package-archive":
        fail(400, "APK 파일을 보내세요.")
    upload_id = req.match_info.get("upload")
    offset = 0
    total = req.content_length
    length = req.content_length
    if upload_id:
        match = re.fullmatch(r"bytes (\d{1,12})-(\d{1,12})/(\d{1,12})", req.headers.get("Content-Range", ""))
        if not match:
            fail(400, "Content-Range 헤더가 필요합니다.")
        offset, end, total = map(int, match.groups())
        if not 0 <= offset <= end < total or length != end-offset+1 or length > PART_SIZE:
            fail(400, "조각의 크기 또는 전송 위치를 확인하세요.")
    if total is not None and total > MAX_APK:
        raise web.HTTPRequestEntityTooLarge(max_size=MAX_APK, actual_size=total)
    folder = STORE / "uploads" / sid
    async with lock:
        if sid not in live or live[sid][1] is not page:
            fail(409, "세션을 다시 여세요.")
        folder.mkdir(parents=True, exist_ok=True)
        ident = upload_id or uuid.uuid4().hex
        stem = folder / f"{ident}-{total}"
        partial = stem.with_suffix(".part")
        completed = stem.with_suffix(".complete")
        if completed.is_dir() or any(stem.with_suffix("."+ext).exists() for ext in PACKAGE_TYPES):
            return web.Response(status=202)
        written = partial.stat().st_size if partial.exists() else 0
        if written != offset:
            if upload_id and length and written >= offset+length:
                return web.Response(status=204)
            fail(409, "조각 전송 순서를 확인하세요.")
        try:
            with partial.open("ab") as dest:
                async for block in req.content.iter_chunked(256*1024):
                    written += len(block)
                    if written > MAX_APK:
                        raise web.HTTPRequestEntityTooLarge(max_size=MAX_APK, actual_size=written)
                    dest.write(block)
            if length is not None and written != offset + length:
                fail(400, "전송이 중단되었습니다.")
            if offset == 0:
                with partial.open("rb") as f:
                    if f.read(2) != b"PK":
                        fail(400, "APK 형식을 확인하세요.")
            if total is not None and written < total:
                return web.Response(status=204)
            header = req.headers.get("X-Undroid-Extension")
            suffix = unquote(header) if header is not None else None
            if suffix and (not suffix.startswith(".") or len(suffix) > 200 or
                           not suffix[1:] or not suffix.isprintable() or suffix.endswith((" ", ".")) or
                           any(char in suffix[1:] for char in '.<>:"/\\|?*')):
                fail(400, "저장할 수 없는 파일 확장자입니다.")
            hint = suffix[1:] if suffix is not None else req.headers.get("X-Undroid-Package-Type", "")
            ext = await asyncio.to_thread(package_type, partial, hint.lower())
            completed.mkdir()
            final = completed / (ident + (suffix if suffix is not None else "." + ext))
            try:
                partial.rename(final)
                if final.suffix.lower() != "." + ext:
                    await page.evaluate("""([name, type]) => {
                        (window.undroidUploadTypes ??= new Map()).set(name, type);
                    }""", [final.name, ext])
                await page.wait_for_selector("#apk-pick:enabled", state="attached", timeout=90000)
                await page.locator("#apk-file").set_input_files(str(final))
            except BaseException:
                if final.exists():
                    final.rename(partial)
                completed.rmdir()
                raise
        except BaseException:
            if partial.exists():
                if offset:
                    with partial.open("rb+") as dest:
                        dest.truncate(offset)
                else:
                    partial.unlink()
            raise
    return web.Response(status=202)


@web.middleware
async def private(req, handler):
    if req.host != "127.0.0.1:8793" or not hmac.compare_digest(req.cookies.get("renderer",""),runtime_token):
        raise web.HTTPForbidden()
    res = await handler(req)
    res.headers["Cross-Origin-Opener-Policy"] = "same-origin"
    res.headers["Cross-Origin-Embedder-Policy"] = "require-corp"
    return res


async def runtime_script(req):
    source = (SITE / "android.js").read_text("utf-8")
    # The private origin supplies the relay that the static preview lacks.
    anchor = "img.hosted && !local ? hostedWisp"
    if anchor not in source:
        raise RuntimeError("Unsupported runtime revision")
    source = source.replace(anchor, "img.hosted ? hostedWisp")
    anchor = "url: abs(img.system)"
    if source.count(anchor) != 1:
        raise RuntimeError("Unsupported system disk configuration")
    source = source.replace(anchor, 'url: abs(q.get("googlePlay") === "1" ? "./google-play/system.raw" : img.system)')
    anchor = r"const ext = /\.(apk|apkm|xapk|apks)$/i.exec(file.name)?.[1].toLowerCase();"
    if source.count(anchor) != 1:
        raise RuntimeError("Unsupported package installer")
    source = source.replace(anchor, anchor.replace("const ext = ", "const ext = window.undroidUploadTypes?.get(file.name) ?? ")
                            + "\nwindow.undroidUploadTypes?.delete(file.name);")
    anchor = "wireInput(vm, box);"
    if source.count(anchor) != 1:
        raise RuntimeError("Unsupported guest input configuration")
    source = source.replace(anchor, anchor + "\n" + (HERE / "host_touch.js").read_text("utf-8"))
    # Check the actual guest connection once Android has configured Ethernet.
    anchor = "markReady();"
    if source.count(anchor) != 1:
        raise RuntimeError("Unsupported Android boot monitor")
    source = source.replace(anchor, anchor + """
        setTimeout(async () => {
            try {
                const r = await exec("NET_LOG=1 /mnt/host/android-net.sh");
                window.undroidInternet = /HTTP\\/1\\.[01] 204/.test(r.stdout);
            } catch { window.undroidInternet = false; }
        }, 15000);
    """)
    return web.Response(text=source, content_type="text/javascript")


async def runtime_index(req):
    html = (SITE / "index.html").read_text("utf-8")
    # Remote sessions use the upload control in the surrounding panel.
    html = html.replace("</head>", "<style>#apk-fab { display: none; }</style></head>", 1)
    return web.Response(text=html, content_type="text/html", headers={"Cache-Control": "no-store"})


async def play_system(req):
    return web.FileResponse(STORE / "google-play" / "system.raw")


async def main():
    global db, password, pw
    STORE.mkdir(parents=True, exist_ok=True)
    secret = STORE / "control-password.txt"
    if not secret.exists():
        with secret.open("x") as f:
            f.write(secrets.token_urlsafe(24))
    password = secret.read_text().strip()
    db = sqlite3.connect(STORE/"sessions.sqlite", isolation_level=None)
    db.executescript("""PRAGMA journal_mode=WAL;
      CREATE TABLE IF NOT EXISTS sessions(id TEXT PRIMARY KEY,name TEXT UNIQUE COLLATE NOCASE);
      CREATE TABLE IF NOT EXISTS logins(hash BLOB PRIMARY KEY,expires REAL);
      CREATE TABLE IF NOT EXISTS pending_deletions(id TEXT PRIMARY KEY);
      CREATE TRIGGER IF NOT EXISTS track_deleted_session AFTER DELETE ON sessions
      BEGIN INSERT OR IGNORE INTO pending_deletions VALUES (OLD.id); END;""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(sessions)")}
    if "cpus" not in columns:
        db.execute("ALTER TABLE sessions ADD COLUMN cpus INTEGER NOT NULL DEFAULT 4")
    if "memory_mib" not in columns:
        db.execute("ALTER TABLE sessions ADD COLUMN memory_mib INTEGER NOT NULL DEFAULT 2048")
    for sid, in db.execute("SELECT id FROM pending_deletions").fetchall():
        await purge_deleted(sid)
    async with async_playwright() as pw:
        runtime = web.Application(middlewares=[private])
        runtime.router.add_get("/", runtime_index)
        runtime.router.add_get("/android.js", runtime_script)
        runtime.router.add_get("/google-play/system.raw", play_system)
        runtime.router.add_get("/wisp/", relay)
        runtime.router.add_static("/", SITE)
        app = web.Application(middlewares=[authenticate], client_max_size=MAX_APK + 1)
        app.add_routes([web.get("/control", index), web.get("/control/", index),
            web.post("/control/login", login), web.post("/control/logout", logout),
            web.get("/control/api/sessions", listing), web.post("/control/api/sessions",create)])
        base = "/control/api/sessions/{sid:[0-9a-f]{32}}"
        app.add_routes([web.get(base,status), web.post(base+"/clone",create), web.post(base+"/open",opened),
            web.post(base+"/rename",rename), web.post(base+"/delete",delete_session),
            web.post(base+"/close",closed), web.get(base+"/frame.jpg",frame), web.get(base+"/video.mp4",video),
            web.post(base+"/webrtc",video), web.post(base+"/apk",apk),
            web.post(base+"/apk/{upload:[0-9a-f]{32}}",apk),
            web.post(base+"/{kind:tap|swipe|key|text|pointer}", action)])
        runners = []
        try:
            for service, port in ((runtime,8793),(app,8792)):
                runner = web.AppRunner(service, access_log=None)
                await runner.setup()
                runners.append(runner)
                await web.TCPSite(runner, "127.0.0.1", port).start()
            await asyncio.Event().wait()
        finally:
            for sid in list(live):
                await stop(sid)
            for runner in reversed(runners):
                await runner.cleanup()


if __name__ == "__main__":
    asyncio.run(main())
