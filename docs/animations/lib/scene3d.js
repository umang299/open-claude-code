/*
 * scene3d.js: a tiny 3D engine for the occ explainer animations.
 *
 * Why hand-written: the animations must open by double-clicking an .html file, offline, with no
 * build step and no third-party download. So this is plain JavaScript, loaded with a classic
 * <script> tag (module scripts are blocked on file:// URLs), drawing on a 2D canvas with its own
 * perspective projection.
 *
 * How a scene uses it (immediate mode, like a game loop):
 *
 *   const stage = new Scene3D.Stage({
 *     mount: document.getElementById("app"),
 *     duration: 24,                       // seconds; the timeline loops
 *     steps: [{ t: 0, title: "...", text: "..." }, ...],   // captions, in time order
 *     camera: { yaw: -0.6, pitch: 0.5, dist: 15, target: [0, 1, 0] },
 *     draw(r, t) { r.box(...); r.sphere(...); r.text(...); },  // called every frame
 *   });
 *
 * `draw` must be a pure function of the time `t`, so scrubbing, stepping and looping all work.
 * Coordinates: x to the right, y up, z towards the viewer. One unit is about one "block".
 *
 * Controls: drag to orbit, wheel to zoom, double-click to reset the view, Space to play or pause,
 * the arrow keys to step through the captions.
 */
(function (global) {
  "use strict";

  // ---- small math helpers -------------------------------------------------------------------

  const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));
  const lerp = (a, b, u) => a + (b - a) * u;
  const lerp3 = (a, b, u) => [lerp(a[0], b[0], u), lerp(a[1], b[1], u), lerp(a[2], b[2], u)];
  const sub = (a, b) => [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
  const dot = (a, b) => a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
  const cross = (a, b) => [
    a[1] * b[2] - a[2] * b[1],
    a[2] * b[0] - a[0] * b[2],
    a[0] * b[1] - a[1] * b[0],
  ];
  const norm = (a) => {
    const l = Math.hypot(a[0], a[1], a[2]) || 1;
    return [a[0] / l, a[1] / l, a[2] / l];
  };

  /** Progress of t through [t0, t1], clamped to 0..1. */
  const seg = (t, t0, t1) => clamp((t - t0) / (t1 - t0), 0, 1);
  /** Smooth start and end. */
  const ease = (u) => u * u * (3 - 2 * u);
  /** A point along a polyline, u in 0..1, by length. */
  function along(points, u) {
    if (points.length === 1) return points[0];
    const lens = [];
    let total = 0;
    for (let i = 1; i < points.length; i++) {
      const d = Math.hypot(...sub(points[i], points[i - 1]));
      lens.push(d);
      total += d;
    }
    let want = clamp(u, 0, 1) * total;
    for (let i = 0; i < lens.length; i++) {
      if (want <= lens[i] || i === lens.length - 1) {
        return lerp3(points[i], points[i + 1], lens[i] ? clamp(want / lens[i], 0, 1) : 1);
      }
      want -= lens[i];
    }
    return points[points.length - 1];
  }
  /** 0 → 1 → 0 pulse over [t0, t1]. */
  const pulse = (t, t0, t1) => {
    const u = seg(t, t0, t1);
    return Math.sin(u * Math.PI);
  };

  // ---- colours (light and dark themes) ------------------------------------------------------

  const PALETTES = {
    light: {
      bg: "#f7f7f5", grid: "#d9d9d4", ink: "#1d1d1f", muted: "#6b6b70", pill: "rgba(255,255,255,0.86)",
      user: "#2f9e6a", assistant: "#3b6fd8", tool: "#e08a2c", system: "#8a8f98", server: "#7a4fd1",
      danger: "#d6453d", ok: "#2f9e6a", cached: "#1f9fa8", warn: "#d9a21b", gpu: "#4b5563",
    },
    dark: {
      bg: "#141518", grid: "#2a2c31", ink: "#ececf1", muted: "#9a9aa3", pill: "rgba(20,21,24,0.82)",
      user: "#4cc38a", assistant: "#6b9bff", tool: "#f0a24e", system: "#9aa1ab", server: "#a27cf0",
      danger: "#f06a62", ok: "#4cc38a", cached: "#3cc7cf", warn: "#f0c24e", gpu: "#6b7280",
    },
  };

  function hexToRgb(hex) {
    const h = hex.replace("#", "");
    const n = parseInt(h.length === 3 ? h.replace(/./g, "$&$&") : h, 16);
    return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
  }
  function rgba(rgb, a) {
    return `rgba(${rgb[0] | 0},${rgb[1] | 0},${rgb[2] | 0},${a})`;
  }
  function shadeRgb(rgb, k) {
    return k >= 1
      ? rgb.map((c) => lerp(c, 255, k - 1))
      : rgb.map((c) => c * k);
  }

  // ---- the stage ----------------------------------------------------------------------------

  const FACES = [
    // corner indices, outward normal
    [[4, 5, 6, 7], [0, 0, 1]],
    [[1, 0, 3, 2], [0, 0, -1]],
    [[0, 4, 7, 3], [-1, 0, 0]],
    [[5, 1, 2, 6], [1, 0, 0]],
    [[3, 7, 6, 2], [0, 1, 0]],
    [[0, 1, 5, 4], [0, -1, 0]],
  ];
  const LIGHT = norm([0.45, 0.9, 0.55]);

  class Stage {
    constructor(opts) {
      this.opts = opts;
      this.duration = opts.duration;
      this.steps = opts.steps || [];
      this.drawScene = opts.draw;
      this.t = 0;
      this.playing = true;
      this.speed = 1;
      this.autoRotate = !(global.matchMedia && global.matchMedia("(prefers-reduced-motion: reduce)").matches);
      this.home = Object.assign({ yaw: -0.6, pitch: 0.5, dist: 14, target: [0, 1, 0], fov: 0.9 }, opts.camera || {});
      this.cam = Object.assign({}, this.home, { target: this.home.target.slice() });
      this.items = [];
      this.texts = [];
      this._buildDom(opts.mount);
      this._theme();
      this._bindInput();
      this._resize();
      this._last = null;
      this._applyHash();
      this._raf = (ts) => this._frame(ts);
      if (global.requestAnimationFrame) global.requestAnimationFrame(this._raf);
    }

    // -- DOM and controls --

    _buildDom(mount) {
      const doc = global.document;
      const el = (tag, cls, text) => {
        const e = doc.createElement(tag);
        if (cls) e.className = cls;
        if (text !== undefined) e.textContent = text;
        return e;
      };
      this.root = el("div", "s3d");
      this.canvas = el("canvas", "s3d-canvas");
      this.canvas.setAttribute("role", "img");
      this.canvas.setAttribute("aria-label", this.opts.ariaLabel || "3D explainer animation");
      this.canvas.tabIndex = 0;
      const side = el("div", "s3d-side");
      this.capTitle = el("div", "s3d-cap-title");
      this.capText = el("div", "s3d-cap-text");
      const cap = el("div", "s3d-caption");
      cap.setAttribute("aria-live", "polite");
      cap.appendChild(this.capTitle);
      cap.appendChild(this.capText);

      const bar = el("div", "s3d-bar");
      this.btnPrev = el("button", "s3d-btn", "◀");
      this.btnPrev.title = "Previous step (Left arrow)";
      this.btnPlay = el("button", "s3d-btn s3d-play", "Pause");
      this.btnPlay.title = "Play or pause (Space)";
      this.btnNext = el("button", "s3d-btn", "▶");
      this.btnNext.title = "Next step (Right arrow)";
      this.scrub = el("input", "s3d-scrub");
      this.scrub.type = "range";
      this.scrub.min = "0";
      this.scrub.max = String(this.duration);
      this.scrub.step = "0.01";
      this.scrub.value = "0";
      this.scrub.setAttribute("aria-label", "Timeline");
      this.speedSel = el("select", "s3d-speed");
      for (const s of [0.5, 1, 1.5, 2]) {
        const o = el("option", null, `${s}×`);
        o.value = String(s);
        if (s === 1) o.selected = true;
        this.speedSel.appendChild(o);
      }
      this.speedSel.setAttribute("aria-label", "Speed");
      const rotLabel = el("label", "s3d-rot");
      this.rotBox = el("input");
      this.rotBox.type = "checkbox";
      this.rotBox.checked = this.autoRotate;
      rotLabel.appendChild(this.rotBox);
      rotLabel.appendChild(doc.createTextNode(" rotate"));
      for (const c of [this.btnPrev, this.btnPlay, this.btnNext, this.scrub, this.speedSel, rotLabel]) bar.appendChild(c);

      this.stepList = el("ol", "s3d-steps");
      this.stepEls = this.steps.map((s, i) => {
        const li = el("li", "s3d-step");
        const b = el("button", "s3d-step-btn", s.title);
        b.addEventListener("click", () => this.seek(this.stepTime(i)));
        li.appendChild(b);
        this.stepList.appendChild(li);
        return li;
      });

      side.appendChild(cap);
      side.appendChild(this.stepList);
      const stageWrap = el("div", "s3d-stage");
      stageWrap.appendChild(this.canvas);
      const hint = el("div", "s3d-hint", "drag to orbit · wheel to zoom · double-click to reset");
      stageWrap.appendChild(hint);
      this.root.appendChild(stageWrap);
      this.root.appendChild(side);
      this.root.appendChild(bar);
      mount.appendChild(this.root);
      this.ctx = this.canvas.getContext("2d");
    }

    _bindInput() {
      const c = this.canvas;
      let drag = null;
      c.addEventListener("pointerdown", (e) => {
        drag = { x: e.clientX, y: e.clientY, yaw: this.cam.yaw, pitch: this.cam.pitch };
        if (c.setPointerCapture) c.setPointerCapture(e.pointerId);
      });
      c.addEventListener("pointermove", (e) => {
        if (!drag) return;
        this.cam.yaw = drag.yaw - (e.clientX - drag.x) * 0.008;
        this.cam.pitch = clamp(drag.pitch + (e.clientY - drag.y) * 0.006, -0.2, 1.35);
      });
      const end = () => (drag = null);
      c.addEventListener("pointerup", end);
      c.addEventListener("pointercancel", end);
      c.addEventListener("wheel", (e) => {
        e.preventDefault();
        this.cam.dist = clamp(this.cam.dist * (1 + Math.sign(e.deltaY) * 0.08), 5, 40);
      }, { passive: false });
      c.addEventListener("dblclick", () => {
        this.cam = Object.assign({}, this.home, { target: this.home.target.slice() });
      });
      this.btnPlay.addEventListener("click", () => this.toggle());
      this.btnPrev.addEventListener("click", () => this.stepBy(-1));
      this.btnNext.addEventListener("click", () => this.stepBy(1));
      this.scrub.addEventListener("input", () => this.seek(parseFloat(this.scrub.value)));
      this.speedSel.addEventListener("change", () => (this.speed = parseFloat(this.speedSel.value)));
      this.rotBox.addEventListener("change", () => (this.autoRotate = this.rotBox.checked));
      const keys = (e) => {
        if (e.target && (e.target.tagName === "SELECT" || e.target.tagName === "INPUT")) return;
        if (e.code === "Space") { e.preventDefault(); this.toggle(); }
        else if (e.code === "ArrowRight") this.stepBy(1);
        else if (e.code === "ArrowLeft") this.stepBy(-1);
      };
      if (global.document && global.document.addEventListener) global.document.addEventListener("keydown", keys);
      if (global.addEventListener) global.addEventListener("resize", () => this._resize());
      if (global.matchMedia) {
        const mq = global.matchMedia("(prefers-color-scheme: dark)");
        if (mq && mq.addEventListener) mq.addEventListener("change", () => this._theme());
      }
    }

    _theme() {
      const dark = !!(global.matchMedia && global.matchMedia("(prefers-color-scheme: dark)").matches);
      this.pal = PALETTES[dark ? "dark" : "light"];
    }

    _resize() {
      const dpr = global.devicePixelRatio || 1;
      const w = this.canvas.clientWidth || 800;
      const h = this.canvas.clientHeight || 480;
      this.canvas.width = Math.round(w * dpr);
      this.canvas.height = Math.round(h * dpr);
      this.w = w;
      this.h = h;
      this.dpr = dpr;
    }

    // -- playback --

    /** A link such as page.html#t=12.5 or page.html#step=4 opens paused at that moment. */
    _applyHash() {
      const hash = (global.location && global.location.hash) || "";
      const m = /(t|step)=([\d.]+)/.exec(hash);
      if (!m) return;
      const v = parseFloat(m[2]);
      const t = m[1] === "t" ? v : this.stepTime(clamp(Math.round(v) - 1, 0, this.steps.length - 1));
      this.playing = false;
      this.autoRotate = false;
      this.rotBox.checked = false;
      this.btnPlay.textContent = "Play";
      this.seek(t);
    }

    toggle() {
      this.playing = !this.playing;
      this.btnPlay.textContent = this.playing ? "Pause" : "Play";
    }
    seek(t) {
      this.t = ((t % this.duration) + this.duration) % this.duration;
      this.renderAt(this.t);
    }
    stepBy(dir) {
      const i = this.stepIndex(this.t);
      const next = clamp(i + dir, 0, this.steps.length - 1);
      if (this.playing) this.toggle();
      this.seek(this.stepTime(next));
    }
    /** Where to land when jumping to step i: after its transition has settled (up to 1.8 s in,
     *  or half-way to the next step if that comes sooner). */
    stepTime(i) {
      const s = this.steps[i];
      if (!s) return 0;
      const next = i + 1 < this.steps.length ? this.steps[i + 1].t : this.duration;
      return s.t + Math.min(1.8, (next - s.t) / 2);
    }
    stepIndex(t) {
      let idx = 0;
      for (let i = 0; i < this.steps.length; i++) if (this.steps[i].t <= t) idx = i;
      return idx;
    }

    _frame(ts) {
      if (this._last !== null) {
        const dt = Math.min(0.1, (ts - this._last) / 1000);
        if (this.playing) this.t = (this.t + dt * this.speed) % this.duration;
        if (this.autoRotate && this.playing) this.cam.yaw += dt * 0.06;
      }
      this._last = ts;
      this.renderAt(this.t);
      global.requestAnimationFrame(this._raf);
    }

    // -- projection --

    _basis() {
      const c = this.cam;
      const eye = [
        c.target[0] + c.dist * Math.cos(c.pitch) * Math.sin(c.yaw),
        c.target[1] + c.dist * Math.sin(c.pitch),
        c.target[2] + c.dist * Math.cos(c.pitch) * Math.cos(c.yaw),
      ];
      const fwd = norm(sub(c.target, eye));
      const right = norm(cross(fwd, [0, 1, 0]));
      const up = cross(right, fwd);
      const f = (this.h / 2) / Math.tan(c.fov / 2);
      return { eye, fwd, right, up, f };
    }
    project(p) {
      const B = this._b;
      const v = sub(p, B.eye);
      const z = dot(v, B.fwd);
      if (z < 0.2) return null;
      return { x: this.w / 2 + (B.f * dot(v, B.right)) / z, y: this.h / 2 - (B.f * dot(v, B.up)) / z, z, s: B.f / z };
    }

    // -- drawing API used by scenes --

    renderAt(t) {
      this._b = this._basis();
      this.items = [];
      this.texts = [];
      const r = this._api();
      this.drawScene(r, t, this.pal);
      this._paint();
      this._updateUi(t);
    }

    _api() {
      const self = this;
      return {
        pal: self.pal,
        floor: (size, y) => self._floor(size, y === undefined ? 0 : y),
        box: (x, y, z, w, h, d, o) => self._box(x, y, z, w, h, d, o || {}),
        sphere: (x, y, z, rad, o) => self._sphere([x, y, z], rad, o || {}),
        line: (a, b, o) => self._line(a, b, o || {}),
        arrow: (a, b, o) => self._arrow(a, b, o || {}),
        text: (x, y, z, str, o) => self._text([x, y, z], str, o || {}),
      };
    }

    _floor(size, y) {
      const step = 1;
      for (let i = -size; i <= size; i += step) {
        this._line([i, y, -size], [i, y, size], { color: this.pal.grid, width: 1, alpha: 0.7, under: true });
        this._line([-size, y, i], [size, y, i], { color: this.pal.grid, width: 1, alpha: 0.7, under: true });
      }
    }

    _box(x, y, z, w, h, d, o) {
      // (x, y, z) is the centre of the bottom face, so boxes sit on the floor naturally.
      const alpha = o.alpha === undefined ? 1 : o.alpha;
      if (alpha <= 0.01) return;
      const hw = w / 2, hd = d / 2;
      const C = [
        [x - hw, y, z - hd], [x + hw, y, z - hd], [x + hw, y + h, z - hd], [x - hw, y + h, z - hd],
        [x - hw, y, z + hd], [x + hw, y, z + hd], [x + hw, y + h, z + hd], [x - hw, y + h, z + hd],
      ];
      const rgb = hexToRgb(o.color || this.pal.system);
      const glow = o.glow || 0;
      for (const [idx, n] of FACES) {
        const center = idx.map((i) => C[i]).reduce((a, p) => [a[0] + p[0] / 4, a[1] + p[1] / 4, a[2] + p[2] / 4], [0, 0, 0]);
        if (dot(n, sub(this._b.eye, center)) <= 0) continue; // back face
        const pts = idx.map((i) => this.project(C[i]));
        if (pts.some((p) => !p)) continue;
        const k = 0.62 + 0.45 * Math.max(0, dot(n, LIGHT)) + glow * 0.35;
        const fill = rgba(shadeRgb(rgb, k), alpha);
        const edge = rgba(shadeRgb(rgb, 0.55), Math.min(1, alpha + 0.15));
        const depth = dot(sub(center, this._b.eye), this._b.fwd);
        this.items.push({
          depth,
          draw: (ctx) => {
            ctx.beginPath();
            ctx.moveTo(pts[0].x, pts[0].y);
            for (let i = 1; i < 4; i++) ctx.lineTo(pts[i].x, pts[i].y);
            ctx.closePath();
            ctx.fillStyle = fill;
            ctx.fill();
            ctx.lineWidth = o.dashed ? 1.5 : 1;
            ctx.setLineDash(o.dashed ? [5, 4] : []);
            ctx.strokeStyle = o.outline ? o.outline : edge;
            ctx.stroke();
            ctx.setLineDash([]);
          },
        });
      }
      if (o.label) {
        this._text([x, y + h + (o.labelGap || 0.25), z], o.label, {
          size: o.labelSize || 0.32, color: o.labelColor, bold: true,
          alpha: o.labelAlpha !== undefined ? o.labelAlpha : Math.min(1, alpha * 1.4),
        });
      }
      if (o.face) {
        // text written on the front face
        this._text([x, y + h / 2, z + hd + 0.02], o.face, { size: o.faceSize || 0.26, color: o.faceColor || "#ffffff", plain: true, alpha });
      }
    }

    _sphere(c, rad, o) {
      const p = this.project(c);
      if (!p) return;
      const r = Math.max(1.5, rad * p.s);
      const rgb = hexToRgb(o.color || this.pal.assistant);
      const alpha = o.alpha === undefined ? 1 : o.alpha;
      this.items.push({
        depth: p.z - 0.001,
        draw: (ctx) => {
          const g = ctx.createRadialGradient(p.x - r * 0.35, p.y - r * 0.35, r * 0.1, p.x, p.y, r);
          g.addColorStop(0, rgba(shadeRgb(rgb, 1.35), alpha));
          g.addColorStop(1, rgba(shadeRgb(rgb, 0.7), alpha));
          ctx.beginPath();
          ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
          ctx.fillStyle = g;
          ctx.fill();
        },
      });
      if (o.label) this._text([c[0], c[1] + rad + 0.22, c[2]], o.label, { size: o.labelSize || 0.24, color: o.labelColor, alpha });
    }

    _line(a, b, o) {
      const pa = this.project(a), pb = this.project(b);
      if (!pa || !pb) return;
      const color = o.color || this.pal.muted;
      const alpha = o.alpha === undefined ? 1 : o.alpha;
      this.items.push({
        depth: o.under ? 1e9 : (pa.z + pb.z) / 2,
        draw: (ctx) => {
          ctx.beginPath();
          ctx.moveTo(pa.x, pa.y);
          ctx.lineTo(pb.x, pb.y);
          ctx.setLineDash(o.dash ? o.dash : []);
          ctx.lineWidth = o.width || 2;
          ctx.strokeStyle = rgba(hexToRgb(color), alpha);
          ctx.stroke();
          ctx.setLineDash([]);
        },
      });
    }

    _arrow(a, b, o) {
      this._line(a, b, o);
      const pa = this.project(a), pb = this.project(b);
      if (!pa || !pb) return;
      const ang = Math.atan2(pb.y - pa.y, pb.x - pa.x);
      const size = (o.head || 10);
      const color = rgba(hexToRgb(o.color || this.pal.muted), o.alpha === undefined ? 1 : o.alpha);
      this.items.push({
        depth: pb.z - 0.002,
        draw: (ctx) => {
          ctx.beginPath();
          ctx.moveTo(pb.x, pb.y);
          ctx.lineTo(pb.x - size * Math.cos(ang - 0.4), pb.y - size * Math.sin(ang - 0.4));
          ctx.lineTo(pb.x - size * Math.cos(ang + 0.4), pb.y - size * Math.sin(ang + 0.4));
          ctx.closePath();
          ctx.fillStyle = color;
          ctx.fill();
        },
      });
    }

    _text(c, str, o) {
      const p = this.project(c);
      if (!p) return;
      const alpha = o.alpha === undefined ? 1 : o.alpha;
      if (alpha <= 0.02) return;
      const px = clamp((o.size || 0.3) * p.s, 9, 26);
      this.texts.push({
        depth: p.z,
        draw: (ctx) => {
          ctx.font = `${o.bold ? "600 " : ""}${px.toFixed(1)}px system-ui, -apple-system, "Segoe UI", sans-serif`;
          ctx.textAlign = "center";
          ctx.textBaseline = "middle";
          ctx.globalAlpha = alpha;
          if (!o.plain) {
            const w = ctx.measureText(str).width + px * 0.8;
            const h = px * 1.45;
            ctx.fillStyle = this.pal.pill;
            const x = p.x - w / 2, y = p.y - h / 2, r = h / 2;
            ctx.beginPath();
            ctx.moveTo(x + r, y);
            ctx.arcTo(x + w, y, x + w, y + h, r);
            ctx.arcTo(x + w, y + h, x, y + h, r);
            ctx.arcTo(x, y + h, x, y, r);
            ctx.arcTo(x, y, x + w, y, r);
            ctx.closePath();
            ctx.fill();
          }
          ctx.fillStyle = o.color || this.pal.ink;
          ctx.fillText(str, p.x, p.y);
          ctx.globalAlpha = 1;
        },
      });
    }

    _paint() {
      const ctx = this.ctx;
      ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
      ctx.fillStyle = this.pal.bg;
      ctx.fillRect(0, 0, this.w, this.h);
      this.items.sort((a, b) => b.depth - a.depth);
      for (const it of this.items) it.draw(ctx);
      this.texts.sort((a, b) => b.depth - a.depth);
      for (const it of this.texts) it.draw(ctx);
    }

    _updateUi(t) {
      const i = this.stepIndex(t);
      if (i !== this._shownStep) {
        this._shownStep = i;
        const s = this.steps[i];
        if (s) {
          this.capTitle.textContent = `${i + 1}/${this.steps.length} · ${s.title}`;
          this.capText.textContent = s.text;
        }
        this.stepEls.forEach((li, j) => (li.className = j === i ? "s3d-step s3d-on" : "s3d-step"));
      }
      if (this.scrub && global.document && global.document.activeElement !== this.scrub) this.scrub.value = String(t);
    }
  }

  global.Scene3D = { Stage, seg, ease, along, pulse, lerp, lerp3, clamp };
})(typeof window !== "undefined" ? window : globalThis);
