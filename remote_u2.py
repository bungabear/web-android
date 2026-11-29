"""Client for proxy_server.py. UI selectors and gestures use uiautomator2 3.7.1."""

import io
from urllib.parse import urlsplit

import requests
import uiautomator2 as u2
from PIL import Image
from uiautomator2 import exceptions as u2_errors
from uiautomator2.abstract import ShellResponse
from uiautomator2.utils import image_convert


class RemoteDevice(u2._Device, u2._PluginMixIn, u2._DeprecatedMixIn):
    def __init__(self, url, password):
        address = urlsplit(url)
        local_http = address.scheme == "http" and address.hostname in {"127.0.0.1", "localhost", "::1"}
        if not address.hostname or (address.scheme != "https" and not local_http):
            raise ValueError("Use HTTPS or a loopback HTTP URL")
        if address.username is not None or address.query or address.fragment:
            raise ValueError("Pass a base URL without credentials, query or fragment")
        self._url = url.rstrip("/")
        self._http = requests.Session()
        try:
            self._request("POST", "/login", json={"password": password})
        except Exception:
            self._http.close()
            raise

    def _request(self, method, path, *, timeout=65, **kwargs):
        response = self._http.request(method, self._url + path, timeout=(10, timeout),
                                      allow_redirects=False, **kwargs)
        if response.is_redirect:
            raise ValueError("Use the final proxy URL directly")
        response.raise_for_status()
        return response

    def jsonrpc_call(self, method, params=None, timeout=10):
        payload = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        data = self._request("POST", "/jsonrpc/0", json=payload, timeout=timeout).json()
        if "error" in data:
            error = data["error"]
            message = error.get("message", "")
            if "UiObjectNotFoundException" in message:
                raise u2_errors.UiObjectNotFoundError(error.get("code"), message, params)
            raise u2_errors.RPCUnknownError(error.get("code"), message, error.get("data"))
        return data["result"]

    def screenshot(self, filename=None, format="pillow", display_id=None):
        response = self._request("GET", "/api/screen.png", params={"display_id": display_id})
        with Image.open(io.BytesIO(response.content)) as image:
            if filename is not None:
                image.save(filename)
                return
            return image_convert(image.copy(), format)

    def window_size(self):
        return tuple(self._request("GET", "/api/window-size").json())

    def shell(self, cmdargs, timeout=60):
        if cmdargs != "dumpsys audio" and cmdargs != ["dumpsys", "audio"]:
            raise NotImplementedError("The HTTP shell adapter supports dumpsys audio only")
        return ShellResponse(**self._request("GET", "/api/audio", timeout=timeout).json())

    def app_current(self):
        return self._request("GET", "/api/current-app").json()

    def app_start(self, package_name, activity=None, wait=False, stop=False, use_monkey=False):
        self._request("POST", "/api/start-app", json={
            "package_name": package_name, "activity": activity, "wait": wait,
            "stop": stop, "use_monkey": use_monkey,
        })

    def send_keys(self, text, clear=False):
        self._request("POST", "/api/input", json={"text": text, "clear": clear})

    def close(self):
        try:
            if self._http.cookies:
                self._request("POST", "/logout", json={})
        except requests.HTTPError as error:
            if error.response.status_code != 401:
                raise
        finally:
            self._http.cookies.clear()
            self._http.close()


def connect(url, password):
    return RemoteDevice(url, password)
