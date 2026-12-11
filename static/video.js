"use strict";

function h264Codec(config) {
  // Annex B SPS contains profile_idc, constraint flags and level_idc.
  for (let i = 2; i + 4 < config.length; i++) {
    if (config[i - 2] === 0 && config[i - 1] === 0 && config[i] === 1 && (config[i + 1] & 31) === 7) {
      return "avc1." + Array.from(config.subarray(i + 2, i + 5), b => b.toString(16).padStart(2, "0")).join("");
    }
  }
  throw new Error("H.264 코덱 정보를 읽을 수 없습니다.");
}

function packetBytes(text) {
  if (Uint8Array.fromBase64) return Uint8Array.fromBase64(text);
  const raw = atob(text);
  const bytes = new Uint8Array(raw.length);
  for (let i = 0; i < raw.length; i++) bytes[i] = raw.charCodeAt(i);
  return bytes;
}

const videoViewer = Array.from(crypto.getRandomValues(new Uint8Array(16)),
  b => b.toString(16).padStart(2, "0")).join("");

async function playVideo(size, signal, view) {
  if (!window.VideoDecoder || !window.EncodedVideoChunk) throw new Error("브라우저 H.264 디코더 미지원");
  const source = new EventSource("api/video?size=" + size + "&viewer=" + videoViewer);
  let decoder, config, pending, animation, ended = false;
  let width, height, drawn = 0, firstPTS, firstArrival, lag = 0;
  let lastMessage = performance.now(), waitingSince = lastMessage;
  let since = lastMessage, nextRenew = since + 30 * 60_000;
  let fail;
  const finished = new Promise((_, reject) => { fail = reject; });
  const abort = () => fail(new Error("영상 중지"));
  signal.addEventListener("abort", abort, {once: true});

  function resetDecoder() {
    if (decoder && decoder.state !== "closed") decoder.close();
    decoder = null;
    config = null;
    pending?.close();
    pending = null;
    cancelAnimationFrame(animation);
    animation = null;
    firstPTS = undefined;
    waitingSince = performance.now();
  }
  function output(frame) {
    if (ended || signal.aborted) { frame.close(); return; }
    pending?.close();
    pending = frame;
    if (animation != null) return;
    animation = requestAnimationFrame(() => {
      animation = null;
      try {
        view.draw(pending, width, height);
        waitingSince = 0;
        drawn++;
      } catch (error) { fail(error); }
      finally { pending.close(); pending = null; }
    });
  }
  source.onmessage = message => {
    try {
      lastMessage = performance.now();
      const [type, a, b] = message.data.split(" ");
      if (type === "alive") { view.panel(a === "1"); return; }
      if (type === "size") {
        resetDecoder();
        width = Number(a); height = Number(b);
        view.reset();
        return;
      }
      if (type === "unavailable") throw new Error("기기 영상 연결 종료");
      if (type === "config") {
        resetDecoder();
        config = packetBytes(a);
        return;
      }
      if (!config || (type !== "key" && type !== "delta")) throw new Error("잘못된 영상 패킷");
      if (!decoder) {
        if (type !== "key") return;
        decoder = new VideoDecoder({output, error: fail});
        decoder.configure({codec: h264Codec(config), optimizeForLatency: true});
      }
      let data = packetBytes(b);
      if (type === "key") {
        const unit = new Uint8Array(config.length + data.length);
        unit.set(config); unit.set(data, config.length); data = unit;
      }
      const pts = Number(a);
      if (firstPTS === undefined) { firstPTS = pts; firstArrival = lastMessage; }
      lag = lastMessage - firstArrival - (pts - firstPTS) / 1000;
      if (!waitingSince) waitingSince = lastMessage;
      decoder.decode(new EncodedVideoChunk({type, timestamp: pts, data}));
    } catch (error) { fail(error); }
  };
  source.onerror = () => fail(new Error("영상 전송 연결 끊김"));
  const timer = setInterval(() => {
    const now = performance.now();
    // A still screen may produce no frames. Heartbeats distinguish it from a dead connection.
    if (now - lastMessage > 10000 || (waitingSince && now - waitingSince > 10000)) {
      fail(new Error("영상 응답 시간 초과"));
    }
    if (now >= nextRenew) {
      nextRenew = now + 30 * 60_000;
      fetch("control", {method: "HEAD", signal, redirect: "error"}).then(checkSession).catch(fail);
    }
    if (now - since >= 1000 && (drawn || !waitingSince)) {
      view.stats(drawn * 1000 / (now - since), lag);
      since = now; drawn = 0;
    }
  }, 500);
  try { await finished; }
  finally {
    ended = true;
    clearInterval(timer);
    source.close();
    signal.removeEventListener("abort", abort);
    resetDecoder();
  }
}
