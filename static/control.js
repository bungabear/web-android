"use strict";

const el = id => document.getElementById(id);
const screen = el("screen");
const ctx = screen.getContext("2d", {alpha: false});
const keyboard = el("keyboard");
const panelOff = el("panel-off");
let panelChange = 0;
function checkSession(response) {
  if (response.status === 401) {
    location.replace("login");
    throw new Error("로그인이 만료되었습니다.");
  }
  return response;
}
el("logout").onclick = async () => {
  try {
    const response = await fetch("logout", {method: "POST", headers: {"Content-Type": "application/json"}, body: "{}"});
    if (!response.ok && response.status !== 401) throw new Error("HTTP " + response.status);
    location.replace("login");
  } catch (error) {
    el("input-error").textContent = "로그아웃 실패 · " + error.message;
  }
};
const actions = [
  ["설정 열기", "api/open-settings", {}],
  ["빠른 설정 열기", "api/open-settings", {page: "quick"}],
  ["화면 좌표 터치", "api/tap", {x: 300, y: 640}],
  ["버튼 찾아 누르기", "api/click", {text: "디스플레이"}],
  ["스와이프", "api/swipe", {x1: 500, y1: 1400, x2: 500, y2: 600}],
  ["키 누르기", "api/press", {key: "back"}],
  ["텍스트 입력", "api/input", {text: "", clear: false}],
  ["앱 열기", "api/start-app", {package_name: "com.android.chrome"}],
  ["휴대폰 패널·밝기", "api/display", {action: "off"}],
  ["JSON-RPC 호출", "jsonrpc/0", {jsonrpc: "2.0", id: 1, method: "deviceInfo", params: []}]
];

let queue = Promise.resolve();
let rtcInput = null;
function enqueueInput(operation) {
  const task = queue.then(operation);
  queue = task.catch(() => {});
  return task;
}
function send(path, body) {
  return enqueueInput(async () => {
    if (rtcInput && (path === "api/tap" || path === "api/swipe")) {
      return rtcInput(path.slice(4), body, [deviceWidth, deviceHeight]);
    }
    const response = await fetch(path, {method: "POST", credentials: "same-origin",
      headers: {"Content-Type": "application/json"}, body: JSON.stringify(body)});
    checkSession(response);
    const raw = await response.text();
    let detail = raw;
    if (response.headers.get("content-type")?.includes("application/json")) {
      detail = JSON.stringify(JSON.parse(raw), null, 2);
    }
    if (!response.ok) throw new Error("HTTP " + response.status + (detail ? "\n" + detail : ""));
    if (path === "api/display" && (body.action === "on" || body.action === "off")) {
      panelOff.checked = body.action === "off";
      panelOff.indeterminate = false;
    }
    return "HTTP " + response.status + (detail ? "\n" + detail : " · 완료");
  });
}
function control(path, body) {
  el("input-error").textContent = "";
  send(path, body).catch(error => { el("input-error").textContent = error.message; });
}

for (const [index, [label]] of actions.entries()) el("action").add(new Option(label, index));
function selectAction() {
  const [, path, sample] = actions[el("action").selectedIndex];
  el("endpoint").textContent = "POST /" + path;
  el("body").value = JSON.stringify(sample, null, 2);
}
el("action").addEventListener("change", selectAction);
selectAction();
el("commands").addEventListener("submit", async event => {
  event.preventDefault();
  const submit = event.currentTarget.querySelector("button");
  submit.disabled = true;
  try {
    const body = JSON.parse(el("body").value);
    el("result").textContent = "전송 중…";
    el("result").textContent = await send(actions[el("action").selectedIndex][1], body);
  } catch (error) {
    el("result").textContent = error.message;
  } finally {
    submit.disabled = false;
  }
});

let paused = false;
let hasFrame = false;
let stream;
let gesture;
let deviceWidth = 0;
let deviceHeight = 0;
async function refreshFrames(preferSmall = false) {
  gesture = null;
  stream?.abort();
  const controller = new AbortController();
  stream = controller;
  rtcInput = null;
  hasFrame = false;
  if (paused || document.hidden) {
    el("connection").textContent = "일시정지";
    return;
  }
  el("frame-timing").textContent = "";
  const setting = el("quality").value;
  const size = setting === "auto" ? (preferSmall === true ? "small" : "medium") : setting;
  let fallback;
  const modes = el("transport").value === "rtc" ? ["WebRTC", "H.264"] : ["H.264"];
  for (const mode of modes) {
    hasFrame = false;
    gesture = null;
    el("connection").textContent = mode + " 연결 중";
    try {
      await (mode === "WebRTC" ? playRTC : playVideo)(size, controller.signal, {
        input(fn) { if (stream === controller) rtcInput = fn; },
        reset() { hasFrame = false; gesture = null; },
        panel(off) {
          if (!panelOff.disabled && !panelOff.indeterminate) panelOff.checked = off;
        },
        draw(frame, width, height) {
          if (controller.signal.aborted) return;
          const w = frame.displayWidth || frame.videoWidth, h = frame.displayHeight || frame.videoHeight;
          const resized = screen.width !== w || screen.height !== h;
          if (resized) {
            screen.width = w; screen.height = h;
            gesture = null;
          }
          deviceWidth = width; deviceHeight = height;
          ctx.drawImage(frame, 0, 0);
          if (!hasFrame) el("connection").textContent = mode + " · 연결됨";
          hasFrame = true;
        },
        stats(fps, lag) {
          if (controller.signal.aborted || !hasFrame) return;
          el("connection").textContent = mode + " · " + screen.width + " × " + screen.height + " · " + fps.toFixed(1) + " fps";
          if (setting === "auto" && size === "medium" && lag > 1500) refreshFrames(true);
        }
      });
    } catch (error) {
      if (controller.signal.aborted) return;
      fallback = error.message;
      el("frame-timing").textContent = fallback;
    }
  }
  hasFrame = false;
  gesture = null;
  el("connection").textContent = "JPEG 전환 중";
  el("frame-timing").textContent = fallback;
  let frames = 0;
  let since = performance.now();
  let autoSize = "medium";
  let fastFrames = 0;
  while (!controller.signal.aborted) {
    const start = performance.now();
    const waiting = setTimeout(() => {
      if (!controller.signal.aborted) el("frame-timing").textContent = "프레임 수신 대기 중 · 2초 이상";
    }, 2000);
    let delay;
    try {
      const setting = el("quality").value;
      const framePanelChange = panelChange;
      const size = setting === "auto" ? autoSize : setting;
      const response = await fetch("api/frame.jpg?size=" + size, {signal: controller.signal, cache: "no-store"});
      checkSession(response);
      if (!response.ok) throw new Error("HTTP " + response.status);
      const blob = await response.blob();
      const received = performance.now();
      const bitmap = await createImageBitmap(blob);
      try {
        if (controller.signal.aborted) return;
        const mode = response.headers.get("X-Panel-Off");
        if (mode !== null && !panelOff.disabled && !panelOff.indeterminate && framePanelChange === panelChange) {
          panelOff.checked = mode === "1";
          panelOff.indeterminate = false;
        }
        const width = Number(response.headers.get("X-Screen-Width")) || bitmap.width;
        const height = Number(response.headers.get("X-Screen-Height")) || bitmap.height;
        if (width !== deviceWidth || height !== deviceHeight || screen.width !== bitmap.width || screen.height !== bitmap.height) {
          gesture = null;
          deviceWidth = width;
          deviceHeight = height;
          screen.width = bitmap.width;
          screen.height = bitmap.height;
        }
        ctx.drawImage(bitmap, 0, 0);
      } finally {
        bitmap.close();
      }
      if (!hasFrame) el("connection").textContent = "JPEG · 연결됨";
      hasFrame = true;
      frames++;
      const now = performance.now();
      const timing = response.headers.get("Server-Timing") || "";
      const lock = Number(timing.match(/lock;dur=([\d.]+)/)?.[1] || 0);
      const capture = Number(timing.match(/capture;dur=([\d.]+)/)?.[1] || 0);
      // Includes RTT, proxy/WSGI queuing, body transfer and client scheduling.
      const transit = Math.max(0, received - start - lock - capture);
      if (setting === "auto") {
        if (transit > 450) {
          autoSize = "small";
          fastFrames = 0;
        } else if (transit < 100 && ++fastFrames >= 12) {
          autoSize = "medium";
        } else if (transit >= 100) {
          fastFrames = 0;
        }
      }
      if (now - since >= 1000) {
        el("connection").textContent = "JPEG · " + screen.width + " × " + screen.height + " · " +
          (frames * 1000 / (now - since)).toFixed(1) + " fps";
        el("frame-timing").textContent = fallback + " · " + Math.round(blob.size / 1024) + " KiB · 잠금 대기 " +
          Math.round(lock) + " ms · 캡처 " + Math.round(capture) + " ms · 왕복·전송 등 " +
          Math.round(transit) + " ms · 그리기 " + Math.round(now - received) + " ms";
        frames = 0;
        since = now;
      }
      delay = Math.max(0, 125 - (now - start));
    } catch (error) {
      if (controller.signal.aborted) return;
      hasFrame = false;
      gesture = null;
      el("connection").textContent = "재연결 중 · " + error.message;
      delay = 1200;
    } finally {
      clearTimeout(waiting);
    }
    await new Promise(resolve => setTimeout(resolve, delay));
  }
}
el("quality").addEventListener("change", refreshFrames);
el("transport").addEventListener("change", refreshFrames);
el("pause").onclick = () => {
  paused = !paused;
  el("pause").textContent = paused ? "다시 보기" : "일시정지";
  refreshFrames();
};
document.addEventListener("visibilitychange", refreshFrames);
window.addEventListener("pagehide", () => { gesture = null; stream?.abort(); });
window.addEventListener("pageshow", refreshFrames);

function point(event) {
  const rect = screen.getBoundingClientRect();
  const pixel = (offset, length, size) => Math.max(0, Math.min(size - 1, Math.floor(offset * size / length)));
  return {x: pixel(event.clientX - rect.left, rect.width, deviceWidth),
          y: pixel(event.clientY - rect.top, rect.height, deviceHeight)};
}
screen.addEventListener("pointerdown", event => {
  if (!hasFrame || !event.isPrimary || event.button !== 0) return;
  event.preventDefault();
  screen.setPointerCapture(event.pointerId);
  gesture = {id: event.pointerId, start: point(event), x: event.clientX, y: event.clientY};
});
screen.addEventListener("pointerup", event => {
  if (!hasFrame || gesture?.id !== event.pointerId) return;
  const end = point(event);
  const {start, x, y} = gesture;
  gesture = null;
  flushText();
  if (Math.hypot(x - event.clientX, y - event.clientY) < 5) control("api/tap", end);
  else control("api/swipe", {x1: start.x, y1: start.y, x2: end.x, y2: end.y});
  keyboard.focus({preventScroll: true});
});
screen.addEventListener("lostpointercapture", () => { gesture = null; });

let composing = false;
let inputTimer;
function flushText() {
  clearTimeout(inputTimer);
  if (composing || !keyboard.value) return;
  const text = keyboard.value;
  keyboard.value = "";
  control("api/input", {text});
}
function scheduleText() {
  clearTimeout(inputTimer);
  if (!composing) inputTimer = setTimeout(flushText, 70);
}
keyboard.addEventListener("input", scheduleText);
keyboard.addEventListener("compositionstart", () => { composing = true; clearTimeout(inputTimer); });
keyboard.addEventListener("compositionend", () => { composing = false; scheduleText(); });
keyboard.addEventListener("blur", flushText);
const keys = {Enter: "enter", Escape: "back", Backspace: "delete", ArrowLeft: "left",
              ArrowRight: "right", ArrowUp: "up", ArrowDown: "down"};
keyboard.addEventListener("keydown", event => {
  if (composing || event.isComposing || event.keyCode === 229 || event.ctrlKey ||
      event.altKey || event.metaKey || !Object.hasOwn(keys, event.key)) return;
  event.preventDefault();
  flushText();
  control("api/press", {key: keys[event.key]});
});
for (const button of document.querySelectorAll("[data-key]")) {
  button.onclick = () => { flushText(); control("api/press", {key: button.dataset.key}); };
}
for (const button of document.querySelectorAll("[data-display]")) {
  button.onclick = async () => {
    const status = el("display-status");
    try {
      status.textContent = button.textContent + " 요청 중…";
      await send("api/display", {action: button.dataset.display});
      status.textContent = button.textContent + " 요청을 처리했습니다.";
    } catch (error) {
      status.textContent = error.message;
    }
  };
}

async function applyPanelMode(off) {
  const change = ++panelChange;
  panelOff.disabled = true;
  const status = el("display-status");
  status.textContent = off ? "패널을 끄는 중…" : "패널을 켜는 중…";
  try {
    await send("api/display", {action: off ? "off" : "on"});
    status.textContent = off ? "실제 패널이 꺼졌습니다. 웹 화면과 터치는 계속 작동합니다." : "휴대폰 패널이 켜졌습니다.";
  } catch (error) {
    panelOff.indeterminate = true;
    status.textContent = "패널 변경 실패 · " + error.message;
  } finally {
    if (change === panelChange) {
      panelOff.disabled = false;
      ++panelChange;
    }
  }
}
panelOff.addEventListener("change", () => applyPanelMode(panelOff.checked));
window.addEventListener("pageshow", () => applyPanelMode(true));
