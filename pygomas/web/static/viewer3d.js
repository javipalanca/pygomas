// pyGOMAS 3D view: the same match as the 2D board (state.world, state.fx, state.routes),
// drawn with three.js. viewer.js loads this module the first time the user switches to 3D.
//
// Units: one scene unit is one map unit; a cell of the map (a wall block) is `U` units.
// The troops face +X in their own space; their heading turns them around Y.
//
// Models: if /models/manifest.json (pygomas manager --models DIR) or /assets/models/manifest.json
// exists, troops and packs are loaded from glTF (.glb) files
// (see "The 3D view" in docs/usage.rst); otherwise they are built here from simple shapes.

import * as THREE from "three";
import { OrbitControls } from "three/addons/controls/OrbitControls.js";
import { CSS2DRenderer, CSS2DObject } from "three/addons/renderers/CSS2DRenderer.js";
import { Sky } from "three/addons/objects/Sky.js";
import { EffectComposer } from "three/addons/postprocessing/EffectComposer.js";
import { RenderPass } from "three/addons/postprocessing/RenderPass.js";
import { GTAOPass } from "three/addons/postprocessing/GTAOPass.js";
import { UnrealBloomPass } from "three/addons/postprocessing/UnrealBloomPass.js";
import { OutputPass } from "three/addons/postprocessing/OutputPass.js";
import { mergeGeometries } from "three/addons/utils/BufferGeometryUtils.js";
import { RoundedBoxGeometry } from "three/addons/geometries/RoundedBoxGeometry.js";
import { Line2 } from "three/addons/lines/Line2.js";
import { LineMaterial } from "three/addons/lines/LineMaterial.js";
import { LineGeometry } from "three/addons/lines/LineGeometry.js";
import { GLTFLoader } from "three/addons/loaders/GLTFLoader.js";
import * as SkeletonUtils from "three/addons/utils/SkeletonUtils.js";

const UNIFORM = { 100: 0x6a3a2e, 200: 0x37475c };  // battle dress of each team
const ACCENT = { 100: 0xff5a46, 200: 0x4f8ff7 };   // the glowing armband: who is who at a glance
const TRACER = { 100: [8, 4.2, 1.6], 200: [2.2, 4.2, 9] };  // HDR colours, the bloom makes them glow
const LIGHTS = 6;  // muzzle flash lights (a fixed number: adding lights recompiles every shader)

// ---------------------------------------------------------------- small helpers

function rng(seed) {  // deterministic random numbers, so the scenery is the same every time
  let s = seed >>> 0 || 1;
  return () => ((s = (s * 1664525 + 1013904223) >>> 0) / 4294967296);
}

function canvasTexture(size, paint, { repeat = 1, srgb = true } = {}) {
  const c = document.createElement("canvas");
  c.width = c.height = size;
  paint(c.getContext("2d"), size);
  const t = new THREE.CanvasTexture(c);
  t.wrapS = t.wrapT = THREE.RepeatWrapping;
  t.repeat.set(repeat, repeat);
  t.anisotropy = 8;
  if (srgb) t.colorSpace = THREE.SRGBColorSpace;
  return t;
}

function noise(ctx, size, count, rand, colors, rmin, rmax) {
  for (let i = 0; i < count; i++) {
    ctx.fillStyle = colors[Math.floor(rand() * colors.length)];
    const r = rmin + rand() * (rmax - rmin);
    ctx.beginPath(); ctx.arc(rand() * size, rand() * size, r, 0, 2 * Math.PI); ctx.fill();
  }
}

function glowTexture() {
  return canvasTexture(64, (c, s) => {
    const g = c.createRadialGradient(s / 2, s / 2, 0, s / 2, s / 2, s / 2);
    g.addColorStop(0, "rgba(255,255,255,1)");
    g.addColorStop(0.25, "rgba(255,255,255,0.7)");
    g.addColorStop(1, "rgba(255,255,255,0)");
    c.fillStyle = g; c.fillRect(0, 0, s, s);
  });
}

function smokeTexture() {
  return canvasTexture(128, (c, s) => {
    const rand = rng(7);
    for (let i = 0; i < 40; i++) {
      const x = s / 2 + (rand() - 0.5) * s * 0.4, y = s / 2 + (rand() - 0.5) * s * 0.4, r = s * (0.12 + rand() * 0.2);
      const g = c.createRadialGradient(x, y, 0, x, y, r);
      g.addColorStop(0, "rgba(255,255,255,0.18)");
      g.addColorStop(1, "rgba(255,255,255,0)");
      c.fillStyle = g; c.fillRect(0, 0, s, s);
    }
  });
}

// geometry painted with one colour (vertex colours), so a whole soldier is one draw call
function painted(geometry, color, matrix) {
  const g = geometry.index ? geometry.toNonIndexed() : geometry;
  if (matrix) g.applyMatrix4(matrix);
  const c = new THREE.Color(color);
  const n = g.attributes.position.count;
  const colors = new Float32Array(n * 3);
  for (let i = 0; i < n; i++) colors.set([c.r, c.g, c.b], i * 3);
  g.setAttribute("color", new THREE.BufferAttribute(colors, 3));
  for (const name of Object.keys(g.attributes)) {
    if (!["position", "normal", "color", "uv"].includes(name)) g.deleteAttribute(name);
  }
  if (!g.attributes.uv) g.setAttribute("uv", new THREE.BufferAttribute(new Float32Array(n * 2), 2));
  return g;
}

const M = (x = 0, y = 0, z = 0, rx = 0, ry = 0, rz = 0, s = 1) =>
  new THREE.Matrix4().compose(new THREE.Vector3(x, y, z),
    new THREE.Quaternion().setFromEuler(new THREE.Euler(rx, ry, rz)), new THREE.Vector3(s, s, s));

// ---------------------------------------------------------------- the procedural soldier
// Sizes in cells (a soldier is ~0.9 cells high); every part is scaled by U later.

function soldierParts(team, cls) {
  const uniform = new THREE.Color(UNIFORM[team] || 0x666666);
  const dark = uniform.clone().multiplyScalar(0.55);
  const vest = new THREE.Color(0x3b3a2c).lerp(uniform, 0.25);
  const skin = 0xc69c7d, boot = 0x1d1a17, metal = 0x23262a, wood = 0x4a3524;
  const accent = ACCENT[team] || 0xffffff;

  const body = [];
  // torso, vest and belt
  body.push(painted(new RoundedBoxGeometry(0.17, 0.3, 0.27, 2, 0.04), uniform, M(0, 0.62, 0)));
  body.push(painted(new RoundedBoxGeometry(0.2, 0.2, 0.29, 2, 0.04), vest, M(0.005, 0.64, 0)));
  body.push(painted(new THREE.BoxGeometry(0.19, 0.04, 0.28), boot, M(0, 0.48, 0)));
  body.push(painted(new THREE.CylinderGeometry(0.045, 0.05, 0.06, 10), skin, M(0, 0.8, 0)));
  // head and helmet
  body.push(painted(new THREE.SphereGeometry(0.06, 16, 12), skin, M(0.005, 0.855, 0)));
  body.push(painted(new THREE.SphereGeometry(0.085, 18, 10, 0, Math.PI * 2, 0, Math.PI / 2), dark, M(-0.004, 0.875, 0)));
  body.push(painted(new THREE.CylinderGeometry(0.092, 0.092, 0.012, 18), dark, M(-0.004, 0.875, 0)));
  // the glowing armband
  body.push(painted(new THREE.CylinderGeometry(0.04, 0.04, 0.045, 10), accent, M(0, 0.69, 0.155, Math.PI / 2, 0, 0)));
  if (cls === "medic") {  // a white helmet band with a red cross, and a medic bag
    body.push(painted(new THREE.CylinderGeometry(0.087, 0.087, 0.028, 18), 0xf2f2f2, M(-0.004, 0.9, 0)));
    body.push(painted(new THREE.BoxGeometry(0.012, 0.05, 0.016), 0xd42020, M(0.087, 0.9, 0)));
    body.push(painted(new THREE.BoxGeometry(0.012, 0.016, 0.05), 0xd42020, M(0.087, 0.9, 0)));
    body.push(painted(new RoundedBoxGeometry(0.1, 0.16, 0.2, 2, 0.03), 0xe9e6de, M(-0.13, 0.64, 0)));
    body.push(painted(new THREE.BoxGeometry(0.01, 0.07, 0.022), 0xd42020, M(-0.181, 0.66, 0)));
    body.push(painted(new THREE.BoxGeometry(0.01, 0.022, 0.07), 0xd42020, M(-0.181, 0.66, 0)));
  } else if (cls === "fieldops") {  // a big pack of ammunition and a radio aerial
    body.push(painted(new RoundedBoxGeometry(0.13, 0.22, 0.22, 2, 0.03), 0x4b4f2e, M(-0.14, 0.66, 0)));
    body.push(painted(new THREE.BoxGeometry(0.05, 0.08, 0.2), 0xb49a3a, M(-0.17, 0.56, 0)));
    body.push(painted(new THREE.CylinderGeometry(0.004, 0.004, 0.32, 4), metal, M(-0.17, 0.9, 0.07)));
  } else {
    body.push(painted(new RoundedBoxGeometry(0.09, 0.15, 0.18, 2, 0.03), 0x3f3d2b, M(-0.12, 0.64, 0)));
  }

  // one leg (the hip is the pivot), used for both
  const leg = mergeGeometries([
    painted(new THREE.CapsuleGeometry(0.048, 0.2, 4, 10), dark, M(0, -0.15, 0)),
    painted(new RoundedBoxGeometry(0.13, 0.06, 0.08, 2, 0.02), boot, M(0.025, -0.43, 0)),
  ]);

  // arms and rifle (the shoulders are the pivot)
  const arms = mergeGeometries([
    painted(new THREE.CapsuleGeometry(0.038, 0.16, 4, 8), uniform, M(0.08, -0.06, 0.15, 0, 0, -1.2)),
    painted(new THREE.CapsuleGeometry(0.036, 0.16, 4, 8), uniform, M(0.12, -0.06, -0.1, 0.5, 0, -1.25)),
    painted(new THREE.SphereGeometry(0.03, 8, 6), skin, M(0.2, -0.03, 0.06)),
    painted(new THREE.BoxGeometry(0.42, 0.035, 0.03), metal, M(0.22, -0.01, 0.03)),
    painted(new THREE.BoxGeometry(0.14, 0.06, 0.034), wood, M(0.02, -0.03, 0.03, 0, 0, -0.15)),
    painted(new THREE.BoxGeometry(0.05, 0.07, 0.025), metal, M(0.18, -0.06, 0.03, 0, 0, 0.3)),
    painted(new THREE.CylinderGeometry(0.008, 0.008, 0.16, 6), metal, M(0.48, 0, 0.03, 0, 0, Math.PI / 2)),
  ]);
  return { body: mergeGeometries(body), leg, arms };
}

// ---------------------------------------------------------------- the view

export function create(ctx) {
  const { state, view, TEAMS, CLASSES, PACK_MEDIC, PACK_FLAG, routeLeft, selectTroop, short } = ctx;
  const header = state.header;
  const map = header.map;
  const U = map.scale;
  const [W, H] = map.size;
  const SIZE = Math.max(W, H);
  const center = new THREE.Vector3(W / 2, 0, H / 2);

  const container = ctx.container;
  const settings = { quality: localStorage.getItem("pygomas3d.quality") || "high" };

  // ---- renderer, scene, camera
  const renderer = new THREE.WebGLRenderer({ antialias: false, powerPreference: "high-performance" });
  renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, 2));
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  renderer.toneMappingExposure = 0.82;
  renderer.outputColorSpace = THREE.SRGBColorSpace;
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  container.appendChild(renderer.domElement);

  const labels = new CSS2DRenderer();
  labels.domElement.className = "labels3d";
  container.appendChild(labels.domElement);

  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(42, 1, U * 0.2, SIZE * 12);
  const home = { target: center.clone(), position: new THREE.Vector3(W * 0.5, SIZE * 0.95, H * 0.5 + SIZE * 0.95) };
  camera.position.copy(home.position);

  const controls = new OrbitControls(camera, renderer.domElement);
  controls.target.copy(home.target);
  controls.enableDamping = true;
  controls.dampingFactor = 0.08;
  controls.maxPolarAngle = Math.PI * 0.44;
  controls.minDistance = U * 1.5;
  controls.maxDistance = SIZE * 2.2;
  controls.screenSpacePanning = false;
  controls.update();

  // ---- sky, sun and haze: late afternoon light
  const sky = new Sky();
  sky.scale.setScalar(SIZE * 10);
  const su = sky.material.uniforms;
  su.turbidity.value = 3.2; su.rayleigh.value = 1.9; su.mieCoefficient.value = 0.0025; su.mieDirectionalG.value = 0.82;
  const sunDir = new THREE.Vector3().setFromSphericalCoords(1, THREE.MathUtils.degToRad(90 - 30), THREE.MathUtils.degToRad(30));  // behind the first view: lit faces, shadows away from you
  su.sunPosition.value.copy(sunDir);
  scene.add(sky);

  const pmrem = new THREE.PMREMGenerator(renderer);
  const skyScene = new THREE.Scene();
  const skyCopy = new Sky(); skyCopy.scale.setScalar(1000);
  skyCopy.material.uniforms.sunPosition.value.copy(sunDir);
  for (const k of ["turbidity", "rayleigh", "mieCoefficient", "mieDirectionalG"]) skyCopy.material.uniforms[k].value = su[k].value;
  skyScene.add(skyCopy);
  scene.environment = pmrem.fromScene(skyScene, 0.02).texture;
  scene.environmentIntensity = 0.4;
  scene.fog = new THREE.FogExp2(0x9fb2c4, 0.45 / (SIZE * 2.2));

  const sun = new THREE.DirectionalLight(0xffe2bf, 2.7);
  sun.position.copy(center).addScaledVector(sunDir, SIZE * 1.2);
  sun.target.position.copy(center);
  sun.castShadow = true;
  const sc = sun.shadow.camera, half = SIZE * 0.62;
  sc.left = -half; sc.right = half; sc.top = half; sc.bottom = -half; sc.near = SIZE * 0.2; sc.far = SIZE * 2.6;
  sun.shadow.bias = -0.0004;
  sun.shadow.normalBias = U * 0.04;
  sun.shadow.radius = 3;
  sc.updateProjectionMatrix();
  scene.add(sun, sun.target);
  scene.add(new THREE.HemisphereLight(0xbfd4ff, 0x5a4a32, 0.35));

  const tex = new THREE.TextureLoader();
  const load = (name, repeat) => {
    const t = tex.load("/assets/" + name);
    t.wrapS = t.wrapT = THREE.RepeatWrapping; t.repeat.set(repeat, repeat);
    t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = renderer.capabilities.getMaxAnisotropy();
    return t;
  };

  // ---- the ground: the map texture, a soft dirt shading baked from the walls, and the land around
  const wallAt = (cx, cz) => (map.walls[cz] || "")[cx] === "*";
  const rows = map.walls.length, cols = rows ? map.walls[0].length : 0;

  const ao = canvasTexture(512, (c, s) => {
    c.fillStyle = "#fff"; c.fillRect(0, 0, s, s);
    c.filter = `blur(${Math.max(2, s / cols * 0.45)}px)`;
    c.fillStyle = "#555";
    for (let z = 0; z < rows; z++) for (let x = 0; x < cols; x++) {
      if (wallAt(x, z)) c.fillRect((x - 0.15) * s / cols, (z - 0.15) * s / rows, s / cols * 1.3, s / rows * 1.3);
    }
  }, { srgb: false });
  ao.wrapS = ao.wrapT = THREE.ClampToEdgeWrapping;

  const detail = canvasTexture(512, (c, s) => {
    const rand = rng(11);
    c.fillStyle = "#808080"; c.fillRect(0, 0, s, s);
    noise(c, s, 5000, rand, ["#6c6c6c", "#949494", "#7a7a7a", "#8c8c8c"], 1, 4);
  }, { srgb: false, repeat: SIZE / (U * 3) });

  const groundMat = new THREE.MeshStandardMaterial({
    map: load("terrain.jpg", SIZE / (U * 6)), roughness: 0.96, metalness: 0,
    aoMap: ao, aoMapIntensity: 1, bumpMap: detail, bumpScale: 1.2, color: 0xd7d2c4,
  });
  groundMat.map.offset.set(0, 0);
  // the map ground, with the baked shading over exactly the map
  const ground = new THREE.Mesh(new THREE.PlaneGeometry(W, H), groundMat);
  ground.rotation.x = -Math.PI / 2; ground.position.set(W / 2, 0, H / 2);
  ground.receiveShadow = true;
  scene.add(ground);
  // the land around the map, darker grass that fades into the haze
  const outerMat = groundMat.clone();
  outerMat.aoMap = null;
  outerMat.color = new THREE.Color(0x8e9672);
  outerMat.polygonOffset = true; outerMat.polygonOffsetFactor = 2; outerMat.polygonOffsetUnits = 2;
  const outer = new THREE.Mesh(new THREE.PlaneGeometry(SIZE * 12, SIZE * 12), outerMat);
  outer.geometry.attributes.uv.array.forEach((v, i, a) => { a[i] = v * 12; });
  outer.rotation.x = -Math.PI / 2; outer.position.set(W / 2, -0.3, H / 2);
  outer.receiveShadow = true;
  scene.add(outer);

  // ---- walls: concrete blocks, one geometry for all
  const concrete = canvasTexture(256, (c, s) => {
    const rand = rng(3);
    c.fillStyle = "#77716a"; c.fillRect(0, 0, s, s);
    noise(c, s, 2600, rand, ["#6f6961", "#7f786f", "#655f58", "#878077"], 0.6, 2.4);
    c.strokeStyle = "rgba(60,55,50,0.55)"; c.lineWidth = 2;
    c.strokeRect(1, 1, s - 2, s - 2);
    c.beginPath(); c.moveTo(0, s * 0.5); c.lineTo(s, s * 0.5); c.stroke();
    const g = c.createLinearGradient(0, s, 0, s * 0.55);  // grime near the ground
    g.addColorStop(0, "rgba(70,60,45,0.55)"); g.addColorStop(1, "rgba(70,60,45,0)");
    c.fillStyle = g; c.fillRect(0, s * 0.5, s, s * 0.5);
    for (let i = 0; i < 9; i++) {  // rain streaks
      const x = rand() * s;
      const st = c.createLinearGradient(0, 0, 0, s * (0.3 + rand() * 0.5));
      st.addColorStop(0, "rgba(60,55,48,0.35)"); st.addColorStop(1, "rgba(60,55,48,0)");
      c.fillStyle = st; c.fillRect(x, 0, 2 + rand() * 5, s);
    }
  });
  const WALL_H = U * 1.7;
  const wallParts = [], capParts = [];
  for (let z = 0; z < rows; z++) {
    let x = 0;
    while (x < cols) {
      if (!wallAt(x, z)) { x++; continue; }
      let end = x;
      while (end + 1 < cols && wallAt(end + 1, z)) end++;
      for (let k = x; k <= end; k++) {  // a block per cell: the texture fits each face
        const box = new THREE.BoxGeometry(U, WALL_H, U);
        box.translate((k + 0.5) * U, WALL_H / 2, (z + 0.5) * U);
        wallParts.push(box);
      }
      const len = (end - x + 1) * U;
      const cap = new THREE.BoxGeometry(len + U * 0.08, U * 0.1, U * 1.08);
      cap.translate(x * U + len / 2, WALL_H + U * 0.05, (z + 0.5) * U);
      capParts.push(cap);
      x = end + 1;
    }
  }
  if (wallParts.length) {
    const walls = new THREE.Mesh(mergeGeometries(wallParts),
      new THREE.MeshStandardMaterial({ map: concrete, roughness: 0.92, metalness: 0, bumpMap: detail, bumpScale: 0.8 }));
    walls.castShadow = walls.receiveShadow = true;
    scene.add(walls);
    const caps = new THREE.Mesh(mergeGeometries(capParts), new THREE.MeshStandardMaterial({ color: 0x7d776d, roughness: 0.85 }));
    caps.castShadow = caps.receiveShadow = true;
    scene.add(caps);
  }

  // ---- scenery: grass tufts and stones in the open, pines around the map
  const rand = rng(1234);
  const open = [];
  for (let z = 0; z < rows; z++) for (let x = 0; x < cols; x++) {
    if (!wallAt(x, z)) open.push([x, z]);
  }
  {
    const blade = new THREE.PlaneGeometry(U * 0.06, U * 0.2, 1, 2);
    blade.translate(0, U * 0.1, 0);
    const pos = blade.attributes.position;
    for (let i = 0; i < pos.count; i++) if (pos.getY(i) > U * 0.18) pos.setX(i, 0);  // pointed tips
    const tuft = mergeGeometries([0, 1, 2, 3, 4].map((i) => {
      const b = blade.clone();
      b.rotateZ((rand() - 0.5) * 0.6); b.rotateY(i * 1.26);
      b.translate((rand() - 0.5) * U * 0.12, 0, (rand() - 0.5) * U * 0.12);
      return b;
    }));
    const grassMat = new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 1, side: THREE.DoubleSide });
    const count = Math.min(14000, open.length * 7);
    const grass = new THREE.InstancedMesh(tuft, grassMat, count);
    const m = new THREE.Matrix4(), q = new THREE.Quaternion(), c = new THREE.Color();
    const tints = [0x6f7d3c, 0x7d8a45, 0x8a8a4f, 0x5f6e34, 0x9a8e5a];
    for (let i = 0; i < count; i++) {
      const [cx, cz] = open[Math.floor(rand() * open.length)];
      const s = 0.5 + rand() * 0.9;
      q.setFromEuler(new THREE.Euler(0, rand() * 6.3, 0));
      m.compose(new THREE.Vector3((cx + rand()) * U, 0, (cz + rand()) * U), q, new THREE.Vector3(s, s * (0.7 + rand() * 0.6), s));
      grass.setMatrixAt(i, m);
      grass.setColorAt(i, c.set(tints[Math.floor(rand() * tints.length)]).multiplyScalar(0.8 + rand() * 0.3));
    }
    grass.receiveShadow = true;
    scene.add(grass);

    const stone = new THREE.DodecahedronGeometry(U * 0.12, 1);
    const sp = stone.attributes.position;
    for (let i = 0; i < sp.count; i++) {
      const f = 0.75 + rand() * 0.45;
      sp.setXYZ(i, sp.getX(i) * f, sp.getY(i) * f * 0.6, sp.getZ(i) * f);
    }
    stone.computeVertexNormals();
    const stones = new THREE.InstancedMesh(stone, new THREE.MeshStandardMaterial({ color: 0x8a857c, roughness: 0.9 }), 260);
    for (let i = 0; i < 260; i++) {
      const [cx, cz] = open[Math.floor(rand() * open.length)];
      const s = 0.4 + rand() * 1.2;
      m.compose(new THREE.Vector3((cx + rand()) * U, U * 0.02, (cz + rand()) * U),
        q.setFromEuler(new THREE.Euler(rand(), rand() * 6, rand())), new THREE.Vector3(s, s, s));
      stones.setMatrixAt(i, m);
    }
    stones.castShadow = stones.receiveShadow = true;
    scene.add(stones);

    const trunk = new THREE.CylinderGeometry(U * 0.06, U * 0.09, U * 1.2, 6).translate(0, U * 0.6, 0);
    const crown = mergeGeometries([
      new THREE.ConeGeometry(U * 0.9, U * 1.8, 8).translate(0, U * 1.8, 0),
      new THREE.ConeGeometry(U * 0.7, U * 1.5, 8).translate(0, U * 2.6, 0),
      new THREE.ConeGeometry(U * 0.45, U * 1.2, 8).translate(0, U * 3.3, 0),
    ]);
    const TREES = 340;
    const trunks = new THREE.InstancedMesh(trunk, new THREE.MeshStandardMaterial({ color: 0x4a3a2a, roughness: 1 }), TREES);
    const crowns = new THREE.InstancedMesh(crown, new THREE.MeshStandardMaterial({ color: 0xffffff, roughness: 0.95, flatShading: true }), TREES);
    for (let i = 0; i < TREES; i++) {
      let x, z;
      do {  // around the map, not on it
        const a = rand() * Math.PI * 2, d = SIZE * (0.62 + rand() * 0.9);
        x = W / 2 + Math.cos(a) * d; z = H / 2 + Math.sin(a) * d;
      } while (x > -U * 2 && x < W + U * 2 && z > -U * 2 && z < H + U * 2);
      const s = 0.8 + rand() * 1.1;
      m.compose(new THREE.Vector3(x, 0, z), q.setFromEuler(new THREE.Euler(0, rand() * 6, 0)), new THREE.Vector3(s, s * (0.8 + rand() * 0.5), s));
      trunks.setMatrixAt(i, m); crowns.setMatrixAt(i, m);
      crowns.setColorAt(i, c.set([0x2f4a2c, 0x34502e, 0x3d5733, 0x2a3f28][i % 4]).multiplyScalar(0.85 + rand() * 0.3));
    }
    for (const t of [trunks, crowns]) { t.castShadow = true; t.receiveShadow = true; scene.add(t); }
  }

  // ---- the bases: a tinted ground, a border and a few crates
  const crateGeo = new RoundedBoxGeometry(U * 0.55, U * 0.45, U * 0.55, 2, U * 0.03);
  const crateMat = new THREE.MeshStandardMaterial({
    roughness: 0.85,
    map: canvasTexture(128, (c, s) => {
      c.fillStyle = "#6b5a3a"; c.fillRect(0, 0, s, s);
      c.strokeStyle = "#4a3d26"; c.lineWidth = 6; c.strokeRect(3, 3, s - 6, s - 6);
      c.beginPath(); c.moveTo(0, 0); c.lineTo(s, s); c.stroke();
      for (let i = 1; i < 4; i++) { c.lineWidth = 2; c.beginPath(); c.moveTo(0, i * s / 4); c.lineTo(s, i * s / 4); c.stroke(); }
    }),
  });
  for (const [key, team] of [["allied_base", 100], ["axis_base", 200]]) {
    const b = map[key];
    if (!b || b[4] === false) continue;
    const [x0, z0, x1, z1] = b;
    const w = Math.abs(x1 - x0), h = Math.abs(z1 - z0);
    if (!w || !h) continue;
    const cx = (x0 + x1) / 2, cz = (z0 + z1) / 2;
    const tint = new THREE.Mesh(new THREE.PlaneGeometry(w, h), new THREE.MeshBasicMaterial({
      color: ACCENT[team], transparent: true, opacity: 0.12, depthWrite: false }));
    tint.rotation.x = -Math.PI / 2; tint.position.set(cx, 0.05, cz);
    scene.add(tint);
    const border = new THREE.LineSegments(new THREE.EdgesGeometry(new THREE.BoxGeometry(w, 0, h)),
      new THREE.LineBasicMaterial({ color: new THREE.Color(ACCENT[team]).multiplyScalar(2.2), toneMapped: false }));
    border.position.set(cx, 0.08, cz);
    scene.add(border);
    const r = rng(team);
    for (let i = 0; i < 5; i++) {
      const crate = new THREE.Mesh(crateGeo, crateMat);
      const corner = i % 2 ? [x0 + U * 0.5, z0 + U * 0.5] : [x1 - U * 0.5, z1 - U * 0.5];
      crate.position.set(corner[0] + (r() - 0.5) * U * 0.6 * Math.sign(cx - corner[0]) * 2,
        U * 0.225, corner[1] + (r() - 0.5) * U * 1.4);
      crate.position.x = THREE.MathUtils.clamp(crate.position.x, Math.min(x0, x1) + U * 0.3, Math.max(x0, x1) - U * 0.3);
      crate.position.z = THREE.MathUtils.clamp(crate.position.z, Math.min(z0, z1) + U * 0.3, Math.max(z0, z1) - U * 0.3);
      crate.rotation.y = r() * 0.6;
      crate.castShadow = crate.receiveShadow = true;
      scene.add(crate);
    }
  }

  // ---- troops
  const troopMats = {};  // one material per team, the parts are painted
  const troopMat = (team) => troopMats[team] ||= new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.82, metalness: 0.04 });
  const partsCache = {};
  const partsOf = (team, cls) => partsCache[`${team}${cls}`] ||= soldierParts(team, cls);
  const troopInfo = new Map((header.troops || []).map((t) => [t.name, t]));
  const troops = new Map();  // name -> its 3D object
  let models = null;  // glTF troops, if any (see loadModels)

  function makeLabel(a) {
    const el = document.createElement("div");
    const team = TEAMS[a.team] || TEAMS[100];
    el.className = `l3d ${team.key}`;
    el.innerHTML = `<span class="n"></span><span class="hb"><i></i></span>`;
    el.querySelector(".n").textContent = short(a.name);
    const label = new CSS2DObject(el);
    label.position.set(0, U * 1.12, 0);
    label.center.set(0.5, 1);
    return { label, el, bar: el.querySelector("i"), health: -1 };
  }

  function makeTroop(a) {
    const info = troopInfo.get(a.name) || {};
    const [cls] = CLASSES[info.type ?? a.type] || CLASSES[0];
    const root = new THREE.Group();
    const body = new THREE.Group();  // turns with the heading; falls when the troop dies
    root.add(body);
    const t = { root, body, cls, phase: hashOf(a.name) * 6, lastX: a.position[0], lastZ: a.position[2],
                yaw: Math.atan2(a.heading[2], a.heading[0]), moving: 0, fall: 0, mixer: null };
    const gltf = models && models.troops[`${a.team}${cls}`];
    if (gltf) {
      const m = SkeletonUtils.clone(gltf.scene);
      m.scale.setScalar(gltf.scale);
      m.rotation.y = gltf.yaw;
      m.traverse((o) => { if (o.isMesh) { o.castShadow = true; o.receiveShadow = true; } });
      body.add(m);
      t.mixer = new THREE.AnimationMixer(m);
      t.actions = {};
      for (const [k, clip] of Object.entries(gltf.clips)) if (clip) t.actions[k] = t.mixer.clipAction(clip);
      if (t.actions.death) { t.actions.death.setLoop(THREE.LoopOnce); t.actions.death.clampWhenFinished = true; }
      t.current = null;
      t.offset = hashOf(a.name + "anim");  // not every troop in step
      const disc = new THREE.Mesh(teamDiscGeo, teamDiscMat(a.team));  // who is who, from far away
      disc.rotation.x = -Math.PI / 2; disc.position.y = 0.07;
      root.add(disc);
    } else {
      const parts = partsOf(a.team, cls);
      const mat = troopMat(a.team);
      const torso = new THREE.Mesh(parts.body, mat);
      const legL = new THREE.Mesh(parts.leg, mat), legR = new THREE.Mesh(parts.leg, mat);
      legL.position.set(0, 0.46, 0.06); legR.position.set(0, 0.46, -0.06);
      const arms = new THREE.Mesh(parts.arms, mat);
      arms.position.set(0.02, 0.72, 0);
      const figure = new THREE.Group();
      figure.add(torso, legL, legR, arms);
      figure.scale.setScalar(U);
      for (const o of [torso, legL, legR, arms]) { o.castShadow = true; o.receiveShadow = true; }
      body.add(figure);
      Object.assign(t, { figure, legL, legR, arms });
    }
    // a soft dark blob under the feet: contact shadow that also reads from far away
    const blob = new THREE.Mesh(blobGeo, blobMat);
    blob.rotation.x = -Math.PI / 2; blob.position.y = 0.06;
    root.add(blob);
    t.blob = blob;
    Object.assign(t, makeLabel(a));
    root.add(t.label);
    root.userData.name = a.name;
    scene.add(root);
    troops.set(a.name, t);
    return t;
  }
  const blobGeo = new THREE.CircleGeometry(U * 0.3, 20);
  const teamDiscGeo = new THREE.RingGeometry(U * 0.26, U * 0.3, 32);
  const discMats = {};
  const teamDiscMat = (team) => discMats[team] ||= new THREE.MeshBasicMaterial({
    color: new THREE.Color(ACCENT[team] || 0xffffff).multiplyScalar(1.6), toneMapped: false, transparent: true, opacity: 0.5, depthWrite: false });
  const blobMat = new THREE.MeshBasicMaterial({ color: 0x000000, transparent: true, opacity: 0.32, depthWrite: false,
    map: glowTexture() });

  function hashOf(text) {
    let h = 0;
    for (const ch of text) h = (h * 31 + ch.charCodeAt(0)) >>> 0;
    return (h % 1000) / 1000;
  }

  const angleTo = (from, to) => from + Math.atan2(Math.sin(to - from), Math.cos(to - from));

  function updateTroop(t, a, dt, show) {
    const [x, , z] = a.position;
    t.root.position.set(x, 0, z);
    const alive = a.health > 0;
    const step = Math.hypot(x - t.lastX, z - t.lastZ);
    t.lastX = x; t.lastZ = z;
    const speed = dt > 0 ? step / dt : 0;
    t.moving = THREE.MathUtils.lerp(t.moving, alive && speed > U * 0.05 ? 1 : 0, Math.min(1, dt * 8));
    if (alive && (a.heading[0] || a.heading[2])) {
      const target = Math.atan2(a.heading[2], a.heading[0]);
      t.yaw = THREE.MathUtils.lerp(t.yaw, angleTo(t.yaw, target), Math.min(1, dt * 10));
    }
    t.body.rotation.y = -t.yaw;

    if (t.mixer) {
      const firing = state.time - (t.shot ?? -9) < 0.6;
      let want = !alive ? "death" : t.moving > 0.5 ? (speed > U * 2.2 && t.actions.run ? "run" : "walk")
                 : firing && t.actions.fire ? "fire" : "idle";
      if (!t.actions[want]) want = t.actions.idle ? "idle" : null;
      if (want && want !== t.current) {
        const next = t.actions[want].reset().play();
        if (want !== "death") next.time = t.offset * next.getClip().duration;
        if (t.current && t.actions[t.current]) t.actions[t.current].crossFadeTo(next, want === "death" ? 0.1 : 0.25, false);
        t.current = want;
      }
      for (const k of ["walk", "run"]) {  // feet in step with the ground
        if (t.actions[k]) t.actions[k].timeScale = THREE.MathUtils.clamp(speed / (U * (k === "run" ? 2.6 : 1.3)), 0.5, 3);
      }
      t.mixer.update(dt);
      if (!alive && !t.actions.death) t.fall = Math.min(1, t.fall + dt * 2.2);
    } else {
      t.phase += step / (U * 0.55) * Math.PI;
      const swing = Math.sin(t.phase) * 0.62 * t.moving;
      t.legL.rotation.z = swing; t.legR.rotation.z = -swing;
      t.arms.rotation.z = Math.sin(t.phase * 2) * 0.04 * t.moving;
      t.figure.position.y = Math.abs(Math.cos(t.phase)) * U * 0.025 * t.moving;
      t.fall = alive ? 0 : Math.min(1, t.fall + dt * 2.2);
    }
    if (!t.mixer || !t.actions.death) {  // falls on its back
      const f = 1 - (1 - t.fall) ** 3;
      t.body.rotation.z = f * Math.PI / 2 * 0.96;
      t.body.position.y = f * U * 0.04;
    }
    t.blob.visible = alive;
    // far troops only show a health bar, and the farthest none: names on hover and selection
    const far = camera.position.distanceTo(t.root.position) / U;
    const focus = state.selected === a.name || hovered === a.name;
    const names = show.names && (focus || far < 10), bars = show.bars && (focus || far < 24);
    t.label.visible = alive && (names || bars);
    if (t.label.visible) {
      t.el.classList.toggle("nonames", !names);
      t.el.classList.toggle("nobars", !bars);
      if (a.health !== t.health) {
        t.health = a.health;
        t.bar.style.width = `${Math.max(0, Math.min(100, a.health))}%`;
        t.bar.style.background = a.health > 60 ? "#5fd16a" : a.health > 30 ? "#f2c14b" : "#ef5b4c";
      }
      t.el.classList.toggle("sel", state.selected === a.name);
    }
  }

  // ---- selection ring
  const ring = new THREE.Mesh(new THREE.RingGeometry(U * 0.42, U * 0.52, 40),
    new THREE.MeshBasicMaterial({ color: new THREE.Color(0xf2b84b).multiplyScalar(2.5), toneMapped: false, transparent: true, opacity: 0.95, depthWrite: false }));
  ring.rotation.x = -Math.PI / 2;
  ring.visible = false;
  scene.add(ring);
  const hoverRing = ring.clone();
  hoverRing.material = ring.material.clone();
  hoverRing.material.opacity = 0.4;
  scene.add(hoverRing);

  // ---- packs and the flag
  const packMeshes = new Map();
  const medGeo = new RoundedBoxGeometry(U * 0.42, U * 0.3, U * 0.32, 2, U * 0.04);
  const crossTex = canvasTexture(128, (c, s) => {
    c.fillStyle = "#d9d6cf"; c.fillRect(0, 0, s, s);
    c.fillStyle = "#d42020"; c.fillRect(s * 0.4, s * 0.18, s * 0.2, s * 0.64); c.fillRect(s * 0.18, s * 0.4, s * 0.64, s * 0.2);
  });
  const medMat = new THREE.MeshStandardMaterial({ map: crossTex, roughness: 0.45 });
  const ammoTex = canvasTexture(128, (c, s) => {
    c.fillStyle = "#4c5631"; c.fillRect(0, 0, s, s);
    c.fillStyle = "#d8c25a"; c.font = `bold ${s * 0.26}px sans-serif`; c.textAlign = "center"; c.textBaseline = "middle";
    c.fillText("AMMO", s / 2, s / 2);
    c.strokeStyle = "#323a1f"; c.lineWidth = 8; c.strokeRect(4, 4, s - 8, s - 8);
  });
  const ammoMat = new THREE.MeshStandardMaterial({ map: ammoTex, roughness: 0.7, metalness: 0.15 });
  const packGlow = new THREE.SpriteMaterial({ map: glowTexture(), color: 0xffffff, transparent: true, opacity: 0.16, depthWrite: false, blending: THREE.AdditiveBlending });

  function makePack(p) {
    const g = new THREE.Group();
    const model = models && models.packs[p.type === PACK_MEDIC ? "medic" : "ammo"];
    let mesh;
    if (model) {
      mesh = model.scene.clone();
      mesh.scale.setScalar(model.scale);
    } else {
      mesh = new THREE.Mesh(medGeo, p.type === PACK_MEDIC ? medMat : ammoMat);
      mesh.castShadow = true;
    }
    const glow = new THREE.Sprite(packGlow.clone());
    glow.material.color = new THREE.Color(p.type === PACK_MEDIC ? 0xff8080 : 0xfff0a0);
    glow.scale.setScalar(U * 0.8);
    g.add(mesh, glow);
    g.userData.mesh = mesh;
    g.userData.lift = model ? 0.08 : 0.25;  // a model stands on its bottom; the box is centred
    scene.add(g);
    return g;
  }

  // the flag: a pole and a waving cloth
  const flag = new THREE.Group();
  const pole = new THREE.Mesh(new THREE.CylinderGeometry(U * 0.025, U * 0.03, U * 1.9, 8),
    new THREE.MeshStandardMaterial({ color: 0xcfcfcf, metalness: 0.9, roughness: 0.3 }));
  pole.position.y = U * 0.95; pole.castShadow = true;
  const clothGeo = new THREE.PlaneGeometry(U * 0.8, U * 0.5, 16, 8);
  clothGeo.translate(U * 0.4, 0, 0);
  const clothBase = Float32Array.from(clothGeo.attributes.position.array);
  const cloth = new THREE.Mesh(clothGeo, new THREE.MeshStandardMaterial({
    color: 0xf2b84b, emissive: 0x6a4a08, roughness: 0.75, side: THREE.DoubleSide }));
  cloth.position.set(U * 0.02, U * 1.6, 0);
  cloth.castShadow = true;
  const flagLight = new THREE.Sprite(new THREE.SpriteMaterial({ map: glowTexture(), color: 0xffcf6a, transparent: true, opacity: 0.45, depthWrite: false, blending: THREE.AdditiveBlending }));
  flagLight.scale.setScalar(U * 2.4); flagLight.position.y = U * 1.4;
  flag.add(pole, cloth, flagLight);
  scene.add(flag);

  function waveFlag(now) {
    const pos = clothGeo.attributes.position;
    for (let i = 0; i < pos.count; i++) {
      const x = clothBase[i * 3], y = clothBase[i * 3 + 1];
      const k = x / (U * 0.8);
      pos.setZ(i, Math.sin(x * 0.9 / U * 6 - now * 6) * U * 0.07 * k + Math.sin(y / U * 5 + now * 3) * U * 0.02 * k);
    }
    pos.needsUpdate = true;
    clothGeo.computeVertexNormals();
  }

  // ---- routes: wide lines on the ground
  const routeLines = new Map();  // troop name -> Line2
  const resolution = new THREE.Vector2(1, 1);
  function routeLine(name, selected, team) {
    let line = routeLines.get(name);
    if (!line) {
      const mat = new LineMaterial({ linewidth: 3, transparent: true, depthWrite: false, toneMapped: false,
        dashed: true, dashSize: U * 0.5, gapSize: U * 0.3, worldUnits: false });
      line = new Line2(new LineGeometry(), mat);
      line.userData.marker = new THREE.Mesh(new THREE.RingGeometry(U * 0.25, U * 0.36, 28), new THREE.MeshBasicMaterial({ toneMapped: false, transparent: true, depthWrite: false }));
      line.userData.marker.rotation.x = -Math.PI / 2;
      scene.add(line, line.userData.marker);
      routeLines.set(name, line);
    }
    const mat = line.material;
    mat.resolution.copy(resolution);
    mat.linewidth = selected ? 4 : 2;
    const color = selected ? new THREE.Color(0xf2b84b).multiplyScalar(1.6) : new THREE.Color(ACCENT[team] || 0xffffff);
    mat.color = color;
    mat.opacity = selected ? 1 : 0.6;
    line.userData.marker.material.color = color;
    return line;
  }

  function updateRoutes(world, show, now) {
    const wanted = new Set();
    for (const a of world.agents) {
      const selected = a.name === state.selected;
      if (!selected && !show.routes) continue;
      const points = routeLeft(a);
      if (!points || points.length < 2) continue;
      wanted.add(a.name);
      const line = routeLine(a.name, selected, a.team);
      const flat = [];
      for (const [x, z] of points) flat.push(x, U * 0.08, z);
      line.geometry.dispose();
      line.geometry = new LineGeometry();
      line.geometry.setPositions(flat);
      line.computeLineDistances();
      line.material.dashOffset = -now * U * (selected ? 2 : 1);
      line.visible = true;
      const [gx, gz] = points[points.length - 1];
      line.userData.marker.position.set(gx, U * 0.08, gz);
      line.userData.marker.visible = true;
    }
    for (const [name, line] of routeLines) {
      if (!wanted.has(name)) { line.visible = false; line.userData.marker.visible = false; }
    }
  }

  // ---- view cones
  const coneMats = {};
  const coneMeshes = new Map();
  function updateCones(world, show) {
    const rules = header.rules || {};
    const radius = rules.view_radius || 50, halfAngle = rules.view_angle || 1;
    for (const a of world.agents) {
      let mesh = coneMeshes.get(a.name);
      const visible = show.fov && a.health > 0;
      if (!visible) { if (mesh) mesh.visible = false; continue; }
      if (!mesh) {
        const mat = coneMats[a.team] ||= new THREE.MeshBasicMaterial({ color: ACCENT[a.team] || 0xffff00,
          transparent: true, opacity: 0.13, depthWrite: false, side: THREE.DoubleSide });
        mesh = new THREE.Mesh(new THREE.CircleGeometry(radius, 24, -halfAngle, halfAngle * 2), mat);
        mesh.rotation.x = -Math.PI / 2;
        scene.add(mesh);
        coneMeshes.set(a.name, mesh);
      }
      mesh.visible = true;
      mesh.position.set(a.position[0], U * 0.1, a.position[2]);
      mesh.rotation.z = -Math.atan2(a.heading[2], a.heading[0]);
    }
  }

  // ---- shots: tracers, muzzle flashes (with real light), impacts and damage numbers
  const tracerGeo = new THREE.CylinderGeometry(U * 0.018, U * 0.018, 1, 6).rotateZ(Math.PI / 2);
  const tracerMats = {};
  const tracerMat = (team) => tracerMats[team] ||= new THREE.MeshBasicMaterial({
    color: new THREE.Color(...(TRACER[team] || [6, 5, 3])), toneMapped: false, transparent: true });
  const glowTex = glowTexture(), smokeTex = smokeTexture();
  const pools = {};
  function pool(kind, make) {
    const p = pools[kind] ||= { items: [], used: 0, make };
    if (p.used >= p.items.length) { const o = make(); scene.add(o); p.items.push(o); }
    const o = p.items[p.used++];
    o.visible = true;
    return o;
  }
  const makeSprite = (map, blending = THREE.AdditiveBlending) => () =>
    new THREE.Sprite(new THREE.SpriteMaterial({ map, transparent: true, depthWrite: false, blending, color: 0xffffff }));
  const flashLights = [];
  for (let i = 0; i < LIGHTS; i++) {
    const l = new THREE.PointLight(0xffb45a, 0, U * 4, 2);
    scene.add(l); flashLights.push(l);
  }
  const numbers = [];  // CSS2D damage numbers, pooled
  let numbersUsed = 0;
  function number() {
    if (numbersUsed >= numbers.length) {
      const el = document.createElement("div");
      el.className = "dmg3d";
      const o = new CSS2DObject(el);
      scene.add(o);
      numbers.push(o);
    }
    const o = numbers[numbersUsed++];
    o.visible = true;
    return o;
  }

  const MUZZLE_Y = U * 0.73;
  function updateEffects(world, show) {
    for (const p of Object.values(pools)) { for (const o of p.items) o.visible = false; p.used = 0; }
    for (const o of numbers) o.visible = false;
    numbersUsed = 0;
    let lights = 0;
    for (const l of flashLights) l.intensity = 0;
    const agents = new Map(world.agents.map((a) => [a.name, a]));
    const where = (name, fallback) => {
      const a = name && agents.get(name);
      return a ? [a.position[0], a.position[2]] : fallback;
    };
    const t = state.time;
    for (const f of state.fx) {
      const p = (t - f.t0) / f.dur;
      if (p < 0 || p > 1) continue;
      if (!show.shots && f.kind !== "text") continue;
      switch (f.kind) {
        case "flash": {
          const a = agents.get(f.from);
          if (!a) break;
          const shooter = troops.get(f.from);
          if (shooter) shooter.shot = f.t0;
          const ang = Math.atan2(a.heading[2], a.heading[0]);
          const x = a.position[0] + Math.cos(ang) * U * 0.6, z = a.position[2] + Math.sin(ang) * U * 0.6;
          const s = pool("flash", makeSprite(glowTex));
          s.position.set(x, MUZZLE_Y, z);
          s.scale.setScalar(U * (0.9 + 0.6 * (1 - p)));
          s.material.color.setRGB(4, 2.6, 1.1);
          s.material.opacity = 1 - p;
          if (lights < LIGHTS) {
            const l = flashLights[lights++];
            l.position.set(x, MUZZLE_Y, z);
            l.intensity = 60 * U * (1 - p);
          }
          break;
        }
        case "tracer": {
          const from = where(f.from, f.fromPos);
          const end = f.to ? where(f.to, f.end) : f.end;
          if (!from || !end) break;
          const dx = end[0] - from[0], dz = end[1] - from[1];
          const dist = Math.hypot(dx, dz) || 1;
          const sx = from[0] + dx / dist * U * 0.6, sz = from[1] + dz / dist * U * 0.6;
          const head = Math.min(1, p * 1.15), tail = Math.max(0, head - 0.35);
          const hx = THREE.MathUtils.lerp(sx, end[0], head), hz = THREE.MathUtils.lerp(sz, end[1], head);
          const tx = THREE.MathUtils.lerp(sx, end[0], tail), tz = THREE.MathUtils.lerp(sz, end[1], tail);
          const len = Math.hypot(hx - tx, hz - tz);
          if (len < 0.01) break;
          const m = pool("tracer", () => new THREE.Mesh(tracerGeo, tracerMat(100)));
          m.material = tracerMat(f.team);
          m.position.set((hx + tx) / 2, MUZZLE_Y - U * 0.06 * head, (hz + tz) / 2);
          m.scale.set(len, 1, 1);
          m.rotation.set(0, -Math.atan2(hz - tz, hx - tx), 0);
          const g = pool("tracerglow", makeSprite(glowTex));
          g.position.set(hx, MUZZLE_Y - U * 0.06 * head, hz);
          g.scale.setScalar(U * 0.45);
          g.material.color.setRGB(...(TRACER[f.team] || [6, 5, 3]).map((v) => v * 0.5));
          g.material.opacity = 1;
          break;
        }
        case "hit": {
          const pos = where(f.at, f.pos);
          if (!pos) break;
          for (let i = 0; i < 6; i++) {  // sparks and a red mist
            const a = f.seed * 40 + i * 1.05, d = U * (0.15 + 0.7 * p) * (0.6 + ((i * 0.37 + f.seed) % 0.4));
            const s = pool("spark", makeSprite(glowTex));
            s.position.set(pos[0] + Math.cos(a) * d, U * (0.6 + 0.3 * p - 0.5 * p * p) + (i % 3) * U * 0.05, pos[1] + Math.sin(a) * d);
            s.scale.setScalar(U * 0.14 * (1 - p));
            s.material.color.setRGB(i % 2 ? 4 : 3.5, i % 2 ? 1.2 : 2.2, 0.6);
            s.material.opacity = 1 - p;
          }
          const mist = pool("mist", makeSprite(smokeTex, THREE.NormalBlending));
          mist.position.set(pos[0], U * 0.65, pos[1]);
          mist.scale.setScalar(U * (0.4 + 0.8 * p));
          mist.material.color.setRGB(0.55, 0.08, 0.06);
          mist.material.opacity = 0.7 * (1 - p);
          break;
        }
        case "miss": {
          const d = pool("dust", makeSprite(smokeTex, THREE.NormalBlending));
          d.position.set(f.pos[0], U * (0.15 + 0.3 * p), f.pos[1]);
          d.scale.setScalar(U * (0.3 + 1.0 * p));
          d.material.color.setRGB(0.75, 0.68, 0.56);
          d.material.opacity = 0.65 * (1 - p);
          break;
        }
        case "text": {
          const pos = where(f.at, f.pos);
          if (!pos) break;
          const o = number();
          o.element.textContent = f.text;
          o.position.set(pos[0], U * (1.35 + 0.8 * p), pos[1]);
          o.element.style.opacity = p < 0.7 ? 1 : (1 - p) / 0.3;
          break;
        }
      }
    }
  }

  // ---- post-processing: ambient occlusion, a little bloom, tone mapping
  const target = new THREE.WebGLRenderTarget(1, 1, { type: THREE.HalfFloatType, samples: 4 });
  const composer = new EffectComposer(renderer, target);
  composer.addPass(new RenderPass(scene, camera));
  const gtao = new GTAOPass(scene, camera, 1, 1);
  gtao.updateGtaoMaterial({ radius: U * 0.5, distanceExponent: 1.5, thickness: U * 0.6, scale: 1, samples: 12 });
  gtao.updatePdMaterial({ lumaPhi: 10, depthPhi: 2, normalPhi: 3, radius: 6, rings: 2, samples: 12 });
  gtao.blendIntensity = 0.85;
  // the occlusion pass must not see glows, smoke, decals and rings: they would darken squares
  gtao._overrideVisibility = function () {
    const cache = this._visibilityCache;
    this.scene.traverse((o) => {
      const see = o.isPoints || o.isLine || o.isLine2 || o.isSprite || (o.isMesh && o.material && o.material.transparent);
      if (see && o.visible) { o.visible = false; cache.push(o); }
    });
  };
  composer.addPass(gtao);
  const bloom = new UnrealBloomPass(new THREE.Vector2(1, 1), 0.35, 0.4, 3.2);  // only what is brighter than the sky: shots
  composer.addPass(bloom);
  composer.addPass(new OutputPass());

  function applyQuality() {
    const high = settings.quality === "high";
    gtao.enabled = high;
    bloom.enabled = true;
    sun.shadow.radius = high ? 4 : 1;
    sun.shadow.mapSize.setScalar(high ? 4096 : 2048);
    if (sun.shadow.map) { sun.shadow.map.dispose(); sun.shadow.map = null; }
    renderer.setPixelRatio(Math.min(window.devicePixelRatio || 1, high ? 2 : 1));
    resize();
  }

  // ---- size
  function resize() {
    const w = Math.max(1, container.clientWidth), h = Math.max(1, container.clientHeight);
    renderer.setSize(w, h, false);
    renderer.domElement.style.width = `${w}px`; renderer.domElement.style.height = `${h}px`;
    labels.setSize(w, h);
    composer.setPixelRatio(renderer.getPixelRatio());
    composer.setSize(w, h);
    camera.aspect = w / h;
    camera.updateProjectionMatrix();
    resolution.set(w, h);
  }
  const observer = new ResizeObserver(resize);
  observer.observe(container);

  // ---- picking: the troop nearest to the pointer on the screen
  const v = new THREE.Vector3();
  function troopAt(e) {
    if (!state.world) return null;
    const r = renderer.domElement.getBoundingClientRect();
    const mx = e.clientX - r.left, my = e.clientY - r.top;
    let best = null, bestD = 26;
    for (const a of state.world.agents) {
      v.set(a.position[0], a.health > 0 ? U * 0.5 : U * 0.1, a.position[2]).project(camera);
      if (v.z > 1) continue;
      const d = Math.hypot((v.x + 1) / 2 * r.width - mx, (1 - v.y) / 2 * r.height - my) + (a.health > 0 ? 0 : 8);
      if (d < bestD) { best = a; bestD = d; }
    }
    return best;
  }
  let down = null, hovered = null;
  const el = renderer.domElement;
  el.addEventListener("pointerdown", (e) => { down = { x: e.clientX, y: e.clientY }; });
  el.addEventListener("pointerup", (e) => {
    if (!down || Math.hypot(e.clientX - down.x, e.clientY - down.y) > 5) { down = null; return; }
    down = null;
    const a = troopAt(e);
    if (a) selectTroop(a.name);
  });
  el.addEventListener("pointermove", (e) => {
    if (down) return;
    const a = troopAt(e);
    hovered = a ? a.name : null;
    el.style.cursor = a ? "pointer" : "";
  });
  el.addEventListener("dblclick", (e) => {
    const a = troopAt(e);
    if (a) { if (state.selected !== a.name) selectTroop(a.name); view.follow = true; }
    else resetCamera();
  });
  controls.addEventListener("start", () => { flying = null; });

  // ---- camera moves
  let flying = null;  // an animated move of the camera
  function flyTo(target, position, seconds = 0.8) {
    flying = { t: 0, seconds, fromT: controls.target.clone(), fromP: camera.position.clone(), target, position };
  }
  function resetCamera() { view.follow = false; flyTo(home.target.clone(), home.position.clone()); }
  let followed = null;
  function follow(world, dt) {
    const a = state.selected && world.agents.find((x) => x.name === state.selected);
    if (!view.follow || !a) { followed = null; return; }
    const goal = new THREE.Vector3(a.position[0], 0, a.position[2]);
    if (followed !== a.name) {  // come closer first
      followed = a.name;
      const back = new THREE.Vector3().subVectors(camera.position, controls.target).setY(0).normalize();
      flyTo(goal, goal.clone().addScaledVector(back, U * 9).setY(U * 7), 0.7);
      return;
    }
    if (flying) { flying.target.copy(goal); return; }
    const delta = goal.sub(controls.target).multiplyScalar(Math.min(1, dt * 6));
    controls.target.add(delta);
    camera.position.add(delta);
  }

  // ---- models from glTF files (optional)
  // manifest.json: which glTF file each troop uses, by class and team (see "The 3D view" in
  // docs/usage.rst). Files given with `pygomas manager --models DIR` (served at /models/) win
  // over the ones of the package (/assets/models/).
  async function loadModels() {
    let manifest = null, base = null;
    for (const dir of ["/models/", "/assets/models/"]) {
      try {
        const r = await fetch(dir + "manifest.json");
        if (!r.ok) continue;
        manifest = await r.json();
        base = dir;
        break;
      } catch { /* try the next one */ }
    }
    if (!manifest) return;
    const loader = new GLTFLoader();
    const files = new Map();  // file -> its prepared model
    const names = manifest.clips || {};
    const pick = (spec) => (typeof spec === "string" ? spec : null);
    const raw = new Map();  // file -> the loaded glTF (once, whatever the teams that use it)
    const fetchModel = (file) => raw.get(file) || raw.set(file, loader.loadAsync(base + file)).get(file);
    async function load(file, team) {
      const key = `${file}|${team}`;
      if (files.has(key)) return files.get(key);
      const promise = fetchModel(file).then((loaded) => {
        const gltf = { scene: SkeletonUtils.clone(loaded.scene), animations: loaded.animations };
        const box = new THREE.Box3().setFromObject(gltf.scene);
        const height = box.max.y > 0 ? box.max.y : box.max.y - box.min.y || 1;  // feet at y = 0
        const tint = manifest.tint && manifest.tint[team === 100 ? "allied" : "axis"];
        if (tint) {  // the team colour over the textures of the model
          const c = new THREE.Color(tint);
          gltf.scene.traverse((o) => {
            if (!o.isMesh || (manifest.untinted || []).some((n) => o.name.includes(n))) return;
            o.material = o.material.clone();
            o.material.color.multiply(c);
          });
        }
        const find = (wanted, fallback) => {
          const re = wanted ? new RegExp(wanted) : fallback;
          return gltf.animations.find((c) => re.test(c.name)) || null;
        };
        return {
          scene: gltf.scene, scale: (manifest.height || 0.9) * U / height,
          yaw: THREE.MathUtils.degToRad(manifest.yaw ?? 90),  // glTF models usually face +Z; ours face +X
          clips: {
            idle: find(names.idle, /idle|stand/i),
            walk: find(names.walk, /walk/i) || find(null, /run/i),
            run: find(names.run, /run/i),
            fire: find(names.fire, /fir|shoot|aim/i),
            death: find(names.death, /death|die|dead/i),
          },
        };
      });
      files.set(key, promise);
      return promise;
    }
    const troopsSpec = manifest.troops || {};
    const fileFor = (team, cls) => {
      const side = team === 100 ? "allied" : "axis";
      const byClass = troopsSpec[cls];
      if (byClass && typeof byClass === "object") return byClass[side] || byClass.default || null;
      return pick(byClass) || pick(troopsSpec[side]) || pick(troopsSpec.default);
    };
    const out = { troops: {}, packs: {} };
    try {
      const jobs = [];  // all at once
      for (const team of [100, 200]) {
        for (const cls of ["soldier", "medic", "fieldops"]) {
          const file = fileFor(team, cls);
          if (file) jobs.push(load(file, team).then((m) => { out.troops[`${team}${cls}`] = m; }));
        }
      }
      for (const [kind, file] of Object.entries(manifest.packs || {})) {
        jobs.push(loader.loadAsync(base + file).then((gltf) => {
          const size = new THREE.Box3().setFromObject(gltf.scene).getSize(new THREE.Vector3());
          gltf.scene.traverse((o) => { if (o.isMesh) o.castShadow = true; });
          out.packs[kind] = { scene: gltf.scene, scale: (manifest.pack_size || 0.5) * U / Math.max(size.x, size.z, 1e-6) };
        }));
      }
      await Promise.all(jobs);
    } catch (err) {
      console.warn("pyGOMAS 3D: cannot load the models", err);
      return;
    }
    models = out;
    for (const t of troops.values()) scene.remove(t.root);  // build them again with the models
    troops.clear();
    for (const g of packMeshes.values()) scene.remove(g);
    packMeshes.clear();
  }
  loadModels();

  // ---- the frame
  let lastNow = null;
  function render(world, now) {
    const dt = lastNow === null ? 0 : Math.min(0.1, now - lastNow);
    lastNow = now;
    const show = {
      names: ctx.$("show-names").checked, bars: ctx.$("show-bars").checked, shots: ctx.$("show-shots").checked,
      fov: ctx.$("show-fov").checked, routes: ctx.$("show-routes").checked,
    };
    const seen = new Set();
    for (const a of world.agents) {
      const t = troops.get(a.name) || makeTroop(a);
      updateTroop(t, a, dt, show);
      seen.add(a.name);
    }
    for (const [name, t] of troops) if (!seen.has(name)) { scene.remove(t.root); troops.delete(name); }

    const sel = state.selected && troops.get(state.selected);
    const selA = sel && world.agents.find((a) => a.name === state.selected);
    ring.visible = !!(sel && selA && selA.health > 0);
    if (ring.visible) { ring.position.set(selA.position[0], 0.09, selA.position[2]); ring.rotation.z = now; }
    const hov = hovered && hovered !== state.selected && world.agents.find((a) => a.name === hovered);
    hoverRing.visible = !!(hov && hov.health > 0);
    if (hoverRing.visible) hoverRing.position.set(hov.position[0], 0.09, hov.position[2]);

    // packs
    const live = new Set();
    for (const p of world.packs) {
      if (p.type === PACK_FLAG) continue;
      live.add(p.id);
      const g = packMeshes.get(p.id) || packMeshes.set(p.id, makePack(p)).get(p.id);
      g.position.set(p.position[0], U * (g.userData.lift + Math.sin(now * 2.5 + p.id) * 0.04), p.position[2]);
      g.userData.mesh.rotation.y = now * 0.8 + p.id;
    }
    for (const [id, g] of packMeshes) if (!live.has(id)) { scene.remove(g); packMeshes.delete(id); }

    // the flag: on the ground, or on the back of its carrier
    const flagPack = world.packs.find((p) => p.type === PACK_FLAG);
    const carrier = world.agents.find((a) => a.carrying && a.health > 0);
    flag.visible = !!(flagPack || carrier);
    if (carrier) {
      const t = troops.get(carrier.name);
      flag.position.set(carrier.position[0] - Math.cos(t.yaw) * U * 0.15, U * 0.35, carrier.position[2] - Math.sin(t.yaw) * U * 0.15);
      flag.scale.setScalar(0.6);
    } else if (flagPack) {
      flag.position.set(flagPack.position[0], 0, flagPack.position[2]);
      flag.scale.setScalar(1);
    }
    if (flag.visible) waveFlag(now);

    updateRoutes(world, show, now);
    updateCones(world, show);
    updateEffects(world, show);

    if (flying) {
      flying.t = Math.min(1, flying.t + dt / flying.seconds);
      const k = 1 - (1 - flying.t) ** 3;
      controls.target.lerpVectors(flying.fromT, flying.target, k);
      camera.position.lerpVectors(flying.fromP, flying.position, k);
      if (flying.t >= 1) flying = null;
    }
    follow(world, dt);
    controls.update();
    composer.render();
    labels.render(scene, camera);
  }

  applyQuality();
  return {
    render,
    resize,
    resetCamera,
    quality: () => settings.quality,
    setQuality(q) { settings.quality = q; localStorage.setItem("pygomas3d.quality", q); applyQuality(); },
    focusSelected() { followed = null; },
    _debug: { camera, controls, scene, models: () => models },
  };
}
