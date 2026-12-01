// Headless smoke test for the explainer animations. Runs lib/scene3d.js and each page's inline
// script in Node against a mocked DOM and canvas, and renders every frame of the timeline.
// Usage (from the repo root): node docs/animations/lib/smoke-test.js docs/animations/*.html
const fs = require("fs");
const path = require("path");
const vm = require("vm");

function makeEl(tag) {
  const el = {
    tagName: tag.toUpperCase(), style: {}, children: [], className: "", textContent: "", value: "",
    clientWidth: 900, clientHeight: 520, width: 0, height: 0, tabIndex: 0, checked: false,
    appendChild(c) { this.children.push(c); return c; },
    setAttribute() {}, addEventListener() {}, setPointerCapture() {},
    getContext() { return ctx; },
  };
  return el;
}
const calls = { fill: 0, text: 0 };
const ctx = new Proxy({}, {
  get(target, prop) {
    if (prop === "measureText") return (s) => ({ width: String(s).length * 7 });
    if (prop === "createRadialGradient") return () => ({ addColorStop() {} });
    if (prop === "fill") return () => { calls.fill++; };
    if (prop === "fillText") return (s, x, y) => {
      calls.text++;
      if (!Number.isFinite(x) || !Number.isFinite(y)) throw new Error("non-finite text position for " + s);
    };
    if (prop in target) return target[prop];
    return () => {};
  },
  set(target, prop, v) { target[prop] = v; return true; },
});

for (const file of process.argv.slice(2)) {
  const html = fs.readFileSync(file, "utf8");
  const inline = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map((m) => m[1]);
  if (!inline.some((code) => code.includes("Stage("))) {
    console.log(`skip ${path.basename(file)}: no scene on this page`);
    continue;
  }
  const lib = fs.readFileSync(path.join(__dirname, "scene3d.js"), "utf8");
  const stages = [];
  const doc = {
    createElement: makeEl, createTextNode: (t) => ({ t }), addEventListener() {},
    getElementById: () => makeEl("div"), activeElement: null,
  };
  const win = {
    document: doc, devicePixelRatio: 1, addEventListener() {},
    matchMedia: () => ({ matches: false, addEventListener() {} }),
  };
  win.window = win;
  const sandbox = vm.createContext({ window: win, document: doc, console, Math, Object, Array, String, Number, parseInt, parseFloat, isFinite });
  vm.runInContext(lib, sandbox, { filename: "scene3d.js" });
  const Real = sandbox.window.Scene3D.Stage;
  sandbox.window.Scene3D.Stage = function (opts) { const s = new Real(opts); stages.push(s); return s; };
  sandbox.Scene3D = sandbox.window.Scene3D;
  for (const code of inline) vm.runInContext(code, sandbox, { filename: path.basename(file) });
  if (stages.length !== 1) throw new Error(`${file}: expected 1 stage, got ${stages.length}`);
  const st = stages[0];
  const before = { ...calls };
  for (let t = 0; t < st.duration; t += 0.05) {
    st.renderAt(t);
    for (const yaw of [st.cam.yaw]) void yaw;
  }
  // also orbit the camera fully once
  for (let a = 0; a < Math.PI * 2; a += 0.3) { st.cam.yaw = a; st.renderAt(st.duration / 2); }
  // steps are in time order and inside the duration
  st.steps.forEach((s, i) => {
    if (i && s.t <= st.steps[i - 1].t) throw new Error(`${file}: steps out of order at ${i}`);
    if (s.t >= st.duration) throw new Error(`${file}: step ${i} after the end`);
  });
  st.stepBy(1); st.stepBy(-1); st.seek(st.duration + 1); st.toggle();
  console.log(`OK ${path.basename(file)}: ${st.steps.length} steps, ${st.duration}s, faces ${calls.fill - before.fill}, labels ${calls.text - before.text}`);
}
