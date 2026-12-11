"""Share a low-latency fragmented H.264 stream of one Chrome viewport."""
import asyncio
import base64
import contextlib
import logging
import subprocess

from aiohttp import web
from imageio_ffmpeg import get_ffmpeg_exe

FPS = 20
streams = {}


class ScreenVideo:
    def __init__(self, page):
        self.page = page
        self.viewers = set()
        self.init = self.fragment = self.image = None
        self.changed = asyncio.Event()
        self.worker = asyncio.create_task(self.run())

    def broadcast(self, item):
        for q in tuple(self.viewers):
            if q.full():
                self.viewers.discard(q)
                while not q.empty():
                    q.get_nowait()
                q.put_nowait(None)
            else:
                q.put_nowait(item)

    async def encode(self, proc):
        await self.changed.wait()
        loop = asyncio.get_running_loop()
        deadline = loop.time()
        while True:
            proc.stdin.write(self.image)
            await proc.stdin.drain()
            deadline = max(deadline + 1/FPS, loop.time())
            await asyncio.sleep(deadline - loop.time())

    async def fragments(self, output):
        header = bytearray()
        fragment = bytearray()
        while True:
            box = await output.readexactly(8)
            size = int.from_bytes(box[:4], "big")
            if not 8 <= size <= 8*1024**2:
                raise ValueError("Invalid fragmented MP4 box size")
            payload = box + await output.readexactly(size-8)
            if self.init is None:
                header.extend(payload)
                if box[4:] == b"moov":
                    self.init = bytes(header)
                    self.broadcast(self.init)
            else:
                fragment.extend(payload)
                if box[4:] == b"mdat":
                    self.fragment = bytes(fragment)
                    self.broadcast(self.fragment)
                    fragment.clear()

    async def run(self):
        cdp = proc = None
        tasks = []
        try:
            cdp = await self.page.context.new_cdp_session(self.page)
            async def on_frame(event):
                self.image = base64.b64decode(event["data"])
                self.changed.set()
                with contextlib.suppress(Exception):
                    await cdp.send("Page.screencastFrameAck", {"sessionId":event["sessionId"]})
            cdp.on("Page.screencastFrame", on_frame)
            await cdp.send("Page.startScreencast", {"format":"jpeg","quality":84,
                "maxWidth":540,"maxHeight":960,"everyNthFrame":1})
            if self.image is None:
                initial = await self.page.screenshot(type="jpeg", quality=84)
                if self.image is None:
                    self.image = initial
                self.changed.set()
            proc = await asyncio.create_subprocess_exec(get_ffmpeg_exe(),
                "-hide_banner","-loglevel","error","-probesize","32","-analyzeduration","0",
                "-f","image2pipe","-framerate",str(FPS),"-c:v","mjpeg","-i","pipe:0",
                "-an","-vf","scale=540:960","-pix_fmt","yuv420p","-c:v","libx264",
                "-threads","2","-profile:v","baseline","-level:v","3.1","-preset","ultrafast",
                "-tune","zerolatency","-crf","23","-maxrate","2200k","-bufsize","1100k",
                "-g","8","-keyint_min","8","-sc_threshold","0","-f","mp4",
                "-movflags","+empty_moov+default_base_moof+frag_keyframe","-flush_packets","1","pipe:1",
                stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,
                stderr=subprocess.DEVNULL,creationflags=subprocess.CREATE_NO_WINDOW)
            tasks = [asyncio.create_task(self.encode(proc)), asyncio.create_task(self.fragments(proc.stdout))]
            await asyncio.gather(*tasks)
        except Exception:
            logging.exception("Undroid video stopped")
        finally:
            for task in tasks:
                task.cancel()
            if proc and proc.returncode is None:
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
            await asyncio.gather(*tasks, return_exceptions=True)
            if proc:
                await asyncio.gather(proc.stdout.read(), proc.wait(), return_exceptions=True)
            if cdp:
                with contextlib.suppress(Exception):
                    await cdp.detach()
            self.broadcast(None)


async def stream(request, page, authorized):
    video = streams.get(page)
    if not video or video.worker.done():
        video = streams[page] = ScreenVideo(page)
    q = asyncio.Queue(10)
    video.viewers.add(q)
    if video.init:
        q.put_nowait(video.init)
        if video.fragment:
            q.put_nowait(video.fragment)
    response = web.StreamResponse(headers={"Content-Type":"video/mp4","Cache-Control":"private, no-store, no-transform",
                                          "X-Accel-Buffering":"no","X-Content-Type-Options":"nosniff"})
    try:
        while not page.is_closed() and authorized():
            chunk = await asyncio.wait_for(q.get(), 20)
            if chunk is None:
                break
            if not response.prepared:
                await response.prepare(request)
            await asyncio.wait_for(response.write(chunk), 8)
    except (ConnectionError, TimeoutError):
        pass
    finally:
        video.viewers.discard(q)
        if not video.viewers:
            if streams.get(page) is video:
                streams.pop(page)
            video.worker.cancel()
            await asyncio.gather(video.worker, return_exceptions=True)
    if not response.prepared:
        raise web.HTTPServiceUnavailable(text="영상 연결을 다시 시도하세요.")
    return response
