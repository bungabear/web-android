"""Authenticated, same-site Wisp endpoint for the WasmDroid browser guest."""
import asyncio
from aiohttp import ClientSession, ClientTimeout, web
from relay import relay

ORIGIN = "https://wasmdroid.bbear.kr"
COOKIE = "__Secure-undroid_control"


async def network(request):
    if request.headers.get("Origin") != ORIGIN:
        raise web.HTTPForbidden()
    token = request.cookies.get(COOKIE)
    if not token:
        raise web.HTTPUnauthorized()
    async with ClientSession(timeout=ClientTimeout(total=5)) as client:
        async with client.get("http://127.0.0.1:8792/control/api/sessions",
                              cookies={COOKIE: token}, allow_redirects=False) as response:
            if response.status != 200:
                raise web.HTTPUnauthorized()
    async with asyncio.timeout(3600):
        return await relay(request, origin=ORIGIN)


if __name__ == "__main__":
    app = web.Application()
    app.router.add_get("/control/wasmdroid-wisp/", network)
    web.run_app(app, host="127.0.0.1", port=39829, access_log=None)
