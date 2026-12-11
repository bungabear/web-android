"""Authenticated WebRTC signaling and passthrough of scrcpy's encoded H.264."""

import asyncio
import json
import os
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction

import av
from aiortc import (MediaStreamTrack, RTCConfiguration, RTCIceServer, RTCPeerConnection,
                    RTCRtpSender, RTCSessionDescription)
from aiortc.mediastreams import MediaStreamError
from flask import g, jsonify, request

from video_stream import PROFILES, video_packets


class ScreenTrack(MediaStreamTrack):
    kind = "video"

    def __init__(self, packets, metadata):
        super().__init__()
        self.loop = asyncio.get_running_loop()
        self.pool = ThreadPoolExecutor(1, thread_name_prefix="scrcpy-rtc")
        self.running = threading.Event()
        self.running.set()
        self.packets = packets(self.running.is_set)
        self.metadata = metadata
        self.config = b""

    def read(self):
        for kind, value, data in self.packets:
            if not self.running.is_set():
                break
            if kind in ("alive", "size"):
                self.loop.call_soon_threadsafe(self.metadata, kind, value, data)
            elif kind == "config":
                self.config = data
            else:
                packet = av.Packet(self.config + data if kind == "key" else data)
                packet.pts = packet.dts = value
                packet.time_base = Fraction(1, 1_000_000)
                return packet
        raise MediaStreamError

    async def recv(self):
        return await self.loop.run_in_executor(self.pool, self.read)

    def stop(self):
        if self.running.is_set():
            self.running.clear()
            self.pool.submit(self.packets.close)
            self.pool.shutdown(wait=False)
        super().stop()


def install_rtc(app, device, panel, lock, touch, active):
    ice = json.loads(os.getenv("ANDROID_RTC_ICE_SERVERS", '[{"urls":"stun:stun.l.google.com:19302"}]'))
    configuration = RTCConfiguration(iceServers=[RTCIceServer(**entry) for entry in ice])
    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, daemon=True, name="android-webrtc").start()
    peers = {}

    async def offer(token, ident, size, sdp):
        key = (token, ident)
        if key in peers or len(peers) >= 2:
            raise ValueError("Video sessions busy")
        pc = RTCPeerConnection(configuration)
        peers[key] = pc
        channel = None
        state = {}
        pending = asyncio.Queue(maxsize=8)

        def transmit(message):
            if channel is not None and channel.readyState == "open":
                channel.send(json.dumps(message))

        def metadata(kind, value, data):
            state[kind] = [value, data] if kind == "size" else bool(value)
            transmit(state)

        track = ScreenTrack(lambda running: video_packets(device, panel, lock, size, running, touch), metadata)

        async def inputs():
            while True:
                msg = await pending.get()
                try:
                    if not active(token):
                        await pc.close()
                        return
                    if msg["action"] == "pointer":
                        await asyncio.to_thread(touch.pointer, key, msg.get("point"))
                    else:
                        await asyncio.to_thread(touch.send, msg["action"], msg.get("point"), msg.get("size"))
                    transmit({"ack": msg["id"]})
                except (ValueError, OSError, RuntimeError) as exc:
                    transmit({"ack": msg["id"], "error": str(exc)})

        @pc.on("datachannel")
        def on_channel(dc):
            nonlocal channel
            if channel is not None or dc.label != "control":
                dc.close()
                return
            channel = dc
            transmit(state)

            @dc.on("message")
            def message(raw):
                if not isinstance(raw, str) or len(raw) > 512:
                    return
                try:
                    msg = json.loads(raw)
                    if (isinstance(msg, dict) and type(msg.get("id")) is int
                            and msg.get("action") in ("tap", "swipe", "pointer") and not pending.full()):
                        pending.put_nowait(msg)
                    elif isinstance(msg, dict):
                        transmit({"ack": msg.get("id"), "error": "Input unavailable"})
                except ValueError:
                    return

        input_task = asyncio.create_task(inputs())
        async def watch():
            deadline = time.monotonic() + 25
            try:
                while active(token) and pc.connectionState not in ("closed", "failed"):
                    if pc.connectionState != "connected" and time.monotonic() > deadline:
                        break
                    await asyncio.sleep(1)
            finally:
                track.stop()
                input_task.cancel()
                try:
                    await asyncio.to_thread(touch.cancel_owner, key)
                finally:
                    await pc.close()
                    peers.pop(key, None)

        asyncio.create_task(watch())
        try:
            tx = pc.addTransceiver(track, direction="sendonly")
            tx.setCodecPreferences([c for c in RTCRtpSender.getCapabilities("video").codecs
                                    if c.mimeType.lower() == "video/h264"])
            await pc.setRemoteDescription(RTCSessionDescription(sdp=sdp, type="offer"))
            await pc.setLocalDescription(await pc.createAnswer())
            return {"type": "answer", "sdp": pc.localDescription.sdp}
        except BaseException:
            track.stop()
            await pc.close()
            raise

    @app.get("/api/rtc/config")
    def rtc_config():
        return jsonify(iceServers=ice)

    @app.post("/api/rtc/<ident>")
    def rtc(ident):
        body = request.get_json(silent=True)
        if not re.fullmatch(r"[a-f0-9]{32}", ident) or not isinstance(body, dict):
            return jsonify(error="Invalid session"), 400
        token = g.session_token
        if body == {"close": True}:
            async def close():
                pc = peers.get((token, ident))
                if pc:
                    await pc.close()
            asyncio.run_coroutine_threadsafe(close(), loop)
            return "", 204
        sdp, size = body.get("sdp"), body.get("size")
        if (not isinstance(size, str) or size not in PROFILES or not isinstance(sdp, str) or len(sdp) > 64000
                or sorted(re.findall(r"^m=(\w+)", sdp, re.M)) != ["application", "video"]):
            return jsonify(error="Invalid video offer"), 400
        task = asyncio.run_coroutine_threadsafe(offer(token, ident, size, sdp), loop)
        try:
            return jsonify(task.result(timeout=14))
        except Exception:
            task.cancel()
            app.logger.info("WebRTC negotiation failed", exc_info=True)
            return jsonify(error="WebRTC negotiation failed"), 503
