"""Send the current renderer tab over a directly negotiated WebRTC video track."""
import asyncio
import contextlib
import json

from aiohttp import web
from playwright.async_api import Error as PlaywrightError


async def direct_video(request, page, offer, authorized):
    if (not isinstance(offer, str) or len(offer) > 16000 or
            [line.split(" ", 1)[0] for line in offer.splitlines() if line.startswith("m=")] != ["m=video"]):
        raise web.HTTPBadRequest(text="영상 연결 요청을 확인하세요.")
    peer = await page.evaluate_handle("""() => new RTCPeerConnection({
        iceServers: [{urls:'stun:stun.l.google.com:19302'}]
    })""")
    response = web.StreamResponse(headers={"Content-Type": "application/x-ndjson",
        "Cache-Control": "private, no-store", "X-Accel-Buffering": "no"})
    try:
        async with asyncio.timeout(12):
            answer = await peer.evaluate("""async (pc, offer) => {
                await pc.setRemoteDescription({type:'offer', sdp:offer});
                const stream = await navigator.mediaDevices.getDisplayMedia({
                    preferCurrentTab:true, audio:false, video:{frameRate:{max:30},cursor:'never'}
                });
                const track = stream.getVideoTracks()[0];
                if (pc.signalingState === 'closed' || track.getSettings().displaySurface !== 'browser') {
                    track.stop(); throw Error('Tab capture unavailable');
                }
                pc.captureTrack = track;
                pc.addTrack(track,stream);
                await pc.setLocalDescription(await pc.createAnswer());
                if(pc.iceGatheringState !== 'complete') await new Promise(resolve=>{
                    const done=()=>{clearTimeout(timer);pc.removeEventListener('icegatheringstatechange',changed);resolve()};
                    const changed=()=>{if(pc.iceGatheringState==='complete')done()};
                    const timer=setTimeout(done,2500);
                    pc.addEventListener('icegatheringstatechange',changed);
                });
                return pc.localDescription.toJSON();
            }""", offer)
        await response.prepare(request)
        await response.write(json.dumps(answer).encode() + b"\n")
        while not page.is_closed() and authorized():
            await asyncio.sleep(3)
            if request.transport is None or request.transport.is_closing():
                break
            await response.write(b"\n")
    except (PlaywrightError, TimeoutError, ConnectionError):
        if not response.prepared:
            raise web.HTTPServiceUnavailable(text="WebRTC 영상을 시작하지 못했습니다.")
    finally:
        with contextlib.suppress(PlaywrightError):
            await peer.evaluate("pc=>{pc.close();pc.captureTrack?.stop()}")
            await peer.dispose()
    return response
