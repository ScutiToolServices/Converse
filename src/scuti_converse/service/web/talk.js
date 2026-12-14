/* Converse talk page: microphone in, spoken reply out, over one WebSocket.
 * Real calls only, no example data. Server and model text goes into text nodes, never HTML. */
"use strict";

const $ = (id) => document.getElementById(id);

/* ---- Identity: username required by the service; token memory only, never stored ---- */

let token = "";       // X-Internal-Token; memory only, never stored

function authHeaders(extra = {}) {
  const name = $("username").value.trim();
  const headers = { ...extra };
  if (name) headers["X-Requester-Username"] = name;
  if (token) headers["X-Internal-Token"] = token;
  return headers;
}

/* ---- Errors and state announcements ---- */

/** The state line; its role="status" announces every change to a screen reader. */
function say(text, kind = "") {
  const state = $("state");
  state.textContent = text;
  state.classList.remove("listening", "speaking", "error");
  if (kind) state.classList.add(kind);
}

/* ---- Session lifecycle ----
 * Start: microphone -> AudioWorklet (16 kHz s16le, 30 ms frames) -> ticket -> WebSocket.
 * Stop: {"type":"stop"}, close the socket, drop playback, release the microphone.
 * Every failure path (refused mic, refused or full session, dropped connection,
 * server error event) goes through endSession and lands back on "Start". */

let ws = null;
let micStream = null;
let audioCtx = null;
let micNode = null;      // AudioWorkletNode: mic -> s16le frames out over the port
let micSource = null;
let playRate = 24000;    // corrected by the first "audio" event
let playAt = 0;
let playing = [];
let sessionState = "off";   // off | starting | open
let sessionVersion = 0;     // bumped by every endSession; stale events are ignored
let lastError = "";         // why the server is about to close, if it said

const WORKLET = `
class Frames extends AudioWorkletProcessor {
  constructor() { super(); this.buf = new Int16Array(480); this.n = 0; }
  process(inputs) {
    const ch = inputs[0][0];
    if (!ch) return true;
    for (let i = 0; i < ch.length; i++) {
      this.buf[this.n++] = Math.max(-1, Math.min(1, ch[i])) * 32767;
      if (this.n === 480) { this.port.postMessage(this.buf.slice().buffer); this.n = 0; }
    }
    return true;
  }
}
registerProcessor("frames", Frames);`;

function setSessionUI(state) {
  const button = $("session-btn");
  // The label stays "Start" while starting: a busy button keeps its size.
  button.classList.toggle("busy", state === "starting");
  button.setAttribute("aria-disabled", String(state === "starting"));
  $("session-label").textContent = state === "open" ? "Stop" : "Start";
}

/** Stop and drop all queued playback: on speech_start, interrupted and stop. */
function flushPlayback() {
  for (const source of playing) {
    try { source.stop(); } catch { /* already ended */ }
  }
  playing = [];
  playAt = 0;
}

function playChunk(buffer) {
  const pcm = new Int16Array(buffer.slice(0, buffer.byteLength - (buffer.byteLength % 2)));
  if (!pcm.length) return;
  const audio = audioCtx.createBuffer(1, pcm.length, playRate);
  const data = audio.getChannelData(0);
  for (let i = 0; i < pcm.length; i++) data[i] = pcm[i] / 32768;
  const source = audioCtx.createBufferSource();
  source.buffer = audio;
  source.connect(audioCtx.destination);
  playAt = Math.max(playAt, audioCtx.currentTime + 0.05);
  source.start(playAt);
  playAt += audio.duration;
  playing.push(source);
  source.onended = () => { playing = playing.filter((s) => s !== source); };
}

/* ---- Transcript and tool log ---- */

function addLine(listId, emptyId, text) {
  $(emptyId).hidden = true;
  const li = document.createElement("li");
  li.className = listId === "you-lines" ? "you" : "bot";
  li.textContent = text;          // textContent: server/model text is never HTML
  $(listId).append(li);
  li.scrollIntoView({ block: "nearest" });
}

/** tool {name, status: running|done|failed}: a running line is finished by its outcome. */
function addToolEntry(name, status) {
  $("tool-empty").hidden = true;
  const list = $("tool-list");
  let entry;
  if (status === "running") {
    entry = document.createElement("li");
    entry.className = "status-running";
    entry.dataset.name = name;
    const label = document.createElement("span");
    label.className = "tool-name";
    label.textContent = name;
    const state = document.createElement("span");
    state.className = "tool-state";
    state.textContent = "running";
    entry.append(label, state);
    list.append(entry);
    return;
  }
  entry = [...list.querySelectorAll("li[data-name]")]
    .find((li) => li.dataset.name === name && li.classList.contains("status-running"));
  if (!entry) {
    entry = document.createElement("li");
    entry.dataset.name = name;
    const label = document.createElement("span");
    label.className = "tool-name";
    label.textContent = name;
    entry.append(label);
    list.append(entry);
  }
  entry.classList.remove("status-running");
  entry.classList.add(status === "done" ? "status-done" : "status-failed");
  let state = entry.querySelector(".tool-state");
  if (!state) {
    state = document.createElement("span");
    state.className = "tool-state";
    entry.append(state);
  }
  state.textContent = status;
}

function handleEvent(message) {
  switch (message.type) {
    case "ready":
      say("Listening. Speak when you like.", "listening");
      break;
    case "speech_start":
      flushPlayback();
      say("Hearing you…", "listening");
      break;
    case "interrupted":
      flushPlayback();
      say("Interrupted.", "listening");
      break;
    case "transcript":
      addLine("you-lines", "you-empty", message.text);
      say("Thinking…", "listening");
      break;
    case "reply_text":
      addLine("bot-lines", "bot-empty", message.text);
      say("Speaking. Talk to interrupt.", "speaking");
      break;
    case "audio":
      playRate = message.rate;
      break;
    case "tool":
      addToolEntry(message.name, message.status);
      break;
    case "turn_end":
      if (!$("state").classList.contains("error")) say("Listening. Speak when you like.", "listening");
      break;
    case "error":
      // A failed turn leaves the session open; a limit is followed by the server closing it.
      lastError = message.message || "The session hit an error.";
      say(lastError, "error");
      break;
  }
}

/* ---- Start ---- */

async function startSession() {
  if (sessionState !== "off") return;
  const version = ++sessionVersion;
  lastError = "";
  sessionState = "starting";
  setSessionUI("starting");

  try {
    if (!$("username").value.trim()) {
      throw new Error("Enter a username first.");
    }
    say("Asking for the microphone…");
    if (!navigator.mediaDevices?.getUserMedia || typeof AudioWorkletNode === "undefined") {
      throw new Error("This browser gives no microphone here (the page is not on a secure address, or it is framed without permission).");
    }
    try {
      micStream = await navigator.mediaDevices.getUserMedia({
        audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch {
      throw new Error("Microphone access failed. Allow access in the browser and start again.");
    }
    if (version !== sessionVersion) return;   // stopped while the browser asked: endSession cleans up

    audioCtx = new AudioContext({ sampleRate: 16000 });
    const moduleUrl = URL.createObjectURL(new Blob([WORKLET], { type: "text/javascript" }));
    try {
      await audioCtx.audioWorklet.addModule(moduleUrl);
    } finally {
      URL.revokeObjectURL(moduleUrl);
    }
    if (version !== sessionVersion) return;

    micNode = new AudioWorkletNode(audioCtx, "frames");
    micSource = audioCtx.createMediaStreamSource(micStream);
    micSource.connect(micNode);   // frames leave over the port; nothing is monitored

    say("Connecting…");
    const ticket = await fetchTicket();
    if (version !== sessionVersion) return;   // stopped meanwhile: endSession released everything
    await openSocket(ticket, version);
    if (version !== sessionVersion) return;
  } catch (error) {
    if (version !== sessionVersion) return;   // a stop already handled this; do not announce twice
    endSession(error.message, "error");
    return;
  }

  sessionState = "open";
  setSessionUI("open");
}

/** POST /api/ticket (token header when one is set) -> single-use ticket. */
async function fetchTicket() {
  let response;
  try {
    response = await fetch("api/ticket", {
      method: "POST",
      headers: authHeaders(),
      cache: "no-store",
      redirect: "error",
    });
  } catch {
    throw new Error("Could not reach the Converse service. Check the address and try again.");
  }
  let data = null;
  try { data = await response.json(); } catch { data = null; }
  if (!response.ok || typeof data?.ticket !== "string" || !data.ticket) {
    const detail = data && typeof data.message === "string" && data.message
      ? data.message
      : `the service refused the request (${response.status}).`;
    throw new Error(`No session ticket: ${detail}`);
  }
  return data.ticket;
}

/** Open ws at <page path>ws?ticket=... and wire the handlers. */
function openSocket(ticket, version) {
  return new Promise((resolve, reject) => {
    const scheme = location.protocol === "https:" ? "wss" : "ws";
    const basePath = location.pathname.replace(/[^/]*$/, "");   // relative path: works under a prefix
    let socket;
    try {
      socket = new WebSocket(`${scheme}://${location.host}${basePath}ws?ticket=${encodeURIComponent(ticket)}`);
    } catch {
      reject(new Error("Could not open the session connection. Check the address and try again."));
      return;
    }
    ws = socket;
    socket.binaryType = "arraybuffer";

    micNode.port.onmessage = (event) => {
      if (socket.readyState === WebSocket.OPEN) socket.send(event.data);
    };

    socket.onopen = () => {
      if (version !== sessionVersion) { socket.close(); return; }
      resolve();
    };
    socket.onmessage = (event) => {
      if (version !== sessionVersion) return;
      if (typeof event.data === "string") {
        try { handleEvent(JSON.parse(event.data)); } catch { /* not JSON: ignored */ }
      } else {
        playChunk(event.data);
      }
    };
    socket.onclose = (event) => {
      if (version !== sessionVersion) return;
      let message;
      if (event.code === 1008) message = "The session was refused. Check the username and token, then start again.";
      else if (event.code === 1013) message = "All sessions are in use. Wait a moment and start again.";
      else if (event.code === 1009) message = "An audio frame was too large and the session was closed. Start again.";
      else message = (event.code === 1000 && lastError) || "The connection dropped. Start again when you like.";
      endSession(message, "error");
      reject(new Error(message));   // settles a still-pending start; a no-op once resolved
    };
    socket.onerror = () => {
      if (version === sessionVersion && socket.readyState === WebSocket.CONNECTING) {
        reject(new Error("Could not open the session connection. Check the address and try again."));
      }
    };
  });
}

/* ---- Stop: user action, a server error event, or a closed socket ---- */

function endSession(message, kind = "") {
  // Announce unless this is only cleanup after an earlier stop already said why.
  const announce = sessionState !== "off" || message !== undefined;
  sessionVersion++;
  sessionState = "off";
  flushPlayback();
  if (ws) {
    const socket = ws;
    ws = null;
    socket.onopen = null;
    socket.onmessage = null;
    socket.onerror = null;
    socket.onclose = null;
    try { if (socket.readyState === WebSocket.OPEN) socket.send('{"type":"stop"}'); } catch { /* closing anyway */ }
    try { socket.close(1000, "stopped"); } catch { try { socket.close(); } catch { /* already closed */ } }
  }
  if (micSource) { try { micSource.disconnect(); } catch { /* already gone */ } micSource = null; }
  if (micNode) { try { micNode.port.onmessage = null; } catch { /* already gone */ } try { micNode.disconnect(); } catch { /* already gone */ } micNode = null; }
  if (micStream) {
    for (const track of micStream.getTracks()) track.stop();
    micStream = null;
  }
  if (audioCtx) {
    audioCtx.close().catch(() => { /* already closed */ });
    audioCtx = null;
  }
  setSessionUI("off");
  if (announce) say(message || "Stopped.", kind);
}

/* ---- Wire up ---- */

$("session-btn").addEventListener("click", () => {
  if (sessionState === "open") {
    endSession("Stopped.");
  } else if (sessionState === "starting") {
    endSession("Stopped before the session opened.");   // cancel a slow start: mic and ticket dropped
  } else {
    startSession();
  }
});

$("token").addEventListener("input", (event) => {
  token = event.target.value.trim();
});
