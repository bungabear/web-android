"""Physical display power via scrcpy's control-only USB connection."""

import hashlib
import json
import re
import secrets
import time
from pathlib import Path

import adbutils


VERSION = "5.0.1"
SHA256 = "764eb6f79811d5211fe9df341120882ba9994c7a61b897d7bf3fb662e53bc536"


class PanelPower:
    def __init__(self, device, instance_path):
        self.device = device
        self.jar = Path(instance_path) / f"scrcpy-server-v{VERSION}"
        self.control = None
        self.process = None
        self.brightness_before_off = None

    def _brightness_setting(self):
        value = self.device.shell(["settings", "--user", "current", "get", "system", "screen_brightness"]).output.strip()
        return int(value) if value.isdecimal() else None

    def turn_off(self):
        if self.control is None:
            self.brightness_before_off = self._brightness_setting()
        self.set_power(False)

    def turn_on(self):
        # wakeUp() alone is a no-op when Android is awake behind a dark panel.
        self.device.shell(["input", "keyevent", "KEYCODE_WAKEUP"])
        if self.control is not None or self.jar.is_file():
            self.set_power(True)

        restored = False
        deadline = time.monotonic() + 4
        while True:
            brightness = self._brightness_setting()
            if brightness == 0 and not restored:
                level = min(self.brightness_before_off or 64, 255) / 255
                result = self.device.shell(["cmd", "display", "set-brightness", str(level)])
                if result.exit_code:
                    raise RuntimeError("패널은 켜졌지만 화면 밝기를 복구하지 못했습니다.")
                restored = True
            else:
                state = self.device.shell("dumpsys SurfaceFlinger | grep 'powerMode='").output
                light = self.device.shell("dumpsys display | grep 'mActualBacklight='").output
                mode = re.search(r"powerMode=(\w+)", state)
                backlight = re.search(r"mActualBacklight=([0-9.]+)", light)
                if (brightness != 0 and (not mode or mode[1] == "ON")
                        and (not backlight or float(backlight[1]) > 0) and self.device.info["screenOn"]):
                    self.brightness_before_off = None
                    return
            if time.monotonic() >= deadline:
                raise RuntimeError("휴대폰에서 패널 점등을 확인하지 못했습니다. 패널 전원과 밝기를 확인하세요.")
            time.sleep(.15)

    def close(self):
        # On disconnect scrcpy's device-side cleanup restores power and stay-awake.
        if self.control is not None:
            self.control.close()
            self.control = None
        if self.process is not None:
            self.process.close()
            self.process = None

    def _start(self):
        if not self.jar.is_file() or hashlib.sha256(self.jar.read_bytes()).hexdigest() != SHA256:
            raise RuntimeError("검증된 scrcpy 서버 파일이 필요합니다. 사용 안내의 설치 명령을 확인하세요.")
        # scrcpy accepts a signed 31-bit session identifier.
        scid = f"{secrets.randbits(31):08x}"
        remote = f"/data/local/tmp/phone-panel-{scid}.jar"
        adb = self.device.adb_device
        adb.sync.push(str(self.jar), remote)
        self.process = adb.shell([
            "CLASSPATH=" + remote, "app_process", "/", "com.genymobile.scrcpy.Server", VERSION,
            "scid=" + scid, "video=false", "audio=false", "control=true", "stay_awake=true",
            "tunnel_forward=true", "send_device_meta=false", "clipboard_autosync=false",
            "cleanup=true", "power_on=false",
        ], stream=True)
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            try:
                self.control = adb.create_connection(adbutils.Network.LOCAL_ABSTRACT, "scrcpy_" + scid)
                break
            except adbutils.AdbError:
                time.sleep(.1)
        if self.control is None:
            raise RuntimeError("scrcpy 패널 제어 서비스에 연결할 수 없습니다.")
        self.control.settimeout(4)
        if self.control.recv(1) != b"\0":
            raise RuntimeError("scrcpy 패널 제어 서비스가 응답하지 않습니다.")

    def set_power(self, on):
        try:
            if self.control is None:
                self._start()
            if not self.device.info["screenOn"]:
                self.device.screen_on()
            # SET_DISPLAY_POWER is message 10 in the pinned scrcpy protocol.
            self.control.sendall(bytes((10, int(on))))
            expected = b"Device display turned " + (b"on" if on else b"off")
            output = b""
            deadline = time.monotonic() + 5
            while expected not in output:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("패널 전원 변경을 확인할 수 없습니다.")
                self.process.conn.settimeout(remaining)
                chunk = self.process.conn.recv(4096)
                if not chunk:
                    raise RuntimeError("scrcpy 패널 제어 연결이 종료되었습니다.")
                output = output[-128:] + chunk
        except Exception:
            self.close()
            raise
        if on:
            self.close()


def set_dimmed(device, instance_path, dim):
    def shell(args):
        result = device.shell(args)
        if result.exit_code or "Exception" in result.output:
            raise RuntimeError("휴대폰 밝기 설정을 변경할 수 없습니다.")
        return result.output.strip()

    user = shell(["am", "get-current-user"])
    if not user.isdecimal():
        raise RuntimeError("현재 Android 사용자를 확인할 수 없습니다.")
    settings = ["settings", "--user", user]
    identity = hashlib.sha256(f"{device.serial}/{user}".encode()).hexdigest()[:24]
    backup = Path(instance_path) / f"brightness-{identity}.json"
    if backup.exists():
        original = json.loads(backup.read_text(encoding="ascii"))
    elif dim:
        original = {key: int(shell(settings + ["get", "system", key]))
                    for key in ("screen_brightness", "screen_brightness_mode")}
        tmp = backup.with_suffix(".tmp")
        tmp.write_text(json.dumps(original), encoding="ascii")
        tmp.replace(backup)
    else:
        return

    def restore():
        for key in ("screen_brightness", "screen_brightness_mode"):
            shell(settings + ["put", "system", key, str(original[key])])
        backup.unlink()

    if dim:
        try:
            shell(settings + ["put", "system", "screen_brightness_mode", "0"])
            shell(settings + ["put", "system", "screen_brightness", str(min(original["screen_brightness"], 12))])
        except Exception:
            restore()
            raise
    else:
        restore()
