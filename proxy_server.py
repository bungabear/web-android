"""Authenticated loopback HTTP bridge to one ADB-connected Android device."""

import argparse
import base64
import getpass
import io
import re
import secrets
import threading
import time
from http.client import HTTPException
from pathlib import Path

import adbutils
import uiautomator2 as u2
from PIL import Image
from flask import Flask, Response, abort, g, jsonify, render_template, request
from markdown import markdown
from uiautomator2.core import DEFAULT_SERVER_PORT, AdbHTTPConnection
from uiautomator2 import exceptions as u2_errors
from waitress import serve
from panel_power import PanelPower, set_dimmed
from session_auth import install_auth
from video_stream import PROFILES, TouchInput, event, video_events
from rtc_stream import install_rtc


def create_app(device, password, *, instance_path=None):
    if not password:
        raise ValueError("A non-empty password is required")
    app = Flask(__name__, instance_path=instance_path)
    app.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
    session_active = install_auth(app, password, str(device.serial))
    viewers = {}
    viewers_lock = threading.Lock()
    device_lock = threading.Lock()
    panel = PanelPower(device, app.instance_path)
    touch = TouchInput(device, device_lock)
    install_rtc(app, device, panel, device_lock, touch, session_active)
    frame_geometry = None
    guide_html = markdown(Path(__file__).with_name("README.md").read_text(encoding="utf-8"),
                          extensions=["fenced_code", "tables"])

    @app.get("/")
    def guide():
        return render_template("guide.html", guide_html=guide_html)

    @app.get("/control")
    def control():
        return render_template("control.html")

    @app.after_request
    def private_response(response):
        response.headers["Cache-Control"] = "no-store, no-transform" if request.endpoint == "video" else "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        if request.endpoint == "guide":
            response.headers["Content-Security-Policy"] += "; style-src 'unsafe-inline'"
        elif request.endpoint in {"control", "login"}:
            response.headers["Content-Security-Policy"] += "; script-src 'self'; style-src 'self'; connect-src 'self'; form-action 'none'"
        return response

    @app.errorhandler(adbutils.AdbError)
    @app.errorhandler(u2_errors.DeviceError)
    @app.errorhandler(OSError)
    @app.errorhandler(HTTPException)
    def transport_error(error):
        return jsonify(error="Device connection failed", kind=type(error).__name__), 503

    @app.post("/jsonrpc/0")
    def rpc():
        # Keep native replies (including id and error objects) intact. Recover a
        # stopped service only before sending the command to avoid replaying taps.
        payload = request.get_data()
        with device_lock, AdbHTTPConnection(device.adb_device, DEFAULT_SERVER_PORT) as conn:
            try:
                conn.connect()
            except (u2_errors.HTTPError, OSError):
                device.start_uiautomator()
                conn.connect()
            conn.sock.settimeout(300)
            conn.request("POST", "/jsonrpc/0", payload, {"Content-Type": "application/json"})
            reply = conn.getresponse()
            return Response(reply.read(), status=reply.status, content_type="application/json")

    @app.get("/api/screen.png")
    def screen():
        display_id = request.args.get("display_id")
        if display_id is not None:
            if not display_id.isascii() or not display_id.isdecimal() or len(display_id) > 9:
                abort(400)
            display_id = int(display_id)
        buffer = io.BytesIO()
        with device_lock:
            device.screenshot(display_id=display_id).save(buffer, format="PNG")
        return Response(buffer.getvalue(), mimetype="image/png")

    @app.get("/api/video")
    def video():
        size = request.args.get("size", "medium")
        if size not in PROFILES:
            return jsonify(error="Unknown video quality"), 400
        token = g.session_token
        viewer = request.args.get("viewer")
        if viewer is not None and not re.fullmatch(r"[0-9a-f]{32}", viewer):
            return jsonify(error="Invalid viewer"), 400
        key = (token, viewer or secrets.token_hex(16))
        disconnected = request.environ.get("waitress.client_disconnected", lambda: False)

        def packets():
            stop = threading.Event()
            finished = threading.Event()
            with viewers_lock:
                previous = viewers.get(key)
                admitted = previous is not None or len(viewers) < 2
                if admitted:
                    viewers[key] = (stop, finished)
                if previous:
                    previous[0].set()
            if not admitted:
                yield event(b"unavailable")
                return
            try:
                yield b": connected\n\n"
                # A reverse proxy can keep the old upstream socket open after the
                # browser switches quality. Release its encoder before starting another.
                if previous and not previous[1].wait(6):
                    yield event(b"unavailable")
                    return
                if stop.is_set() or disconnected():
                    return
                yield from video_events(device, panel, device_lock, size,
                                        lambda: not stop.is_set() and not disconnected() and session_active(token), touch)
            except (adbutils.AdbError, u2_errors.DeviceError, EOFError, OSError, ValueError):
                app.logger.warning("Device video stream ended", exc_info=True)
                yield event(b"unavailable")
            finally:
                with viewers_lock:
                    if viewers.get(key) == (stop, finished):
                        del viewers[key]
                    finished.set()

        return Response(packets(), mimetype="text/event-stream", headers={"X-Accel-Buffering": "no"})

    @app.get("/api/frame.jpg")
    def frame():
        nonlocal frame_geometry
        profiles = {"full": (1, 65), "medium": (0.5, 47), "small": (0.25, 40)}
        profile = request.args.get("size", "full")
        if profile not in profiles:
            return jsonify(error="size must be full, medium or small"), 400
        scale, quality = profiles[profile]
        requested = time.perf_counter()
        with device_lock:
            acquired = time.perf_counter()
            jpeg = device.jsonrpc.takeScreenshot(scale, quality)
            if jpeg:
                data = base64.b64decode(jpeg)
            else:
                image = device.screenshot(display_id=0).convert("RGB")
                if scale != 1:
                    image.thumbnail((max(1, round(image.width * scale)), max(1, round(image.height * scale))))
                buffer = io.BytesIO()
                image.save(buffer, format="JPEG", quality=quality)
                data = buffer.getvalue()
            # Reading JPEG dimensions only parses the header. Refresh the ADB
            # coordinate system on rotation/resizing or a quality change.
            with Image.open(io.BytesIO(data)) as header:
                geometry_key = (scale, header.size)
            if frame_geometry is None or frame_geometry[0] != geometry_key:
                frame_geometry = (geometry_key, device.window_size())
            width, height = frame_geometry[1]
            panel_off = panel.control is not None
        finished = time.perf_counter()
        return Response(data, mimetype="image/jpeg", headers={
            "X-Screen-Width": str(width), "X-Screen-Height": str(height),
            "X-Panel-Off": "1" if panel_off else "0",
            "Server-Timing": f"lock;dur={(acquired-requested)*1000:.1f}, capture;dur={(finished-acquired)*1000:.1f}",
        })

    @app.get("/api/hierarchy.xml")
    def hierarchy():
        with device_lock:
            return Response(device.dump_hierarchy(), content_type="application/xml; charset=utf-8")

    @app.get("/api/audio")
    def audio():
        with device_lock:
            return jsonify(device.shell(["dumpsys", "audio"])._asdict())

    @app.get("/api/window-size")
    def window_size():
        with device_lock:
            return jsonify(device.window_size())

    @app.post("/api/display")
    def display():
        body = request.get_json()
        if not isinstance(body, dict) or body.keys() != {"action"} or body["action"] not in ("off", "on", "dim", "restore"):
            return jsonify(error="Use off, on, dim or restore"), 400
        action = body["action"]
        with device_lock:
            try:
                if action in ("dim", "restore"):
                    set_dimmed(device, app.instance_path, action == "dim")
                elif action == "on":
                    panel.turn_on()
                else:
                    panel.turn_off()
            except (RuntimeError, ValueError, TimeoutError) as error:
                return jsonify(error=str(error)), 409
        return "", 204

    @app.get("/api/current-app")
    def current_app():
        with device_lock:
            return jsonify(device.app_current())

    @app.post("/api/tap", defaults={"action": "tap"})
    @app.post("/api/swipe", defaults={"action": "swipe"})
    @app.post("/api/pointer", defaults={"action": "pointer"})
    def gesture(action):
        try:
            if action == "pointer":
                touch.pointer(g.session_token, request.get_json())
            else:
                touch.send(action, request.get_json())
        except ValueError as exc:
            return jsonify(error=str(exc)), 400
        except RuntimeError as exc:
            return jsonify(error=str(exc)), 409
        return "", 204

    @app.post("/api/click")
    def click_element():
        selector = request.get_json()
        if (not isinstance(selector, dict) or not selector
                or selector.keys() - {"text", "resourceId", "description"}
                or any(not isinstance(value, str) or not value for value in selector.values())):
            return jsonify(error="Supply text, resourceId or description as non-empty strings"), 400
        with device_lock:
            try:
                device(**selector).click(timeout=2)
            except u2_errors.UiObjectNotFoundError:
                return jsonify(error="No matching element on the current screen"), 404
        return "", 204

    @app.post("/api/press")
    def press_key():
        body = request.get_json()
        keys = ("home", "back", "recent", "enter", "delete", "left", "right", "up", "down",
                "volume_up", "volume_down", "power")
        if not isinstance(body, dict) or body.keys() != {"key"} or body["key"] not in keys:
            return jsonify(error="Unknown key", supported=keys), 400
        with device_lock:
            if device.press(body["key"]) is False:
                return jsonify(error="Device did not perform the key press"), 409
        return "", 204

    @app.post("/api/open-settings")
    def open_settings():
        body = request.get_json()
        if body not in ({}, {"page": "main"}, {"page": "quick"}):
            return jsonify(error="Use an empty object or set page to main or quick"), 400
        with device_lock:
            if body.get("page") == "quick":
                device.open_quick_settings()
            else:
                result = device.shell(["am", "start", "-W", "-a", "android.settings.SETTINGS"])
                if result.exit_code or "Error:" in result.output:
                    return jsonify(error="Android could not open Settings"), 409
        return "", 204

    @app.post("/api/start-app")
    def start_app():
        body = request.get_json()
        if not isinstance(body, dict) or set(body) - {"package_name", "activity", "wait", "stop", "use_monkey"}:
            abort(400)
        package = body.get("package_name")
        activity = body.get("activity")
        if not isinstance(package, str) or not re.fullmatch(r"[A-Za-z][\w.]*", package):
            abort(400)
        if activity is not None and (not isinstance(activity, str) or not re.fullmatch(r"[\w.$]+", activity)):
            abort(400)
        if any(not isinstance(body.get(key, False), bool) for key in ("wait", "stop", "use_monkey")):
            abort(400)
        with device_lock:
            device.app_start(**body)
        return "", 204

    @app.post("/api/input")
    def input_text():
        body = request.get_json()
        if (not isinstance(body, dict) or not isinstance(body.get("text"), str)
                or not isinstance(body.get("clear", False), bool)):
            abort(400)
        with device_lock:
            device.send_keys(body["text"], clear=body.get("clear", False))
        return "", 204

    return app


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--password", required=True, nargs="?", const=None,
                        help="Web login password (omit value to prompt)")
    parser.add_argument("--serial", help="ADB serial (default: the single connected device)")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    password = getpass.getpass("Proxy password: ") if args.password is None else args.password
    if not password:
        parser.error("password cannot be empty")
    if not 1 <= args.port <= 65535:
        parser.error("port must be between 1 and 65535")
    device = u2.connect(args.serial)
    app = create_app(device, password)
    print(f"Android proxy listening at http://127.0.0.1:{args.port}", flush=True)
    serve(app, host="127.0.0.1", port=args.port, trusted_proxy="127.0.0.1",
          threads=6, channel_request_lookahead=1, outbuf_high_watermark=256 * 1024,
          trusted_proxy_headers={"x-forwarded-proto"}, max_request_body_size=app.config["MAX_CONTENT_LENGTH"])


if __name__ == "__main__":
    main()
