/* Runs inside the authenticated host renderer, once per WebRTC viewer. */
async (pc, offer) => {
    let channel, timer, currentCanvas, canvasTrack, switching = false;
    const owner = crypto.randomUUID();
    function reportCapture() {
        if (channel?.readyState === "open") channel.send(canvasTrack ? "canvas" : "tab");
    }
    function release() { window.undroidTouch?.(owner, "cancel", 0, 0); }
    pc.cleanup = () => {
        clearInterval(timer);
        release();
        pc.close();
        canvasTrack?.stop();
        pc.tabTrack?.stop();
    };
    pc.ondatachannel = ({channel: incoming}) => {
        if (channel || incoming.label !== "touch") { incoming.close(); return; }
        channel = incoming;
        channel.onopen = reportCapture;
        reportCapture();
        channel.onclose = release;
        channel.onmessage = ({data}) => {
            if (typeof data !== "string" || data.length > 160) return;
            let point;
            try { point = JSON.parse(data); } catch { return; }
            if (!point) return;
            const ok = window.undroidTouch?.(owner, point.phase, point.x, point.y);
            if (point.phase === "move" && channel.readyState === "open" && /^[0-9a-f]{32}$/.test(point.gesture)) {
                channel.send("move:" + point.gesture);
            }
            if (point.phase === "down" && !ok && channel.readyState === "open") channel.send("busy");
        };
    };
    await pc.setRemoteDescription({type:"offer", sdp:offer});
    const stream = await navigator.mediaDevices.getDisplayMedia({
        preferCurrentTab:true, audio:false, video:{frameRate:{max:30},cursor:"never"}
    });
    const tab = pc.tabTrack = stream.getVideoTracks()[0];
    if (pc.signalingState === "closed" || tab.getSettings().displaySurface !== "browser") {
        tab.stop(); throw Error("Tab capture unavailable");
    }
    const sender = pc.addTrack(tab, stream);
    function visibleCanvas() {
        const box = document.getElementById("screen-box");
        if (!box || box.querySelector(".cover:not([hidden]), #drop.on, #apk-status.on")) return null;
        const bounds = box.getBoundingClientRect();
        const visible = [...box.querySelectorAll("canvas")].filter(c => c.getBoundingClientRect().width > 0);
        if (visible.length !== 1) return null;
        const c = visible[0], rect = c.getBoundingClientRect();
        if (!c.captureStream || !c.width || !c.height ||
            Math.abs(rect.left-bounds.left)>2 || Math.abs(rect.top-bounds.top)>2 ||
            Math.abs(rect.width-bounds.width)>2 || Math.abs(rect.height-bounds.height)>2) return null;
        return c;
    }
    let tabHasFrame = false;
    async function updateCapture() {
        if (switching || pc.signalingState === "closed") return;
        const canvas = visibleCanvas();
        if (!tabHasFrame && canvas) {
            if (pc.connectionState !== "connected") return;
            const stats = await sender.getStats();
            tabHasFrame = [...stats.values()].some(s => s.type === "outbound-rtp" && s.framesEncoded > 0);
            if (!tabHasFrame) return;
        }
        if (canvas === currentCanvas && (!canvas || canvasTrack?.readyState === "live")) return;
        switching = true;
        let next;
        try {
            if (canvas) next = canvas.captureStream(30).getVideoTracks()[0];
            if (!next) tab.enabled = true;
            await sender.replaceTrack(next || tab);
            canvasTrack?.stop();
            canvasTrack = next;
            currentCanvas = next ? canvas : null;
            tab.enabled = !next;
            canvasTrack?.requestFrame?.();
            reportCapture();
        } catch {
            next?.stop();
            tab.enabled = true;
            if (pc.signalingState !== "closed") {
                await sender.replaceTrack(tab);
                canvasTrack?.stop();
                canvasTrack = currentCanvas = null;
                reportCapture();
            }
        } finally { switching = false; }
    }
    await pc.setLocalDescription(await pc.createAnswer());
    if (pc.iceGatheringState !== "complete") await new Promise(resolve => {
        const done = () => { clearTimeout(timeout); pc.removeEventListener("icegatheringstatechange", changed); resolve(); };
        const changed = () => { if (pc.iceGatheringState === "complete") done(); };
        const timeout = setTimeout(done,2500);
        pc.addEventListener("icegatheringstatechange",changed);
    });
    await updateCapture();
    timer = setInterval(() => updateCapture().catch(()=>{}), 250);
    return pc.localDescription.toJSON();
}
