"use strict";
// pyGOMAS web viewer: draws a live match (WebSocket) or plays a replay file.

const TEAMS = { 100: { key: "allied", color: "#e05a4f", fov: "rgba(224,90,79,0.13)" },
                200: { key: "axis", color: "#5b8def", fov: "rgba(91,141,239,0.13)" } };
const CLASS_NAMES = { 0: "soldier", 1: "soldier", 2: "medic", 3: "soldier", 4: "fieldops" };
const CLASS_LETTER = { 0: "?", 1: "S", 2: "M", 3: "E", 4: "F" };
const PACK_MEDIC = 1001, PACK_AMMO = 1002, PACK_FLAG = 1003;
const SHOT_SECONDS = 0.18;

const $ = (id) => document.getElementById(id);
const canvas = $("board");
const ctx = canvas.getContext("2d");

const state = {
  mode: null, header: null, frames: [], result: null,
  playing: true, speed: 1, time: 0, lastWall: null,
  liveTimes: [],  // arrival times of the last live frames (for interpolation)
  shots: [], events: [], seenEvents: 0, lastHitBy: {},
};
const images = {};
let background = null;
let scale = 1;

// ---------------------------------------------------------------- assets

function image(name) {
  if (!images[name]) {
    const img = new Image();
    img.src = "/assets/" + name;
    images[name] = img;
  }
  return images[name];
}

function preload() {
  for (const cls of ["soldier", "medic", "fieldops"]) {
    for (const team of ["allied", "axis"]) {
      for (let i = 1; i <= 8; i++) image(`${cls}_${team}${i}.png`);
    }
  }
  for (let i = 1; i <= 8; i++) image(`flag_${i}.png`);
  ["medpack2.png", "ammopack.png", "grave_allied1.png", "grave_axis1.png", "wall2.png",
   "base4.png", "base3.png", "terrain.jpg"].forEach(image);
}

const ready = (img) => img.complete && img.naturalWidth > 0;

// ---------------------------------------------------------------- layout

function fit() {
  if (!state.header) return;
  const [w, h] = state.header.map.size;
  const box = canvas.parentElement.getBoundingClientRect();
  const size = Math.max(200, Math.min(box.width - 24, box.height - 24));
  const ratio = window.devicePixelRatio || 1;
  scale = size / Math.max(w, h);
  canvas.style.width = `${w * scale}px`;
  canvas.style.height = `${h * scale}px`;
  canvas.width = Math.round(w * scale * ratio);
  canvas.height = Math.round(h * scale * ratio);
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  background = null;
}

function drawBackground() {
  const map = state.header.map;
  const [w, h] = map.size;
  const ratio = window.devicePixelRatio || 1;
  const bg = document.createElement("canvas");
  bg.width = canvas.width; bg.height = canvas.height;
  const b = bg.getContext("2d");
  b.setTransform(ratio, 0, 0, ratio, 0, 0);
  const terrain = image("terrain.jpg");
  if (ready(terrain)) {
    b.drawImage(terrain, 0, 0, w * scale, h * scale);
  } else {
    b.fillStyle = "#3f5a35"; b.fillRect(0, 0, w * scale, h * scale);
  }
  const drawBase = (area, img, color) => {
    if (area[4] === false) return;
    const [x0, z0, x1, z1] = area;
    const sprite = image(img);
    if (ready(sprite)) b.drawImage(sprite, x0 * scale, z0 * scale, (x1 - x0) * scale, (z1 - z0) * scale);
    b.strokeStyle = color; b.lineWidth = 2;
    b.strokeRect(x0 * scale, z0 * scale, (x1 - x0) * scale, (z1 - z0) * scale);
  };
  drawBase(map.allied_base, "base4.png", TEAMS[100].color);
  drawBase(map.axis_base, "base3.png", TEAMS[200].color);
  const wall = image("wall2.png");
  const cell = map.scale * scale;
  map.walls.forEach((row, z) => {
    for (let x = 0; x < row.length; x++) {
      if (row[x] !== "*") continue;
      if (ready(wall)) b.drawImage(wall, x * cell, z * cell, cell + 0.5, cell + 0.5);
      else { b.fillStyle = "#555"; b.fillRect(x * cell, z * cell, cell, cell); }
    }
  });
  background = bg;
}

// ---------------------------------------------------------------- frames

function lerp(a, b, f) { return a + (b - a) * f; }

// The world at game time t: agents and packs, interpolated between two frames.
function sample(t) {
  const frames = state.frames;
  if (!frames.length) return null;
  let hi = frames.findIndex((f) => f.t >= t);
  if (hi === -1) return frames[frames.length - 1];
  if (hi === 0) return frames[0];
  const a = frames[hi - 1], b = frames[hi];
  const f = b.t > a.t ? (t - a.t) / (b.t - a.t) : 1;
  const before = new Map(a.agents.map((x) => [x.name, x]));
  return {
    t,
    packs: b.packs,
    agents: b.agents.map((x) => {
      const p = before.get(x.name);
      if (!p || !x.health) return x;
      return { ...x, position: [lerp(p.position[0], x.position[0], f), 0, lerp(p.position[2], x.position[2], f)] };
    }),
  };
}

function addFrame(frame) {
  state.frames.push(frame);
  if (state.mode === "live" && state.frames.length > 600) state.frames.splice(0, 300);
}

// ---------------------------------------------------------------- events

function clock(t) {
  t = Math.max(0, Math.floor(t));
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
}

function teamOf(name) {
  const troop = (state.header?.troops || []).find((x) => x.name === name);
  return troop ? troop.team : null;
}

function short(name) { return (name || "?").split("@")[0]; }

function describe(e) {
  switch (e.kind) {
    case "died": {
      const by = state.lastHitBy[short(e.troop)];
      return [`☠ ${short(e.troop)}${by ? " killed by " + short(by) : " died"}`, "kill"];
    }
    case "flag_taken": return [`⚑ ${short(e.troop)} took the flag`, "flag"];
    case "flag_dropped": return [`⚑ ${short(e.troop)} dropped the flag`, "flag"];
    case "flag_returned": return [`⚑ ${short(e.troop)} returned the flag`, "flag"];
    case "pack_taken": return [`${short(e.troop)} took ${e.type === PACK_MEDIC ? "a medic" : "an ammo"} pack`, ""];
    case "finished": return [`Game over: ${winnerName(e.winner)} (${e.reason})`, "flag"];
    default: return null;
  }
}

function winnerName(team) {
  if (team === null || team === undefined) return "nobody wins";
  return (TEAMS[team] ? TEAMS[team].key.toUpperCase() : `team ${team}`) + " wins";
}

function handleEvents(frame) {
  for (const e of frame.events || []) {
    if (e.kind === "hit" && e.by) state.lastHitBy[short(e.troop)] = e.by;
    if (e.kind === "shot") state.shots.push({ troop: short(e.troop), target: e.target, t: frame.t, hit: !!e.victim });
    const text = describe(e);
    if (text) state.events.push({ t: frame.t, text: text[0], cls: text[1] });
  }
  if (state.events.length > 200) state.events.splice(0, state.events.length - 200);
}

function renderFeed() {
  const ol = $("events");
  ol.innerHTML = "";
  for (const e of state.events.slice(-60).reverse()) {
    const li = document.createElement("li");
    li.className = e.cls;
    li.innerHTML = `<span class="t">${clock(e.t)}</span>`;
    li.appendChild(document.createTextNode(e.text));
    ol.appendChild(li);
  }
}

// ---------------------------------------------------------------- side panel

function renderTeams(world) {
  for (const team of [100, 200]) {
    const ul = $(`troops-${team}`);
    const troops = world.agents.filter((a) => a.team === team);
    $(`alive-${team}`).textContent = `${troops.filter((a) => a.health > 0).length}/${troops.length}`;
    ul.innerHTML = troops.map((a) => `
      <li class="troop${a.health > 0 ? "" : " dead"}">
        <span class="cls">${CLASS_LETTER[a.type] || "?"}</span>
        <span class="name">${a.name}${a.carrying ? '<span class="flag">⚑</span>' : ""}</span>
        <span class="bars"><span class="bar h"><i style="width:${a.health}%"></i></span>
        <span class="bar a"><i style="width:${a.ammo}%"></i></span></span>
      </li>`).join("");
  }
}

// ---------------------------------------------------------------- drawing

function draw(world, now) {
  const [w, h] = state.header.map.size;
  ctx.clearRect(0, 0, w * scale, h * scale);
  if (!background) drawBackground();
  ctx.drawImage(background, 0, 0, w * scale, h * scale);
  const show = { names: $("show-names").checked, bars: $("show-bars").checked,
                 fov: $("show-fov").checked, shots: $("show-shots").checked };
  const rules = state.header.rules || {};
  const unit = state.header.map.scale;  // map units per cell
  const frameIndex = Math.floor(now * 8) % 8 + 1;

  for (const p of world.packs) {
    const [x, , z] = p.position;
    if (p.type === PACK_FLAG) {
      drawFlag(x, z, frameIndex);
    } else {
      const img = image(p.type === PACK_MEDIC ? "medpack2.png" : "ammopack.png");
      const s = unit * 1.1 * scale;
      if (ready(img)) ctx.drawImage(img, x * scale - s / 2, z * scale - s / 2, s, s);
    }
  }

  if (show.fov) {
    const radius = (rules.view_radius || 50) * scale, half = rules.view_angle || 1;
    for (const a of world.agents) {
      if (a.health <= 0 || (!a.heading[0] && !a.heading[2])) continue;
      const angle = Math.atan2(a.heading[2], a.heading[0]);
      ctx.fillStyle = (TEAMS[a.team] || {}).fov || "rgba(255,255,0,.12)";
      ctx.beginPath();
      ctx.moveTo(a.position[0] * scale, a.position[2] * scale);
      ctx.arc(a.position[0] * scale, a.position[2] * scale, radius, angle - half, angle + half);
      ctx.closePath(); ctx.fill();
    }
  }

  if (show.shots) {
    const byName = new Map(world.agents.map((a) => [a.name, a]));
    state.shots = state.shots.filter((s) => world.t - s.t < SHOT_SECONDS && world.t >= s.t);
    for (const s of state.shots) {
      const shooter = byName.get(s.troop);
      if (!shooter) continue;
      ctx.strokeStyle = s.hit ? "rgba(255,230,120,.95)" : "rgba(255,255,255,.45)";
      ctx.lineWidth = s.hit ? 2 : 1;
      ctx.beginPath();
      ctx.moveTo(shooter.position[0] * scale, shooter.position[2] * scale);
      ctx.lineTo(s.target[0] * scale, s.target[2] * scale);
      ctx.stroke();
    }
  }

  for (const a of world.agents) {
    const x = a.position[0] * scale, z = a.position[2] * scale;
    const team = TEAMS[a.team];
    if (a.health <= 0) {
      const grave = image(`grave_${team ? team.key : "allied"}1.png`);
      const s = unit * 1.2 * scale;
      if (ready(grave)) ctx.drawImage(grave, x - s / 2, z - s / 2, s, s);
      continue;
    }
    const moving = a.velocity[0] || a.velocity[2];
    const name = `${CLASS_NAMES[a.type] || "soldier"}_${team ? team.key : "allied"}${moving ? frameIndex : 1}.png`;
    const img = image(name);
    const height = unit * 2.0 * scale;
    ctx.save();
    ctx.translate(x, z);
    if (a.heading[0] || a.heading[2]) ctx.rotate(Math.atan2(a.heading[2], a.heading[0]) + Math.PI / 2);
    if (ready(img) && team) {
      const width = height * img.naturalWidth / img.naturalHeight;
      ctx.drawImage(img, -width / 2, -height / 2, width, height);
    } else {
      ctx.fillStyle = team ? team.color : "#ff0";
      ctx.beginPath(); ctx.arc(0, 0, unit * 0.6 * scale, 0, 2 * Math.PI); ctx.fill();
    }
    ctx.restore();
    if (a.carrying) drawFlag(x / scale + unit * 0.8, z / scale - unit * 0.8, frameIndex, 0.7);
    if (show.bars) {
      const bw = unit * 1.6 * scale, top = z + height / 2 + 1;
      ctx.fillStyle = "#300"; ctx.fillRect(x - bw / 2, top, bw, 3);
      ctx.fillStyle = "#4cc38a"; ctx.fillRect(x - bw / 2, top, bw * a.health / 100, 3);
      ctx.fillStyle = "#333"; ctx.fillRect(x - bw / 2, top + 4, bw, 2);
      ctx.fillStyle = "#c9ced6"; ctx.fillRect(x - bw / 2, top + 4, bw * a.ammo / 100, 2);
    }
    if (show.names) {
      ctx.font = "11px system-ui, sans-serif";
      ctx.textAlign = "center";
      ctx.lineWidth = 3; ctx.strokeStyle = "rgba(0,0,0,.7)";
      ctx.strokeText(a.name, x, z - height / 2 - 3);
      ctx.fillStyle = team ? team.color : "#fff";
      ctx.fillText(a.name, x, z - height / 2 - 3);
    }
  }
}

function drawFlag(x, z, index, size = 1) {
  const img = image(`flag_${index}.png`);
  const unit = state.header.map.scale;
  const h = unit * 2.2 * size * scale;
  if (ready(img)) {
    const w = h * img.naturalWidth / img.naturalHeight;
    ctx.drawImage(img, x * scale - w / 2, z * scale - h, w, h);
  } else {
    ctx.fillStyle = "#e3b341"; ctx.fillRect(x * scale - 3, z * scale - h, 6, h);
  }
}

// ---------------------------------------------------------------- loop

let lastPanel = 0;
function tick(nowMs) {
  requestAnimationFrame(tick);
  if (!state.header || !state.frames.length) return;
  const now = nowMs / 1000;
  if (state.mode === "replay") {
    if (state.lastWall !== null && state.playing) state.time += (now - state.lastWall) * state.speed;
    const end = state.frames[state.frames.length - 1].t;
    if (state.time >= end) { state.time = end; setPlaying(false); }
  } else {
    // live: a little behind the last frame, to interpolate between two frames
    const last = state.frames[state.frames.length - 1];
    const arrived = state.liveTimes[state.liveTimes.length - 1] || now;
    state.time = Math.min(last.t, last.t - 0.1 + (now - arrived));
  }
  state.lastWall = now;
  const world = sample(state.time);
  // events up to the current time
  while (state.seenEvents < state.frames.length && state.frames[state.seenEvents].t <= state.time) {
    handleEvents(state.frames[state.seenEvents]);
    state.seenEvents++;
  }
  draw(world, now);
  $("clock").textContent = clock(world.t);
  if (now - lastPanel > 0.25) {
    lastPanel = now;
    renderTeams(world);
    renderFeed();
    if (state.mode === "replay") {
      const end = state.frames[state.frames.length - 1].t || 1;
      $("seek").value = Math.round(1000 * state.time / end);
      $("seek-time").textContent = `${clock(state.time)} / ${clock(end)}`;
    }
  }
}

function setHeader(header) {
  state.header = header;
  $("map-name").textContent = header.map_name;
  $("mode-name").textContent = header.mode.replace(/_/g, " ");
  $("match-time").textContent = clock(header.rules.match_time);
  fit();
}

function showResult(result) {
  state.result = result;
  const status = $("status");
  status.className = "status finished";
  status.textContent = "finished";
  if (!result) return;
  const banner = $("banner");
  banner.innerHTML = `${winnerName(result.winner)}<small>${result.reason} · ${clock(result.time)}</small>`;
  banner.classList.remove("hidden");
}

function setPlaying(playing) {
  state.playing = playing;
  $("play").textContent = playing ? "❚❚" : "▶";
}

// Replay: restart the event feed when seeking backwards.
function seekTo(t) {
  state.time = t;
  state.events = []; state.shots = []; state.seenEvents = 0; state.lastHitBy = {};
  $("banner").classList.add("hidden");
}

async function startReplay() {
  const status = $("status");
  status.className = "status replay"; status.textContent = "loading replay…";
  const text = await (await fetch("/api/replay")).text();
  for (const line of text.split("\n")) {
    if (!line) continue;
    const item = JSON.parse(line);
    if (item.format) setHeader(item);
    else if (item.frame) state.frames.push(item.frame);
    else if ("result" in item) state.result = item.result;
  }
  status.textContent = "replay";
  $("controls").classList.remove("hidden");
  $("play").onclick = () => {
    const end = state.frames[state.frames.length - 1].t;
    if (!state.playing && state.time >= end) seekTo(0);
    setPlaying(!state.playing);
  };
  $("speed").onchange = (e) => { state.speed = parseFloat(e.target.value); };
  $("seek").oninput = (e) => {
    const end = state.frames[state.frames.length - 1].t;
    seekTo(end * e.target.value / 1000);
  };
  document.addEventListener("keydown", (e) => {
    if (e.code === "Space") { e.preventDefault(); $("play").click(); }
  });
  state.time = 0;
  setPlaying(true);
  const end = state.frames.length ? state.frames[state.frames.length - 1] : null;
  if (end) {
    const check = setInterval(() => {
      if (state.time >= end.t && state.result) { showResult(state.result); clearInterval(check); }
    }, 300);
  }
}

function startLive() {
  const status = $("status");
  const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`;
  const ws = new WebSocket(url);
  ws.onopen = () => { status.className = "status"; status.textContent = "waiting for the match"; };
  ws.onmessage = (msg) => {
    const data = JSON.parse(msg.data);
    if (data.type === "header") setHeader(data.header);
    else if (data.type === "frame") {
      if (!state.result) { status.className = "status live"; status.textContent = "● live"; }
      addFrame(data.frame);
      state.liveTimes.push(performance.now() / 1000);
      if (state.liveTimes.length > 10) state.liveTimes.shift();
    } else if (data.type === "end") showResult(data.result);
  };
  ws.onclose = () => {
    if (!state.result) { status.className = "status"; status.textContent = "disconnected"; }
  };
}

async function main() {
  preload();
  window.addEventListener("resize", fit);
  const mode = (await (await fetch("/api/mode")).json()).mode;
  state.mode = mode;
  if (mode === "replay") await startReplay(); else startLive();
  requestAnimationFrame(tick);
}

main();
