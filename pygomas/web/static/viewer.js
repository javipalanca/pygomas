"use strict";
// pyGOMAS web viewer: draws a live match (WebSocket) or plays a replay file.
// Positions are in map units (the server's world coordinates); `px()` turns them into pixels.

const TEAMS = {
  100: { key: "allied", name: "Allied", color: "#ef5b4c", rgb: "239,91,76", tracer: "255,178,120" },
  200: { key: "axis", name: "Axis", color: "#4f8ff7", rgb: "79,143,247", tracer: "160,200,255" },
};
const CLASSES = {
  0: ["soldier", "?"], 1: ["soldier", "S"], 2: ["medic", "M"], 3: ["soldier", "E"], 4: ["fieldops", "F"],
};
const PACK_MEDIC = 1001, PACK_FLAG = 1003;
const GOLD = "#f2b84b";

const $ = (id) => document.getElementById(id);
const canvas = $("board");
const ctx = canvas.getContext("2d");

const state = {
  mode: null, header: null, frames: [], result: null,
  playing: true, speed: 1, time: 0, lastWall: null, arrived: 0,
  seen: 0,            // frames whose events were processed
  feed: [], feedDirty: true, fx: [], lastHitBy: {}, hover: null,
  teamOf: {},         // troop name -> team
  selected: null,     // the troop whose mind is shown
  routes: new Map(),  // troop name -> the route (map points) it was told to walk last
  world: null,        // what is drawn now
};
const images = {};
let background = null;
let scale = 1;        // pixels per map unit (the whole map fits the board)
// the camera: zoom (1 = the whole map) and the map point at the top left corner
const view = { zoom: 1, x: 0, z: 0, follow: false };
let backgroundView = "";  // the view the background was drawn for
const MAX_ZOOM = 8;
// the 3D view (viewer3d.js, three.js from a CDN), loaded the first time it is opened
const view3d = { on: false, api: null, loading: null };

// ---------------------------------------------------------------- assets

function image(name) {
  if (!images[name]) {
    const img = new Image();
    img.onload = () => { background = null; };  // draw the map again with it
    img.src = "/assets/" + name;
    images[name] = img;
  }
  return images[name];
}
const ready = (img) => img && img.complete && img.naturalWidth > 0;

function preload() {
  const names = ["terrain.jpg", "wall2.png", "base4.png", "base3.png", "medpack2.png", "ammopack.png",
                 "grave_allied1.png", "grave_axis1.png"];
  for (const cls of ["soldier", "medic", "fieldops"]) {
    for (const team of ["allied", "axis"]) {
      for (let i = 1; i <= 8; i++) names.push(`${cls}_${team}${i}.png`);
    }
  }
  for (let i = 1; i <= 8; i++) names.push(`flag_${i}.png`);
  const all = names.map((n) => image(n).decode().catch(() => null));
  // Do not wait for ever for a missing picture
  return Promise.race([Promise.all(all), new Promise((ok) => setTimeout(ok, 4000))]);
}

// ---------------------------------------------------------------- helpers

const px = (v) => v * scale;
const lerp = (a, b, f) => a + (b - a) * f;
const clamp = (v, a, b) => Math.max(a, Math.min(b, v));
const short = (name) => (name || "?").split("@")[0];
const cell = () => state.header.map.scale;  // map units per cell

function clock(t) {
  t = Math.max(0, Math.floor(t));
  return `${Math.floor(t / 60)}:${String(t % 60).padStart(2, "0")}`;
}

function hash(text) {  // small deterministic number in [0, 1)
  let h = 2166136261;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 16777619);
  return ((h >>> 0) % 10000) / 10000;
}

function healthColor(h) {
  return h > 60 ? "#46c98a" : h > 30 ? "#e8c547" : "#ec5a4f";
}

function frameDt() {
  const r = state.header?.rules || {};
  return (r.perception_every || 2) / (r.tick_rate || 20);
}

function escapeHtml(text) {
  return String(text).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
}

// ---------------------------------------------------------------- layout and map

function fit() {
  if (!state.header) return;
  const [w, h] = state.header.map.size;
  const box = $("board-wrap").getBoundingClientRect();
  const avail = Math.max(200, Math.min(box.width - 32, box.height - 32));
  const ratio = window.devicePixelRatio || 1;
  scale = avail / Math.max(w, h);
  canvas.style.width = `${Math.round(w * scale)}px`;
  canvas.style.height = `${Math.round(h * scale)}px`;
  canvas.width = Math.round(w * scale * ratio);
  canvas.height = Math.round(h * scale * ratio);
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  background = null;
}

function drawImageContain(c, img, x, y, w, h, fill = 0.82) {
  const k = Math.min(w / img.naturalWidth, h / img.naturalHeight) * fill;
  const iw = img.naturalWidth * k, ih = img.naturalHeight * k;
  c.drawImage(img, x + (w - iw) / 2, y + (h - ih) / 2, iw, ih);
}

function drawBackground() {
  const map = state.header.map;
  const [w, h] = map.size;
  const ratio = window.devicePixelRatio || 1;
  // what the board shows now (the whole map, or a part of it when zoomed in), sharp; the
  // same canvas every time (following a troop draws it again on every frame)
  const bg = background || document.createElement("canvas");
  if (bg.width !== canvas.width || bg.height !== canvas.height) {
    bg.width = canvas.width; bg.height = canvas.height;
  }
  const b = bg.getContext("2d");
  b.setTransform(1, 0, 0, 1, 0, 0);
  b.fillStyle = "#0b0f15";
  b.fillRect(0, 0, bg.width, bg.height);
  const k = ratio * view.zoom;
  b.setTransform(k, 0, 0, k, -px(view.x) * k, -px(view.z) * k);
  const W = px(w), H = px(h), C = px(map.scale);

  // ground
  const terrain = image("terrain.jpg");
  if (ready(terrain)) b.drawImage(terrain, 0, 0, W, H);
  else { b.fillStyle = "#6b5a3e"; b.fillRect(0, 0, W, H); }
  b.fillStyle = "rgba(12, 14, 18, 0.12)";
  b.fillRect(0, 0, W, H);

  // bases
  const base = (area, team, sprite) => {
    if (!area || area[4] === false) return;
    const [x0, z0, x1, z1] = area.map(px);
    const t = TEAMS[team];
    b.fillStyle = `rgba(${t.rgb}, 0.16)`;
    b.fillRect(x0, z0, x1 - x0, z1 - z0);
    const img = image(sprite);
    if (ready(img)) drawImageContain(b, img, x0, z0, x1 - x0, z1 - z0);
    b.save();
    b.setLineDash([6, 4]);
    b.strokeStyle = `rgba(${t.rgb}, 0.9)`;
    b.lineWidth = 1.5;
    b.strokeRect(x0 + 0.75, z0 + 0.75, x1 - x0 - 1.5, z1 - z0 - 1.5);
    b.restore();
    const fs = clamp(C * 0.36, 8, 11), label = `${t.name.toUpperCase()} BASE`;
    b.font = `700 ${fs}px Inter, system-ui, sans-serif`;
    b.textAlign = "left";
    const tw = b.measureText(label).width;
    b.fillStyle = "rgba(10,12,16,0.75)";
    b.fillRect(x0 + 3, z0 + 3, tw + 8, fs + 5);
    b.fillStyle = t.color;
    b.fillText(label, x0 + 7, z0 + fs + 4);
  };
  base(map.allied_base, 100, "base4.png");
  base(map.axis_base, 200, "base3.png");

  // where the flag lives
  if (map.target) {
    const [tx, tz] = map.target.map(px);
    b.save();
    b.setLineDash([3, 3]);
    b.strokeStyle = "rgba(242, 184, 75, 0.85)";
    b.lineWidth = 1.5;
    b.beginPath(); b.arc(tx, tz, C * 0.9, 0, 2 * Math.PI); b.stroke();
    b.restore();
  }

  // walls, with a shadow
  const wall = image("wall2.png");
  const off = Math.max(1.5, C * 0.18);
  b.fillStyle = "rgba(0, 0, 0, 0.38)";
  map.walls.forEach((row, z) => {
    for (let x = 0; x < row.length; x++) if (row[x] === "*") b.fillRect(x * C + off, z * C + off, C, C);
  });
  map.walls.forEach((row, z) => {
    for (let x = 0; x < row.length; x++) {
      if (row[x] !== "*") continue;
      if (ready(wall)) b.drawImage(wall, x * C, z * C, C + 0.6, C + 0.6);
      else { b.fillStyle = "#4d4f55"; b.fillRect(x * C, z * C, C + 0.6, C + 0.6); }
    }
  });

  // vignette
  const g = b.createRadialGradient(W / 2, H / 2, Math.min(W, H) * 0.35, W / 2, H / 2, Math.max(W, H) * 0.75);
  g.addColorStop(0, "rgba(0,0,0,0)");
  g.addColorStop(1, "rgba(0,0,0,0.35)");
  b.fillStyle = g;
  b.fillRect(0, 0, W, H);
  background = bg;
}

// ---------------------------------------------------------------- frames

// The world at game time t: agents and packs, interpolated between two frames.
function sample(t) {
  const frames = state.frames;
  let lo = 0, hi = frames.length - 1;
  if (t <= frames[0].t) return frames[0];
  if (t >= frames[hi].t) return frames[hi];
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (frames[mid].t <= t) lo = mid; else hi = mid;
  }
  const a = frames[lo], b = frames[hi];
  const f = (t - a.t) / (b.t - a.t);
  const before = new Map(a.agents.map((x) => [x.name, x]));
  return {
    t, speed: b.speed,
    packs: b.packs.map((p) => {
      const q = a.packs.find((o) => o.id === p.id);
      return q ? { ...p, position: [lerp(q.position[0], p.position[0], f), 0, lerp(q.position[2], p.position[2], f)] } : p;
    }),
    agents: b.agents.map((x) => {
      const p = before.get(x.name);
      if (!p || x.health <= 0) return x;
      return { ...x, position: [lerp(p.position[0], x.position[0], f), 0, lerp(p.position[2], x.position[2], f)] };
    }),
  };
}

// ---------------------------------------------------------------- events and effects

// ---------------------------------------------------------------- troop speed
// A factor of the speed of the troops, set by the manager (live); a replay shows the one it had.
let troopSpeed = null;

function showTroopSpeed(factor) {
  factor = factor || 1;
  if (factor === troopSpeed) return;
  troopSpeed = factor;
  for (const b of document.querySelectorAll("#troop-speed button")) {
    b.classList.toggle("on", parseFloat(b.dataset.factor) === factor);
  }
  $("troop-speed").querySelector("span").textContent =
    factor === 1 ? "Troop speed" : `Troop speed · ${factor}×`;
}

function setupTroopSpeed() {
  const live = state.mode === "live";
  for (const b of document.querySelectorAll("#troop-speed button")) {
    b.disabled = !live;
    if (!live) continue;
    b.onclick = async () => {
      try {
        const r = await fetch("/api/speed", {
          method: "POST", headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ factor: parseFloat(b.dataset.factor) }),
        });
        const data = await r.json();
        if (r.ok) showTroopSpeed(data.factor);
      } catch (err) { /* the next frame shows the speed the manager has */ }
    };
  }
}

function processFrame(frame, withEffects) {
  const start = frame.t - frameDt();
  const byName = new Map(frame.agents.map((a) => [a.name, a]));
  const posOf = (name) => { const a = byName.get(name); return a ? [a.position[0], a.position[2]] : null; };
  let shotIndex = 0;
  for (const e of frame.events || []) {
    const who = short(e.troop);
    switch (e.kind) {
      case "shot": {
        if (!withEffects) break;
        const victim = e.victim ? short(e.victim) : null;
        const base = start + (shotIndex++ % 5) * 0.012;
        for (let k = 0; k < (e.shots || 1); k++) {
          const t0 = base + k * 0.04;
          let end = [e.target[0], e.target[2]];
          if (!victim) {  // a miss: the bullet goes past the target
            const from = posOf(who) || end;
            const ang = Math.atan2(end[1] - from[1], end[0] - from[0]) + (hash(`${who}${frame.t}${k}`) - 0.5) * 0.18;
            const dist = Math.hypot(end[0] - from[0], end[1] - from[1]) + cell() * 0.8;
            end = [from[0] + Math.cos(ang) * dist, from[1] + Math.sin(ang) * dist];
          }
          const team = state.teamOf[who];
          state.fx.push({ kind: "flash", t0, dur: 0.07, from: who });
          state.fx.push({ kind: "tracer", t0, dur: 0.13, from: who, fromPos: posOf(who), to: victim, end, team });
          state.fx.push({ kind: victim ? "hit" : "miss", t0: t0 + 0.13, dur: victim ? 0.38 : 0.3,
                          at: victim, pos: victim ? posOf(victim) || end : end, seed: hash(`${frame.t}${who}${k}`) });
        }
        break;
      }
      case "hit":
        if (e.by) state.lastHitBy[who] = short(e.by);
        if (withEffects) {
          // one number per troop while it keeps being hit
          const old = state.fx.find((f) => f.kind === "text" && f.at === who && start + 0.15 - f.t0 < 0.45);
          if (old) { old.damage += e.damage; old.text = `-${old.damage}`; }
          else state.fx.push({ kind: "text", t0: start + 0.15, dur: 0.9, at: who, pos: posOf(who),
                               damage: e.damage, text: `-${e.damage}`, color: "#ff6b5e" });
        }
        break;
      case "route":
        state.routes.set(who, e.path || []);
        break;
      case "speed":
        addFeed(frame.t, "info", `Troops walk at <b>${e.factor}×</b>`);
        break;
      case "died":
        state.routes.delete(who);
        if (withEffects) state.fx.push({ kind: "skull", t0: start + 0.15, dur: 1.5, pos: posOf(who) });
        addFeed(frame.t, "kill", killText(who));
        break;
      case "flag_taken": addFeed(frame.t, "flag", `${name(who)} <span class="ic">⚑</span> took the flag`); break;
      case "flag_dropped": addFeed(frame.t, "flag", `${name(who)} dropped the flag`); break;
      case "flag_returned": addFeed(frame.t, "flag", `${name(who)} returned the flag`); break;
      case "pack_taken":
        addFeed(frame.t, "", `${name(who)} took ${e.type === PACK_MEDIC ? "a medic" : "an ammo"} pack`);
        break;
      case "finished":
        addFeed(frame.t, "end", `🏆 ${winnerText(e.winner)} — ${escapeHtml(e.reason)}`);
        break;
    }
  }
}

function name(troop) {
  const team = state.teamOf[troop];
  return `<span class="n${team || 0}">${escapeHtml(troop)}</span>`;
}

function killText(victim) {
  const killer = state.lastHitBy[victim];
  return killer ? `${name(killer)}<span class="ic">☠</span>${name(victim)}` : `${name(victim)} died`;
}

function winnerText(team) {
  return team === null || team === undefined ? "Draw" : `${(TEAMS[team]?.name || "Team " + team).toUpperCase()} wins`;
}

function addFeed(t, cls, html) {
  state.feed.push({ t, cls, html, fresh: true });
  if (state.feed.length > 300) state.feed.splice(0, state.feed.length - 300);
  state.feedDirty = true;
}

function renderFeed() {
  if (!state.feedDirty) return;
  state.feedDirty = false;
  const items = state.feed.slice(-80).reverse();
  $("events").innerHTML = items.length
    ? items.map((e) => `<li class="${e.cls}${e.fresh ? " new" : ""}"><span class="t">${clock(e.t)}</span><span>${e.html}</span></li>`).join("")
    : '<li class="empty">Nothing yet</li>';
  for (const e of state.feed) e.fresh = false;
}

// Process the events of every frame up to the current time.
function catchUp() {
  const frames = state.frames, dt = frameDt();
  while (state.seen < frames.length && frames[state.seen].t - dt <= state.time) {
    const f = frames[state.seen];
    processFrame(f, state.time - (f.t - dt) < 0.6);  // no effects for frames long gone (seek)
    state.seen++;
  }
  state.fx = state.fx.filter((x) => state.time < x.t0 + x.dur && state.time > x.t0 - 2);
}

// ---------------------------------------------------------------- drawing

function draw(world, now) {
  showTroopSpeed(world.speed);
  const [w, h] = state.header.map.size;
  if (view.follow && state.selected) followSelected(world);
  const key = `${view.zoom},${view.x},${view.z},${canvas.width}`;
  if (!background || backgroundView !== key) { drawBackground(); backgroundView = key; }
  const ratio = window.devicePixelRatio || 1;
  ctx.setTransform(1, 0, 0, 1, 0, 0);
  ctx.drawImage(background, 0, 0);
  const k = ratio * view.zoom;
  ctx.setTransform(k, 0, 0, k, -px(view.x) * k, -px(view.z) * k);
  const show = { names: $("show-names").checked, bars: $("show-bars").checked,
                 fov: $("show-fov").checked, shots: $("show-shots").checked,
                 routes: $("show-routes").checked };
  // Zooming spreads the positions out, not the symbols: troops, packs, texts and lines
  // keep their size on the screen, so a crowd comes apart when zoomed in.
  const C = px(cell()) / view.zoom;
  const anim = Math.floor(now * 9) % 8 + 1;
  const agents = new Map(world.agents.map((a) => [a.name, a]));

  if (show.fov) drawCones(world);

  // packs and the flag
  for (const p of world.packs) {
    const [x, , z] = p.position;
    if (p.type === PACK_FLAG) continue;  // drawn over the troops, see below
    const img = image(p.type === PACK_MEDIC ? "medpack2.png" : "ammopack.png");
    const s = C * 1.05, bob = Math.sin(now * 3 + p.id) * C * 0.05;
    ctx.fillStyle = "rgba(0,0,0,0.3)";
    ctx.beginPath(); ctx.ellipse(px(x), px(z) + s * 0.35, s * 0.42, s * 0.16, 0, 0, 2 * Math.PI); ctx.fill();
    if (ready(img)) drawImageContain(ctx, img, px(x) - s / 2, px(z) - s / 2 + bob, s, s, 1);
  }

  // planned routes: every one (if asked) and the selected troop's, under the troops
  if (show.routes) {
    for (const a of world.agents) if (a.name !== state.selected) drawRoute(a, C, now, false);
  }
  const chosen = state.selected && agents.get(state.selected);
  if (chosen) drawRoute(chosen, C, now, true);

  // graves first, then the living
  const sorted = [...world.agents].sort((a, b) => (a.health > 0) - (b.health > 0));
  for (const a of sorted) drawTroop(a, C, anim, now, show);

  // the flag on the ground, over the troops that guard it
  const flag = world.packs.find((p) => p.type === PACK_FLAG);
  if (flag && !world.agents.some((a) => a.carrying && a.health > 0)) {
    drawFlag(px(flag.position[0]), px(flag.position[2]), anim, 1, now);
  }

  if (show.shots) drawEffects(agents, C);
  else drawEffects(agents, C, ["text", "skull"]);
}

// What is left of the route of troop a: from where it is now to the end of its path, or
// null if it is not walking. The world moves a troop from point to point of its path, so the
// points before the nearest one (or that one, if the troop is already past it) are done.
function routeLeft(a) {
  const path = state.routes.get(a.name);
  if (!path || !path.length || a.health <= 0) return null;
  if (!a.velocity || (!a.velocity[0] && !a.velocity[2])) return null;  // it stopped or arrived
  const x = a.position[0], z = a.position[2];
  const d = (p, q) => Math.hypot(p[0] - q[0], p[1] - q[1]);
  let k = 0, best = Infinity;
  path.forEach((p, i) => { const dist = d(p, [x, z]); if (dist < best) { best = dist; k = i; } });
  if (k + 1 < path.length && d([x, z], path[k + 1]) < d(path[k], path[k + 1])) k += 1;
  return [[x, z], ...path.slice(k)];
}

function routeLength(points) {
  let total = 0;
  for (let i = 1; i < points.length; i++) {
    total += Math.hypot(points[i][0] - points[i - 1][0], points[i][1] - points[i - 1][1]);
  }
  return total;
}

function drawRoute(a, C, now, selected) {
  const points = routeLeft(a);
  if (!points) return;
  const team = TEAMS[a.team] || TEAMS[100];
  const color = selected ? GOLD : `rgba(${team.rgb}, 0.55)`;
  ctx.save();
  ctx.lineJoin = "round"; ctx.lineCap = "round";
  ctx.beginPath();
  points.forEach(([x, z], i) => (i ? ctx.lineTo(px(x), px(z)) : ctx.moveTo(px(x), px(z))));
  if (selected) {  // a dark halo so it reads on any terrain
    ctx.strokeStyle = "rgba(0,0,0,0.45)";
    ctx.lineWidth = Math.max(4 / view.zoom, C * 0.32);
    ctx.stroke();
  }
  ctx.setLineDash(selected ? [C * 0.5, C * 0.3] : [C * 0.3, C * 0.3]);
  ctx.lineDashOffset = -now * C * (selected ? 2 : 1);  // marching towards the goal
  ctx.strokeStyle = color;
  ctx.lineWidth = selected ? Math.max(2 / view.zoom, C * 0.16) : Math.max(1 / view.zoom, C * 0.08);
  ctx.stroke();
  ctx.setLineDash([]);
  // the jump points of the path, and the goal
  ctx.fillStyle = color;
  for (const [x, z] of points.slice(1, -1)) {
    ctx.beginPath(); ctx.arc(px(x), px(z), selected ? Math.max(2.5 / view.zoom, C * 0.14) : Math.max(1.5 / view.zoom, C * 0.08), 0, 2 * Math.PI); ctx.fill();
  }
  const [gx, gz] = points[points.length - 1];
  const r = selected ? C * 0.45 : C * 0.25;
  ctx.lineWidth = (selected ? Math.max(2, C * view.zoom * 0.12) : 1) / view.zoom;
  ctx.strokeStyle = color;
  ctx.beginPath(); ctx.arc(px(gx), px(gz), r, 0, 2 * Math.PI); ctx.stroke();
  ctx.beginPath();
  ctx.moveTo(px(gx) - r * 0.6, px(gz) - r * 0.6); ctx.lineTo(px(gx) + r * 0.6, px(gz) + r * 0.6);
  ctx.moveTo(px(gx) + r * 0.6, px(gz) - r * 0.6); ctx.lineTo(px(gx) - r * 0.6, px(gz) + r * 0.6);
  ctx.stroke();
  ctx.restore();
}

function drawCones(world) {
  const r = state.header.rules || {};
  const radius = px(r.view_radius || 50), half = r.view_angle || 1;
  for (const a of world.agents) {
    if (a.health <= 0 || (!a.heading[0] && !a.heading[2])) continue;
    const team = TEAMS[a.team];
    const x = px(a.position[0]), z = px(a.position[2]);
    const ang = Math.atan2(a.heading[2], a.heading[0]);
    const g = ctx.createRadialGradient(x, z, 0, x, z, radius);
    g.addColorStop(0, `rgba(${team?.rgb || "255,255,0"}, 0.22)`);
    g.addColorStop(1, `rgba(${team?.rgb || "255,255,0"}, 0.02)`);
    ctx.fillStyle = g;
    ctx.beginPath(); ctx.moveTo(x, z); ctx.arc(x, z, radius, ang - half, ang + half); ctx.closePath(); ctx.fill();
  }
}

function drawTroop(a, C, anim, now, show) {
  const x = px(a.position[0]), z = px(a.position[2]);
  const team = TEAMS[a.team] || TEAMS[100];
  if (a.health <= 0) {
    const grave = image(`grave_${team.key}1.png`);
    ctx.globalAlpha = 0.85;
    if (ready(grave)) drawImageContain(ctx, grave, x - C * 0.6, z - C * 0.6, C * 1.2, C * 1.2, 1);
    ctx.globalAlpha = 1;
    return;
  }
  const size = C * 2.0;
  const hit = state.fx.some((f) => f.kind === "hit" && f.at === a.name && state.time >= f.t0 && state.time < f.t0 + 0.18);

  // ground ring in the team colour
  ctx.fillStyle = "rgba(0,0,0,0.32)";
  ctx.beginPath(); ctx.ellipse(x + C * 0.12, z + C * 0.18, C * 0.62, C * 0.5, 0, 0, 2 * Math.PI); ctx.fill();
  ctx.strokeStyle = hit ? "rgba(255,80,60,0.95)" : `rgba(${team.rgb}, 0.95)`;
  ctx.lineWidth = Math.max(1.5 / view.zoom, C * 0.14);
  ctx.beginPath(); ctx.arc(x, z, C * 0.62, 0, 2 * Math.PI); ctx.stroke();
  if (hit) {
    ctx.fillStyle = "rgba(255,60,40,0.35)";
    ctx.beginPath(); ctx.arc(x, z, C * 0.75, 0, 2 * Math.PI); ctx.fill();
  }
  if (state.hover === a.name || a.carrying) {
    const pulse = 0.5 + 0.5 * Math.sin(now * 6);
    ctx.strokeStyle = a.carrying ? `rgba(242,184,75,${0.5 + 0.5 * pulse})` : `rgba(255,255,255,${0.4 + 0.5 * pulse})`;
    ctx.lineWidth = 2 / view.zoom;
    ctx.beginPath(); ctx.arc(x, z, C * (0.95 + 0.12 * pulse), 0, 2 * Math.PI); ctx.stroke();
  }

  if (state.selected === a.name) {
    ctx.save();
    ctx.setLineDash([C * 0.35, C * 0.25]);
    ctx.lineDashOffset = -now * C * 1.5;
    ctx.strokeStyle = GOLD;
    ctx.lineWidth = Math.max(2 / view.zoom, C * 0.16);
    ctx.beginPath(); ctx.arc(x, z, C * 1.15, 0, 2 * Math.PI); ctx.stroke();
    ctx.restore();
  }

  // the soldier, turned to its heading
  const moving = a.velocity[0] || a.velocity[2];
  const img = image(`${CLASSES[a.type]?.[0] || "soldier"}_${team.key}${moving ? anim : 1}.png`);
  ctx.save();
  ctx.translate(x, z);
  if (a.heading[0] || a.heading[2]) ctx.rotate(Math.atan2(a.heading[2], a.heading[0]) + Math.PI / 2);
  if (ready(img)) {
    const w = size * img.naturalWidth / img.naturalHeight;
    ctx.drawImage(img, -w / 2, -size / 2, w, size);
  } else {
    ctx.fillStyle = team.color;
    ctx.beginPath(); ctx.arc(0, 0, C * 0.5, 0, 2 * Math.PI); ctx.fill();
  }
  ctx.restore();

  if (a.carrying) drawFlag(x + C * 0.55, z - C * 0.35, anim, 0.65, now);

  let top = z - C * 1.05;
  if (show.bars) {
    const bw = C * 1.7, bh = Math.max(2.5 / view.zoom, C * 0.2);
    roundRect(x - bw / 2 - 1, top - bh - 1, bw + 2, bh * 2 + 3, 2, "rgba(0,0,0,0.6)");
    roundRect(x - bw / 2, top - bh, bw * a.health / 100, bh, 1.5, healthColor(a.health));
    roundRect(x - bw / 2, top + 1, bw * a.ammo / 100, bh * 0.7, 1, "#d0d5dc");
    top -= bh + 3;
  }
  if (show.names) {
    const Z = view.zoom;
    const fs = clamp(C * Z * 0.48, 9, 12) / Z;
    ctx.font = `600 ${fs}px Inter, system-ui, sans-serif`;
    ctx.textAlign = "center";
    const tw = ctx.measureText(a.name).width;
    roundRect(x - tw / 2 - 4 / Z, top - fs - 3 / Z, tw + 8 / Z, fs + 4 / Z, 4 / Z, "rgba(10,12,16,0.72)");
    ctx.fillStyle = team.color;
    ctx.fillText(a.name, x, top - 3 / Z);
  }
}

function roundRect(x, y, w, h, r, fill) {
  if (w <= 0) return;
  ctx.fillStyle = fill;
  ctx.beginPath();
  if (ctx.roundRect) ctx.roundRect(x, y, w, h, Math.min(r, w / 2, h / 2)); else ctx.rect(x, y, w, h);
  ctx.fill();
}

function drawFlag(x, z, index, size, now) {
  const img = image(`flag_${index}.png`);
  const h = px(cell()) / view.zoom * 2.3 * size;
  const glow = ctx.createRadialGradient(x, z, 0, x, z, h * 0.7);
  glow.addColorStop(0, `rgba(242,184,75,${0.35 + 0.15 * Math.sin(now * 4)})`);
  glow.addColorStop(1, "rgba(242,184,75,0)");
  ctx.fillStyle = glow;
  ctx.beginPath(); ctx.arc(x, z, h * 0.7, 0, 2 * Math.PI); ctx.fill();
  if (ready(img)) {
    const w = h * img.naturalWidth / img.naturalHeight;
    ctx.drawImage(img, x - w * 0.2, z - h, w, h);
  } else {
    ctx.fillStyle = GOLD; ctx.fillRect(x - 2, z - h, 4, h);
  }
}

function drawEffects(agents, C, only) {
  const t = state.time;
  const where = (name, fallback) => {
    const a = name && agents.get(name);
    return a ? [a.position[0], a.position[2]] : fallback;
  };
  for (const f of state.fx) {
    if (only && !only.includes(f.kind)) continue;
    const p = (t - f.t0) / f.dur;
    if (p < 0 || p > 1) continue;
    switch (f.kind) {
      case "flash": {
        const a = agents.get(f.from);
        if (!a) break;
        const ang = Math.atan2(a.heading[2], a.heading[0]);
        const x = px(a.position[0]) + Math.cos(ang) * C * 0.95, z = px(a.position[2]) + Math.sin(ang) * C * 0.95;
        const r = C * (0.55 + 0.35 * (1 - p));
        const g = ctx.createRadialGradient(x, z, 0, x, z, r);
        g.addColorStop(0, `rgba(255,255,230,${1 - p})`);
        g.addColorStop(0.35, `rgba(255,200,80,${0.85 * (1 - p)})`);
        g.addColorStop(1, "rgba(255,140,0,0)");
        ctx.fillStyle = g;
        ctx.beginPath(); ctx.arc(x, z, r, 0, 2 * Math.PI); ctx.fill();
        break;
      }
      case "tracer": {
        const from = where(f.from, f.fromPos);
        const end = f.to ? where(f.to, f.end) : f.end;
        if (!from) break;
        const ang = Math.atan2(end[1] - from[1], end[0] - from[0]);
        const sx = px(from[0]) + Math.cos(ang) * C * 0.9, sz = px(from[1]) + Math.sin(ang) * C * 0.9;
        const ex = px(end[0]), ez = px(end[1]);
        const head = Math.min(1, p * 1.15), tail = Math.max(0, head - 0.45);
        const hx = lerp(sx, ex, head), hz = lerp(sz, ez, head);
        const tx = lerp(sx, ex, tail), tz = lerp(sz, ez, tail);
        const rgb = TEAMS[f.team]?.tracer || "255,230,150";
        const g = ctx.createLinearGradient(tx, tz, hx, hz);
        g.addColorStop(0, `rgba(${rgb},0)`);
        g.addColorStop(1, `rgba(${rgb},0.95)`);
        ctx.lineCap = "round";
        ctx.strokeStyle = g; ctx.lineWidth = Math.max(2 / view.zoom, C * 0.26);
        ctx.beginPath(); ctx.moveTo(tx, tz); ctx.lineTo(hx, hz); ctx.stroke();
        ctx.strokeStyle = "rgba(255,255,255,0.95)"; ctx.lineWidth = Math.max(1 / view.zoom, C * 0.09);
        ctx.beginPath(); ctx.moveTo(lerp(tx, hx, 0.6), lerp(tz, hz, 0.6)); ctx.lineTo(hx, hz); ctx.stroke();
        ctx.lineCap = "butt";
        break;
      }
      case "hit": {
        const pos = where(f.at, f.pos);
        if (!pos) break;
        const x = px(pos[0]), z = px(pos[1]);
        ctx.strokeStyle = `rgba(255,70,50,${0.9 * (1 - p)})`;
        ctx.lineWidth = 2 / view.zoom;
        ctx.beginPath(); ctx.arc(x, z, C * (0.4 + 0.9 * p), 0, 2 * Math.PI); ctx.stroke();
        for (let i = 0; i < 7; i++) {
          const a = (i / 7) * 2 * Math.PI + f.seed * 6;
          const d = C * (0.3 + 1.1 * p) * (0.7 + 0.3 * ((i * 37 + f.seed * 100) % 1));
          ctx.fillStyle = `rgba(${i % 2 ? "255,90,60" : "255,200,120"},${1 - p})`;
          ctx.beginPath(); ctx.arc(x + Math.cos(a) * d, z + Math.sin(a) * d, Math.max(1 / view.zoom, C * 0.12 * (1 - p)), 0, 2 * Math.PI); ctx.fill();
        }
        break;
      }
      case "miss": {
        const x = px(f.pos[0]), z = px(f.pos[1]);
        ctx.fillStyle = `rgba(220,210,190,${0.45 * (1 - p)})`;
        ctx.beginPath(); ctx.arc(x, z, C * (0.15 + 0.45 * p), 0, 2 * Math.PI); ctx.fill();
        for (let i = 0; i < 4; i++) {
          const a = f.seed * 7 + i * 1.6;
          ctx.fillStyle = `rgba(255,230,160,${1 - p})`;
          ctx.fillRect(x + Math.cos(a) * C * 0.6 * p, z + Math.sin(a) * C * 0.6 * p, 1.5, 1.5);
        }
        break;
      }
      case "text": {
        const pos = where(f.at, f.pos);
        if (!pos) break;
        const fs = clamp(C * view.zoom * 0.62, 10, 15) / view.zoom;
        ctx.font = `800 ${fs}px Inter, system-ui, sans-serif`;
        ctx.textAlign = "center";
        const x = px(pos[0]) + C * 0.7, z = px(pos[1]) - C * (1.1 + 1.4 * p);
        ctx.globalAlpha = p < 0.7 ? 1 : (1 - p) / 0.3;
        ctx.lineWidth = 3 / view.zoom; ctx.strokeStyle = "rgba(0,0,0,0.75)";
        ctx.strokeText(f.text, x, z);
        ctx.fillStyle = f.color; ctx.fillText(f.text, x, z);
        ctx.globalAlpha = 1;
        break;
      }
      case "skull": {
        if (!f.pos) break;
        const fs = clamp(C * view.zoom * 1.1, 14, 26) / view.zoom;
        ctx.font = `${fs}px system-ui, sans-serif`;
        ctx.textAlign = "center";
        ctx.globalAlpha = p < 0.6 ? 1 : (1 - p) / 0.4;
        ctx.fillStyle = "#fff";
        ctx.fillText("☠", px(f.pos[0]), px(f.pos[1]) - C * (1.2 + 1.2 * p));
        ctx.globalAlpha = 1;
        break;
      }
    }
  }
}

// ---------------------------------------------------------------- side panel and header

const rows = new Map();  // troop name -> its <li>

function buildTeams(world) {
  for (const team of [100, 200]) {
    const ul = $(`troops-${team}`);
    ul.innerHTML = "";
    for (const a of world.agents.filter((x) => x.team === team)) {
      const [cls, letter] = CLASSES[a.type] || CLASSES[0];
      const li = document.createElement("li");
      li.className = "troop";
      li.innerHTML = `<span class="icon" style="background-image:url('/assets/${cls}_${TEAMS[team].key}1.png')"><b>${letter}</b></span>
        <span class="name">${escapeHtml(a.name)}</span>
        <span class="bars"><span class="bar h"><i></i></span><span class="bar a"><i></i></span></span>`;
      li.onclick = () => selectTroop(a.name);
      li.onmouseenter = () => { state.hover = a.name; };
      li.onmouseleave = () => { state.hover = null; };
      ul.appendChild(li);
      rows.set(a.name, li);
    }
  }
}

function updatePanel(world) {
  if (rows.size !== world.agents.length) buildTeams(world);
  for (const a of world.agents) {
    const li = rows.get(a.name);
    if (!li) continue;
    li.classList.toggle("dead", a.health <= 0);
    li.classList.toggle("carrier", !!a.carrying && a.health > 0);
    li.classList.toggle("selected", state.selected === a.name);
    const [h, am] = li.querySelectorAll(".bar i");
    h.style.width = `${a.health}%`;
    h.style.background = healthColor(a.health);
    am.style.width = `${a.ammo}%`;
    li.title = `${a.name}: health ${a.health}, ammo ${a.ammo}`;
  }
  for (const team of [100, 200]) {
    const troops = world.agents.filter((a) => a.team === team);
    const alive = troops.filter((a) => a.health > 0).length;
    $(`alive-${team}`).textContent = alive;
    $(`count-${team}`).textContent = `${alive}/${troops.length}`;
    $(`pips-${team}`).innerHTML = troops.map((a) => `<i class="${a.health > 0 ? "" : "dead"}"></i>`).join("");
  }
  const flagEl = $("flag-state");
  const carrier = world.agents.find((a) => a.carrying && a.health > 0);
  const flag = world.packs.find((p) => p.type === PACK_FLAG);
  const home = state.header.map.target;
  if (carrier) {
    flagEl.textContent = `⚑ Carried by ${carrier.name}`;
    flagEl.className = "flagstate carried";
  } else if (flag && home && Math.hypot(flag.position[0] - home[0], flag.position[2] - home[1]) > 2) {
    flagEl.textContent = "⚑ Dropped";
    flagEl.className = "flagstate";
  } else {
    flagEl.textContent = flag || !home ? "⚑ At its base" : "⚑ —";
    flagEl.className = "flagstate";
  }
  const total = state.header.rules.match_time || 1;
  $("progress").style.width = `${clamp(100 * world.t / total, 0, 100)}%`;
}

function setHeader(header) {
  state.header = header;
  state.teamOf = Object.fromEntries((header.troops || []).map((t) => [t.name, t.team]));
  $("map-name").textContent = header.map_name;
  $("mode-name").textContent = header.mode.replace(/_/g, " ");
  $("match-time").textContent = clock(header.rules.match_time);
  rows.clear();
  fit();
}

function showResult(result) {
  state.result = result;
  const status = $("status");
  status.className = "status finished";
  status.textContent = "finished";
  if (!result) return;
  const banner = $("banner");
  const team = TEAMS[result.winner];
  banner.className = "banner";
  banner.innerHTML = `<div class="trophy">${team ? "🏆" : "🤝"}</div>
    <div class="who ${team ? team.key : ""}">${winnerText(result.winner)}</div>
    <small>${escapeHtml(result.reason)} · ${clock(result.time)}</small>`;
}

function showError(text) {
  $("loading").classList.add("hidden");
  const banner = $("banner");
  banner.className = "banner error";
  banner.innerHTML = `<div class="who">Cannot show the match</div><small>${escapeHtml(text)}</small>`;
}

// ---------------------------------------------------------------- the loop

let lastPanel = 0;
function tick(nowMs) {
  requestAnimationFrame(tick);
  if (!state.header || !state.frames.length) return;
  const now = nowMs / 1000;
  const last = state.frames[state.frames.length - 1];
  if (state.mode === "replay") {
    if (state.lastWall !== null && state.playing) state.time += (now - state.lastWall) * state.speed;
    if (state.time >= last.t) {
      state.time = last.t;
      if (state.playing) { setPlaying(false); if (state.result) showResult(state.result); }
    }
  } else {
    // live: one frame behind the newest, to interpolate between two frames
    state.time = clamp(last.t - frameDt() + (now - state.arrived), state.frames[0].t, last.t);
  }
  state.lastWall = now;
  catchUp();
  const world = sample(state.time);
  state.world = world;
  if (view3d.on && view3d.api) view3d.api.render(world, now); else draw(world, now);
  $("loading").classList.add("hidden");
  $("clock").textContent = clock(world.t);
  if (now - lastPanel > 0.2) {
    lastPanel = now;
    updatePanel(world);
    renderFeed();
    updateVitals(world);
    if (state.mode === "replay") {
      $("seek").value = Math.round(1000 * state.time / (last.t || 1));
      $("seek-time").textContent = `${clock(state.time)} / ${clock(last.t)}`;
    }
  }
}

// ---------------------------------------------------------------- replay

function setPlaying(playing) {
  state.playing = playing;
  $("play").classList.toggle("playing", playing);
}

function seekTo(t) {
  const end = state.frames[state.frames.length - 1].t;
  state.time = clamp(t, 0, end);
  if (state.time < end) $("banner").className = "banner hidden";
  // Start the events again from the beginning (fast, and keeps the feed right)
  state.feed = []; state.fx = []; state.seen = 0; state.lastHitBy = {}; state.feedDirty = true;
  state.routes = new Map();
}

function buildMarkers() {
  const end = state.frames[state.frames.length - 1].t || 1;
  const marks = [];
  for (const f of state.frames) {
    for (const e of f.events || []) {
      if (e.kind === "died") marks.push(`<i class="k${state.teamOf[short(e.troop)] || 0}" style="left:${100 * f.t / end}%" title="${clock(f.t)} ${escapeHtml(short(e.troop))}"></i>`);
      else if (e.kind === "flag_taken") marks.push(`<i class="flag" style="left:${100 * f.t / end}%" title="${clock(f.t)} flag taken"></i>`);
    }
  }
  $("markers").innerHTML = marks.join("");
}

async function startReplay() {
  const status = $("status");
  status.className = "status replay"; status.textContent = "loading…";
  let text;
  try {
    const response = await fetch("/api/replay");
    if (!response.ok) throw new Error(`${response.status} ${await response.text()}`);
    text = await response.text();
  } catch (err) {
    showError(`the replay could not be loaded (${err.message})`);
    return;
  }
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    const item = JSON.parse(line);
    if (item.format) setHeader(item);
    else if (item.frame) state.frames.push(item.frame);
    else if ("result" in item) state.result = item.result;
  }
  if (!state.header || !state.frames.length) { showError("the replay has no frames"); return; }
  status.textContent = "replay";
  $("controls").classList.remove("hidden");
  fit();
  buildMarkers();
  $("play").onclick = () => {
    const end = state.frames[state.frames.length - 1].t;
    if (!state.playing && state.time >= end) seekTo(0);
    if (!state.playing) $("banner").className = "banner hidden";
    setPlaying(!state.playing);
  };
  for (const b of document.querySelectorAll("#speeds button")) {
    b.onclick = () => {
      state.speed = parseFloat(b.dataset.speed);
      document.querySelectorAll("#speeds button").forEach((x) => x.classList.toggle("on", x === b));
    };
  }
  $("seek").oninput = (e) => seekTo(state.frames[state.frames.length - 1].t * e.target.value / 1000);
  document.addEventListener("keydown", (e) => {
    if (e.code === "Space") { e.preventDefault(); $("play").click(); }
    else if (e.code === "ArrowRight") seekTo(state.time + 5);
    else if (e.code === "ArrowLeft") seekTo(state.time - 5);
  });
  state.time = 0;
  setPlaying(true);
}

// ---------------------------------------------------------------- live

function startLive() {
  const status = $("status");
  const url = `${location.protocol === "https:" ? "wss" : "ws"}://${location.host}/ws`;
  const ws = new WebSocket(url);
  ws.onopen = () => {
    status.className = "status"; status.textContent = "waiting";
    $("loading").textContent = "Waiting for the match to start…";
  };
  ws.onmessage = (msg) => {
    const data = JSON.parse(msg.data);
    if (data.type === "header") setHeader(data.header);
    else if (data.type === "frame") {
      if (!state.result) { status.className = "status live"; status.textContent = "live"; }
      state.frames.push(data.frame);
      if (state.frames.length > 600) {  // keep the last minute
        state.frames.splice(0, 300);
        state.seen = Math.max(0, state.seen - 300);
      }
      state.arrived = performance.now() / 1000;
    } else if (data.type === "end") showResult(data.result);
  };
  ws.onclose = () => {
    if (state.result) return;
    status.className = "status"; status.textContent = "reconnecting…";
    setTimeout(startLive, 2000);
  };
}

// ---------------------------------------------------------------- start

async function main() {
  window.addEventListener("resize", fit);
  setupMind();
  const assets = preload();
  let mode;
  try {
    mode = (await (await fetch("/api/mode")).json()).mode;
  } catch (err) {
    showError(`the viewer server does not answer (${err.message})`);
    return;
  }
  state.mode = mode;
  setupTroopSpeed();
  await assets;  // the map is drawn once its pictures are here
  if (mode === "replay") await startReplay(); else startLive();
  requestAnimationFrame(tick);
}

// ---------------------------------------------------------------- the mind of a troop
// The manager asks the troop (XMPP) for its BDI state when the viewer asks /api/mind/<name>.
// The troop traces its reasoning only while it is being looked at.

const mind = { name: null, data: null, plans: null, trace: [], seq: 0, tab: "intentions",
               timer: null, busy: false, lastPlans: 0, error: null, beliefs: new Set() };
const TRACE_KEEP = 400;

function setupMind() {
  $("mind-close").onclick = () => selectTroop(null);
  document.addEventListener("keydown", (e) => { if (e.code === "Escape") selectTroop(null); });
  for (const b of document.querySelectorAll(".tabs button")) {
    b.onclick = () => {
      mind.tab = b.dataset.tab;
      document.querySelectorAll(".tabs button").forEach((x) => x.classList.toggle("on", x === b));
      $("mind-filter").classList.toggle("hidden", mind.tab !== "beliefs");
      renderMind();
    };
  }
  $("mind-filter").oninput = () => renderMind();
  setupZoom();
}

// ---------------------------------------------------------------- zoom and pan

function mapPoint(e) {
  const r = canvas.getBoundingClientRect();
  return [view.x + (e.clientX - r.left) / (scale * view.zoom),
          view.z + (e.clientY - r.top) / (scale * view.zoom)];
}

function clampView() {
  const [w, h] = state.header ? state.header.map.size : [0, 0];
  view.zoom = clamp(view.zoom, 1, MAX_ZOOM);
  view.x = clamp(view.x, 0, w - w / view.zoom);
  view.z = clamp(view.z, 0, h - h / view.zoom);
  $("zoom-level").textContent = view.zoom > 1.01 ? `${view.zoom.toFixed(1)}×` : "";
  $("zoom-controls").classList.toggle("zoomed", view.zoom > 1.01);
  $("zoom-follow").classList.toggle("on", view.follow);
}

// Zoom by `factor` keeping the map point under (mx, mz) where it is on the screen
function zoomAt(factor, mx, mz) {
  const old = view.zoom;
  const zoom = clamp(old * factor, 1, MAX_ZOOM);
  view.x = mx - (mx - view.x) * old / zoom;
  view.z = mz - (mz - view.z) * old / zoom;
  view.zoom = zoom;
  clampView();
}

function resetZoom() {
  view.zoom = 1; view.x = 0; view.z = 0; view.follow = false;
  clampView();
}

function followSelected(world) {
  const a = world.agents.find((x) => x.name === state.selected);
  if (!a) return;
  const [w, h] = state.header.map.size;
  const vw = w / view.zoom, vh = h / view.zoom;
  // ease towards the troop, so the camera does not jump
  view.x += (a.position[0] - vw / 2 - view.x) * 0.2;
  view.z += (a.position[2] - vh / 2 - view.z) * 0.2;
  clampView();
}

function setupZoom() {
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    const [mx, mz] = mapPoint(e);
    // a notch of the wheel is ~100 px; touchpads send small steps
    zoomAt(Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.06 : 0.002)), mx, mz);
  }, { passive: false });

  let drag = null;
  canvas.addEventListener("mousedown", (e) => {
    if (e.button !== 0) return;
    drag = { x: e.clientX, y: e.clientY, vx: view.x, vz: view.z, moved: false };
  });
  window.addEventListener("mousemove", (e) => {
    if (!drag) return;
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    drag.moved = true;
    view.follow = false;
    view.x = drag.vx - dx / (scale * view.zoom);
    view.z = drag.vz - dy / (scale * view.zoom);
    clampView();
    canvas.classList.add("grabbing");
  });
  window.addEventListener("mouseup", () => {
    if (drag && drag.moved) canvas.dataset.dragged = "1";
    drag = null;
    canvas.classList.remove("grabbing");
  });
  canvas.addEventListener("click", (e) => {
    if (canvas.dataset.dragged) { delete canvas.dataset.dragged; return; }  // the end of a drag
    const t = troopAt(e);
    if (t) selectTroop(t.name);
  });
  canvas.addEventListener("dblclick", (e) => { e.preventDefault(); resetZoom(); });
  canvas.addEventListener("mousemove", (e) => {
    if (!drag) canvas.classList.toggle("pointer", !!troopAt(e));
  });
  document.addEventListener("keydown", (e) => {
    if (e.target.tagName === "INPUT") return;
    if (e.key === "v") { toggle3d(); return; }
    if (view3d.on) {
      if (e.key === "0") view3d.api?.resetCamera();
      else if (e.key === "f" && state.selected) view3d.api && (view.follow = !view.follow);
      return;
    }
    const [w, h] = state.header ? state.header.map.size : [0, 0];
    const cx = view.x + w / view.zoom / 2, cz = view.z + h / view.zoom / 2;
    if (e.key === "+" || e.key === "=") zoomAt(1.25, cx, cz);
    else if (e.key === "-") zoomAt(0.8, cx, cz);
    else if (e.key === "0") resetZoom();
    else if (e.key === "f" && state.selected) { view.follow = !view.follow; clampView(); }
  });
  $("zoom-in").onclick = () => { const [w, h] = state.header.map.size; zoomAt(1.5, view.x + w / view.zoom / 2, view.z + h / view.zoom / 2); };
  $("zoom-out").onclick = () => { const [w, h] = state.header.map.size; zoomAt(1 / 1.5, view.x + w / view.zoom / 2, view.z + h / view.zoom / 2); };
  $("zoom-reset").onclick = () => (view3d.on ? view3d.api?.resetCamera() : resetZoom());
  $("view-3d").onclick = toggle3d;
  $("quality-3d").onclick = () => {
    if (!view3d.api) return;
    view3d.api.setQuality(view3d.api.quality() === "high" ? "low" : "high");
    showQuality();
  };
  $("zoom-follow").onclick = () => {
    if (!state.selected) return;
    if (view3d.on) { view.follow = !view.follow; return; }
    view.follow = !view.follow;
    if (view.follow && view.zoom < 2) view.zoom = 3;
    clampView();
  };
  clampView();
}

function showQuality() {
  const high = view3d.api && view3d.api.quality() === "high";
  $("quality-3d").textContent = high ? "HQ" : "LQ";
  $("quality-3d").classList.toggle("on", !!high);
}

// Switch between the 2D map and the 3D view; the first time, load three.js and build the scene.
async function toggle3d() {
  if (!state.header || view3d.loading) return;
  const on = !view3d.on;
  if (on && !view3d.api) {
    $("view-3d").classList.add("busy");
    view3d.loading = import("/static/viewer3d.js")
      .then((m) => m.create({ state, view, TEAMS, CLASSES, PACK_MEDIC, PACK_FLAG, routeLeft, selectTroop, short, $,
                              container: $("board3d") }))
      .catch((err) => {
        console.error(err);
        addFeed(state.time, "info", "The 3D view could not start: it needs WebGL and internet access (three.js comes from a CDN)");
        state.feedDirty = true;
        return null;
      });
    view3d.api = await view3d.loading;
    view3d.loading = null;
    $("view-3d").classList.remove("busy");
    if (!view3d.api) return;
    showQuality();
  }
  view3d.on = on;
  $("board3d").classList.toggle("hidden", !on);
  canvas.classList.toggle("hidden", on);
  $("zoom-controls").classList.toggle("is3d", on);
  $("view-3d").textContent = on ? "2D" : "3D";
  $("hint").textContent = on
    ? "Click a troop to see its mind · drag: rotate · right drag: move · wheel: zoom · double click: follow"
    : "Click a troop to see its mind · wheel: zoom · drag: move";
  if (on) view3d.api.resize(); else { background = null; fit(); }
}

function troopAt(e) {
  if (!state.world) return null;
  const [x, z] = mapPoint(e);
  let best = null, bestD = cell() * 1.3 / view.zoom;
  for (const a of state.world.agents) {
    const d = Math.hypot(a.position[0] - x, a.position[2] - z) - (a.health > 0 ? 0.5 : 0);
    if (d < bestD) { best = a; bestD = d; }
  }
  return best;
}

function selectTroop(name) {
  if (name === state.selected) name = null;
  state.selected = name;
  clearTimeout(mind.timer);
  Object.assign(mind, { name, data: null, plans: null, trace: [], seq: 0, error: null, lastPlans: 0, beliefs: new Set() });
  $("mind").classList.toggle("hidden", !name);
  $("overview").classList.toggle("hidden", !!name);
  $("hint").classList.toggle("hidden", !!name);
  if (!name) return;
  const team = TEAMS[state.teamOf[name]] || TEAMS[100];
  const troop = (state.header.troops || []).find((t) => t.name === name) || {};
  const [cls, letter] = CLASSES[troop.type] || CLASSES[0];
  $("mind").className = `mind ${team.key}`;
  $("mind-icon").style.backgroundImage = `url('/assets/${cls}_${team.key}1.png')`;
  $("mind-icon").innerHTML = `<b>${letter}</b>`;
  $("mind-name").textContent = name;
  $("mind-sub").textContent = `${team.name} · ${cls === "fieldops" ? "field ops" : cls}`;
  if (state.world) updateVitals(state.world);
  renderMind();
  if (state.mode === "live") pollMind();
}

function updateVitals(world) {
  if (!mind.name) return;
  const a = world.agents.find((x) => x.name === mind.name);
  if (!a) return;
  $("mind-health").style.width = `${a.health}%`;
  $("mind-health").style.background = healthColor(a.health);
  $("mind-health-n").textContent = a.health;
  $("mind-ammo").style.width = `${a.ammo}%`;
  $("mind-ammo-n").textContent = a.ammo;
  const route = routeLeft(a);
  $("mind-route").innerHTML = a.health <= 0 ? ""
    : route ? `Walking to <b>(${Math.round(route[route.length - 1][0])}, ${Math.round(route[route.length - 1][1])})</b> · ${Math.round(routeLength(route))} units left · ${route.length - 2} turns`
    : "Standing still";
  const st = $("mind-state");
  if (a.health <= 0) { st.textContent = "dead"; st.className = "mstate dead"; }
  else if (state.mode !== "live") { st.textContent = "replay"; st.className = "mstate"; }
  else if (mind.data && mind.data.enabled) { st.textContent = "thinking"; st.className = "mstate thinking"; }
  else { st.textContent = mind.error ? "no answer" : "…"; st.className = "mstate"; }
}

async function pollMind() {
  const name = mind.name;
  if (!name || mind.busy) return;
  mind.busy = true;
  const wantPlans = !mind.plans || performance.now() - mind.lastPlans > 3000;
  try {
    const r = await fetch(`/api/mind/${encodeURIComponent(name)}?since=${mind.seq}&plans=${wantPlans ? 1 : 0}`);
    const data = await r.json();
    if (name !== mind.name) return;  // another troop was chosen meanwhile
    if (!r.ok) {
      mind.error = data.error || `error ${r.status}`;
    } else {
      mind.error = null;
      if (data.seq < mind.seq) mind.trace = [];  // the troop started again
      const fresh = data.trace || [];
      for (const e of fresh) e.fresh = true;
      mind.trace.push(...fresh);
      if (mind.trace.length > TRACE_KEEP) mind.trace.splice(0, mind.trace.length - TRACE_KEEP);
      mind.seq = data.seq;
      if (data.plans) { mind.plans = data.plans; mind.lastPlans = performance.now(); }
      mind.data = data;
    }
  } catch (err) {
    mind.error = "the viewer server does not answer";
  } finally {
    mind.busy = false;
  }
  renderMind();
  if (state.world) updateVitals(state.world);
  const stop = mind.data && (mind.data.stale || mind.data.alive === false);
  if (mind.name === name && !stop) mind.timer = setTimeout(pollMind, 500);
}

function tabCounts() {
  const d = mind.data;
  const counts = {
    intentions: d ? d.intentions.length : 0,
    beliefs: d ? d.beliefs.length : 0,
    plans: mind.plans ? mind.plans.length : 0,
    trace: mind.trace.length,
  };
  for (const b of document.querySelectorAll(".tabs button")) {
    const label = { intentions: "Intentions", beliefs: "Beliefs", plans: "Plans", trace: "Reasoning" }[b.dataset.tab];
    b.innerHTML = `${label}<span class="n">${counts[b.dataset.tab] || ""}</span>`;
  }
}

function renderMind() {
  const box = $("mind-content");
  tabCounts();
  if (state.mode !== "live") {
    box.innerHTML = `<div class="note">The reasoning of a troop is shown during live matches: the replay keeps what happened on the battlefield, not what the troops thought.</div>`;
    return;
  }
  if (!mind.data) {
    box.innerHTML = `<div class="note">${mind.error ? escapeHtml(mind.error) : "Asking the troop…"}</div>`;
    return;
  }
  const note = mind.data.stale
    ? `<div class="note">${mind.data.alive === false ? "This troop is dead: this is the last thing it thought." : "The troop does not answer: this is the last thing it told."}</div>`
    : "";
  const html = { intentions: intentionsHtml, beliefs: beliefsHtml, plans: plansHtml, trace: traceHtml }[mind.tab]();
  const keep = box.scrollTop;
  box.innerHTML = note + html;
  box.scrollTop = mind.tab === "trace" ? 0 : keep;
  for (const e of mind.trace) e.fresh = false;
}

function intentionsHtml() {
  const stacks = mind.data.intentions || [];
  if (!stacks.length) {
    const recent = mind.trace.filter((e) => e.kind === "plan.selected").slice(-6).reverse();
    const last = recent.length
      ? `<h2 style="margin-top:6px"><span>Latest decisions</span></h2><ol class="trace">${recent.map((e) => {
          const [cls, icon, text] = traceLine(e);
          return `<li class="${cls}"><span class="t">${clock(e.t)}</span><span class="k">${icon}</span><span class="x">${text}</span></li>`;
        }).join("")}</ol>`
      : "";
    return `<div class="note">Nothing running right now: plans run in a moment, and the troop waits for the next event (a perception, a message, a goal).</div>${last}`;
  }
  return stacks.map((stack) => `<div class="stack">${[...stack.frames].reverse().map((f) => {
    const plan = f.plan ? `plan #${f.plan.id ?? "?"}${f.plan.label ? " " + escapeHtml(f.plan.label) : ""}` : "";
    const where = f.line ? `${escapeHtml(mind.data.asl)}:${f.line}` : "";
    const wait = f.waiting ? `<div class="wait">⏳ waiting${f.waiting.event ? " for " + escapeHtml(f.waiting.event) : ""}${f.waiting.seconds ? ` (${f.waiting.seconds.toFixed(1)} s)` : ""}</div>` : "";
    return `<div class="frame"><div class="goal mono">${escapeHtml(tidy(f.event || f.goal || "?"))}</div>
      <div class="meta">${[plan, where].filter(Boolean).join(" · ")}</div>
      ${f.code ? `<code>${escapeHtml(tidy(f.code))}</code>` : ""}${wait}</div>`;
  }).join("")}</div>`).join("");
}

function beliefsHtml() {
  const filter = $("mind-filter").value.trim().toLowerCase();
  const list = (mind.data.beliefs || []).filter((b) => !filter || b.text.toLowerCase().includes(filter));
  const seen = mind.beliefs, now = new Set(list.map((b) => b.text));
  const out = list.map((b) => {
    const src = b.source === "percept" ? "percept" : b.source === "self" ? "self" : "other";
    const label = src === "other" ? short(b.source) : src;
    const fresh = seen.size && !seen.has(b.text) ? " fresh" : "";
    return `<li class="${fresh}"><span class="mono">${escapeHtml(b.text)}</span><span class="src ${src}" title="source: ${escapeHtml(b.source)}">${escapeHtml(label)}</span></li>`;
  }).join("");
  mind.beliefs = now;
  return list.length ? `<ul class="beliefs">${out}</ul>` : `<div class="note">No beliefs${filter ? " match" : ""}.</div>`;
}

function plansHtml() {
  if (!mind.plans) return `<div class="note">Asking the troop…</div>`;
  const active = new Set((mind.data.intentions || []).flatMap((s) => s.frames.map((f) => f.plan?.id)));
  const open = new Set([...document.querySelectorAll("details.plan[open]")].map((d) => d.dataset.id));
  return mind.plans.map((p) => `<details class="plan${active.has(p.id) ? " active" : ""}" data-id="${p.id}"${open.has(String(p.id)) ? " open" : ""}>
      <summary><span class="mono">${escapeHtml(p.event)}${p.context && p.context !== "true" ? ` : ${escapeHtml(p.context)}` : ""}</span>
      ${p.uses ? `<span class="uses hot" title="times chosen since you are watching this troop">×${p.uses}</span>` : ""}</summary>
      ${p.source ? `<pre>${escapeHtml(p.source)}</pre>` : ""}</details>`).join("");
}

function traceHtml() {
  if (!mind.trace.length) {
    return `<div class="note">Nothing yet. The troop records its reasoning while you look at it: plans it chooses, goals, actions and the beliefs its program adds or removes.</div>`;
  }
  const items = [...mind.trace].reverse().map((e) => {
    const [cls, icon, text] = traceLine(e);
    return `<li class="${cls}${e.fresh ? " new" : ""}"><span class="t">${clock(e.t)}</span><span class="k">${icon}</span><span class="x">${text}</span></li>`;
  });
  return `<ol class="trace">${items.join("")}</ol>`;
}

// Unbound variables of the runtime (_X_1bd_7f9a77270460) read better as "_"
const tidy = (text) => String(text ?? "").replace(/_X_[0-9a-f]+_[0-9a-f]+/g, "_");

function traceLine(e) {
  const m = (text) => `<span class="mono">${escapeHtml(tidy(text))}</span>`;
  const at = e.line ? ` <span class="t">${escapeHtml(mind.data?.asl || "")}:${e.line}</span>` : "";
  switch (e.kind) {
    case "plan.selected":
      return ["plan", "▶", `${m(e.event)} → plan #${e.plan?.id ?? "?"}${e.context && e.context !== "true" ? ` <span class="t">when ${escapeHtml(e.context)}</span>` : ""}`];
    case "goal": return ["goal", "◎", `goal ${m(e.event)}${at}`];
    case "goal.failed": return ["fail", "✖", `${m(e.event)} failed: ${escapeHtml(e.error)}${at}`];
    case "intention.finished": return ["done", "✓", `finished ${m(e.event)}`];
    case "intention.failed": return ["fail", "✖", `${m(e.event)} failed: ${escapeHtml(e.error)}${at}`];
    case "action":
      if (e.action === ".print") return ["action", "💬", m(e.text)];
      return ["action", "⚙", `${m(`${e.action}(${(e.args || []).join(", ")})`)}${at}`];
    case "belief.added": return ["belief", "+", `${m(e.belief)}${at}`];
    case "belief.removed": return ["belief", "−", `${m(e.belief)}${at}`];
    default: return ["", "·", m(e.kind)];
  }
}

main();
