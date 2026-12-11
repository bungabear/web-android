"use strict";

async function playRTC(size, signal, view) {
  if (!window.RTCPeerConnection || !HTMLVideoElement.prototype.requestVideoFrameCallback) {
    throw new Error("WebRTC 재생 미지원");
  }
  const id = crypto.randomUUID().replaceAll("-", "");
  const endpoint = "api/rtc/" + id;
  const life = new AbortController();
  const video = document.createElement("video");
  video.muted = true;
  video.playsInline = true;
  let pc, dc, frameCallback, width, height, offered = false;
  let drawn = 0, started = false, since = performance.now(), lastMessage = since, renew = since;
  let sequence = 0, lag = 0, initialLatency, fail;
  const pending = new Map();
  const stopped = new Promise((_, reject) => { fail = reject; });
  const abort = () => fail(new Error("WebRTC 종료"));
  signal.addEventListener("abort", abort, {once: true});

  function draw(now, metadata) {
    if (width && height && video.videoWidth &&
        (width > height) === (video.videoWidth > video.videoHeight)) {
      view.draw(video, width, height);
      if (!started) since = now;
      started = true;
      drawn++;
      if (Number.isFinite(metadata.captureTime)) {
        const latency = now - metadata.captureTime;
        initialLatency ??= latency;
        lag = latency - initialLatency;
      }
    }
    frameCallback = video.requestVideoFrameCallback(draw);
  }
  function input(action, point, geometry) {
    return new Promise((resolve, reject) => {
      const id = ++sequence;
      const timeout = setTimeout(() => { pending.delete(id); reject(new Error("터치 확인 시간 초과")); }, 3500);
      pending.set(id, error => {
        clearTimeout(timeout);
        if (error) reject(new Error(error)); else resolve("완료");
      });
      dc.send(JSON.stringify({id, action, point, size: geometry}));
    });
  }
  async function connect() {
    const options = {signal: life.signal, cache: "no-store"};
    const config = await fetch("api/rtc/config", options);
    checkSession(config);
    if (!config.ok) throw new Error("WebRTC 설정 요청 실패");
    const ice = await config.json();
    life.signal.throwIfAborted();
    pc = new RTCPeerConnection(ice);
    pc.onconnectionstatechange = () => {
      if (pc.connectionState === "failed") fail(new Error("WebRTC 연결 실패"));
    };
    dc = pc.createDataChannel("control", {ordered: true});
    dc.onopen = () => { if (!life.signal.aborted) view.input(input); };
    dc.onclose = () => fail(new Error("WebRTC 입력 연결 종료"));
    dc.onmessage = e => {
      const msg = JSON.parse(e.data);
      lastMessage = performance.now();
      if (msg.ack !== undefined) {
        pending.get(msg.ack)?.(msg.error);
        pending.delete(msg.ack);
        return;
      }
      if (msg.size && (width !== msg.size[0] || height !== msg.size[1])) {
        [width, height] = msg.size;
        view.reset();
      }
      if (typeof msg.alive === "boolean") view.panel(msg.alive);
    };
    pc.ontrack = e => {
      e.track.onended = () => fail(new Error("WebRTC 영상 종료"));
      video.onerror = () => fail(new Error("WebRTC 재생 실패"));
      if ("jitterBufferTarget" in e.receiver) e.receiver.jitterBufferTarget = 0;
      video.srcObject = new MediaStream([e.track]);
      video.play().catch(fail);
      frameCallback = video.requestVideoFrameCallback(draw);
    };
    pc.addTransceiver("video", {direction: "recvonly"});
    await pc.setLocalDescription(await pc.createOffer());
    for (let i = 0; i < 30 && pc.iceGatheringState !== "complete"; i++) {
      life.signal.throwIfAborted();
      await new Promise(resolve => setTimeout(resolve, 100));
    }
    life.signal.throwIfAborted();
    offered = true;
    const response = await fetch(endpoint, {...options, method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify({size, sdp: pc.localDescription.sdp})});
    checkSession(response);
    if (!response.ok) throw new Error("WebRTC 연결 협상 실패");
    await pc.setRemoteDescription(await response.json());
  }
  const timer = setInterval(() => {
    const now = performance.now();
    if ((!started && now - since > 18000) || (started && now - lastMessage > 8000)) {
      fail(new Error("WebRTC 수신 시간 초과"));
    }
    if (started && now - since >= 1000) {
      view.stats(drawn * 1000 / (now - since), lag);
      drawn = 0; since = now;
    }
    if (now - renew > 30 * 60_000) {
      renew = now;
      fetch("control", {method: "HEAD", signal: life.signal, redirect: "error"}).then(checkSession).catch(fail);
    }
  }, 500);
  try {
    await Promise.race([connect().then(() => stopped), stopped]);
  } finally {
    clearInterval(timer);
    life.abort();
    signal.removeEventListener("abort", abort);
    for (const finish of pending.values()) finish("WebRTC 입력 연결 종료");
    view.input(null);
    if (frameCallback !== undefined) video.cancelVideoFrameCallback(frameCallback);
    video.pause();
    video.srcObject = null;
    pc?.close();
    if (offered) fetch(endpoint, {method: "POST", keepalive: true, headers: {"Content-Type": "application/json"},
      body: '{"close":true}'}).catch(() => {});
  }
}
