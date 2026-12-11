"""Stream scrcpy H.264 access units as same-origin server-sent events."""

import base64
import hashlib
import secrets
import select
import struct
import time
from contextlib import ExitStack, closing

import adbutils

from panel_power import SHA256, VERSION


PROFILES = {"small": (0.25, 500_000), "medium": (0.5, 1_500_000), "full": (1, 4_000_000)}


def read_exact(sock, count):
    data = bytearray()
    while len(data) < count:
        part = sock.recv(count - len(data))
        if not part:
            raise EOFError("scrcpy disconnected")
        data.extend(part)
    return data


def event(message):
    return b"data: " + message + b"\n\n"


def touch_packet(kind, x, y, geometry):
    (w, h), (vw, vh) = geometry
    return struct.pack(">BBQiiHHHII", 2, kind, 0, int(x * vw / w), int(y * vh / h),
                       vw, vh, 0 if kind in (1, 3) else 65535, 0, 0)


class TouchInput:
    """Video-session geometry and scrcpy input sockets, protected by the device lock."""

    def __init__(self, device, lock):
        self.device = device
        self.lock = lock
        self.screens = {}

    def set_geometry(self, sock, geometry):
        self.screens[sock] = geometry

    def remove(self, sock):
        with self.lock:
            self.screens.pop(sock, None)

    def send(self, action, body, expected=None):
        fields = ("x", "y") if action == "tap" else ("x1", "y1", "x2", "y2")
        if not isinstance(body, dict) or set(body) != set(fields):
            raise ValueError("Invalid coordinates")
        points = [body[k] for k in fields]
        if any(type(v) is not int or v < 0 for v in points):
            raise ValueError("Invalid coordinates")
        with self.lock:
            sock = next(reversed(self.screens), None)
            if sock:
                (w, h), (vw, vh) = self.screens[sock]
            else:
                w, h = self.device.window_size()
            if expected is not None and expected != [w, h]:
                raise ValueError("Screen size changed")
            if any(x >= w or y >= h for x, y in zip(points[::2], points[1::2])):
                raise ValueError("Coordinates outside screen")
            if not sock:
                if action == "tap":
                    self.device.click(*points)
                elif self.device.swipe(*points) is False:
                    raise RuntimeError("Swipe failed")
                return

            def touch(kind, x, y):
                # INJECT_TOUCH_EVENT, finger 0, position in the encoded video.
                return touch_packet(kind, x, y, ((w, h), (vw, vh)))

            x, y = points[:2]
            if action == "tap":
                sock.sendall(touch(0, x, y) + touch(1, x, y))
            else:
                end_x, end_y = points[2:]
                sock.sendall(touch(0, x, y))
                for step in range(1, 13):
                    time.sleep(.012)
                    sock.sendall(touch(2, x + (end_x-x)*step/12, y + (end_y-y)*step/12))
                sock.sendall(touch(1, end_x, end_y))


def video_packets(device, panel, device_lock, profile, is_active, touch):
    if not panel.jar.is_file() or hashlib.sha256(panel.jar.read_bytes()).hexdigest() != SHA256:
        raise ValueError("Missing verified scrcpy server")
    scale, bitrate = PROFILES[profile]
    with device_lock:
        size = device.window_size()
    scid = f"{secrets.randbits(31):08x}"
    remote = f"/data/local/tmp/phone-video-{scid}.jar"
    adb = device.adb_device
    with ExitStack() as stack:
        stack.callback(adb.shell, ["rm", "-f", remote], timeout=3)
        adb.sync.push(str(panel.jar), remote)
        process = adb.shell([
            "CLASSPATH=" + remote, "app_process", "/", "com.genymobile.scrcpy.Server", VERSION,
            "scid=" + scid, "video_codec=h264", "audio=false", "control=true", "power_on=false",
            "clipboard_autosync=false", "video_codec_options=i-frame-interval:int=1,profile:int=1",
            "cleanup=false", "tunnel_forward=true", "send_device_meta=false", "log_level=warn",
            f"max_size={round(max(size) * scale)}", "max_fps=30", f"video_bit_rate={bitrate}",
        ], stream=True)
        stack.callback(process.close)
        deadline = time.monotonic() + 6
        while True:
            try:
                sock = adb.create_connection(adbutils.Network.LOCAL_ABSTRACT, "scrcpy_" + scid)
                break
            except adbutils.AdbError:
                if time.monotonic() >= deadline:
                    raise TimeoutError("scrcpy video startup timed out")
                time.sleep(0.1)
        stack.enter_context(closing(sock))
        control = adb.create_connection(adbutils.Network.LOCAL_ABSTRACT, "scrcpy_" + scid)
        stack.enter_context(closing(control))
        stack.callback(touch.remove, control)
        sock.settimeout(5)
        if read_exact(sock, 5) != b"\0h264":
            raise ValueError("Unexpected scrcpy video codec")
        heartbeat = 0
        while True:
            if time.monotonic() >= heartbeat:
                if not is_active():
                    return
                yield "alive", int(panel.control is not None), b""
                heartbeat = time.monotonic() + 2
            if not select.select([sock], [], [], max(0, heartbeat - time.monotonic()))[0]:
                continue
            header = read_exact(sock, 12)
            flags, length = struct.unpack(">QI", header)
            if flags >> 63:
                # Every capture session (including rotation) has its own geometry and SPS.
                with device_lock:
                    width, height = device.window_size()
                    touch.set_geometry(control, ((width, height), (flags & 0xffffffff, length)))
                yield "size", width, height
                continue
            if not 0 < length <= 8 * 1024 * 1024:
                raise ValueError("Invalid scrcpy packet size")
            payload = bytes(read_exact(sock, length))
            if flags & (1 << 62):
                yield "config", 0, payload
            else:
                kind = "key" if flags & (1 << 61) else "delta"
                timestamp = flags & ((1 << 61) - 1)
                yield kind, timestamp, payload


def video_events(*args):
    for kind, value, payload in video_packets(*args):
        if kind == "alive":
            yield event(f"alive {value}".encode())
        elif kind == "size":
            yield event(f"size {value} {payload}".encode())
        elif kind == "config":
            yield event(b"config " + base64.b64encode(payload))
        else:
            yield event(f"{kind} {value} ".encode() + base64.b64encode(payload))
