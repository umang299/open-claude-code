# 3D explainer animations

Interactive 3D animations of the parts of occ that are hardest to picture from text. Open
[`index.html`](index.html) (or any page below) by double-clicking: they run in any browser, offline,
with no install.

| Page | Explains | Related docs |
|---|---|---|
| [agent-loop.html](agent-loop.html) | One turn: history to the model, streamed tool-call fragments, permission, the tool run, the history growing, the stop rules | [occ/agent](../../occ/agent/README.md), [occ/llm](../../occ/llm/README.md) |
| [prompt-cache.html](prompt-cache.html) | Why the history must be append-only: the server's prompt cache, and the cost of editing an earlier message | [MODEL-SERVING.md](../MODEL-SERVING.md) |
| [permissions.html](permissions.html) | The nine gates of a tool call, with three calls taking three routes | [SECURITY.md](../SECURITY.md) |
| [process-tree.html](process-tree.html) | Why Ctrl+C waited for the command, and why `taskkill /T` needed a job object | [occ/tools](../../occ/tools/README.md#run_command-internals) |
| [vram.html](vram.html) | F16 vs Q8_0, the KV cache for 16K/32K, and a GPU memory overflow | [MODEL-SERVING.md](../MODEL-SERVING.md) |

**Controls:** drag to orbit · wheel to zoom · double-click to reset the view · Space to play or pause ·
←/→ to step · click a step in the list to jump. A link can open a page paused at a moment:
`agent-loop.html#step=4` or `vram.html#t=21`.

## How they are built

- `lib/scene3d.js`: a small hand-written 3D engine (about 550 lines): a perspective camera that
  orbits a target, boxes with simple lighting, spheres, lines, arrows and text labels, depth-sorted
  and drawn on a 2D canvas; plus the timeline, captions and controls. It also follows the light/dark
  colour scheme and `prefers-reduced-motion` (no auto-rotation).
- `lib/scene3d.css`: the page layout.
- Each page: an HTML shell with a short explanation and links, and one inline script that creates a
  `Scene3D.Stage`.

There are no dependencies, no build step and no network access. Scripts are loaded with classic
`<script>` tags because browsers block ES modules on `file://` URLs.

## Adding or changing a scene

```js
new Scene3D.Stage({
  mount: document.getElementById("app"),
  duration: 30,                                   // seconds; the timeline loops
  camera: { yaw: -0.4, pitch: 0.4, dist: 13, target: [0, 1.5, 0] },
  steps: [ { t: 0, title: "…", text: "…" }, … ],  // captions, in time order
  draw(r, t, pal) {                               // called every frame
    r.floor(8);
    r.box(x, y, z, w, h, d, { color: pal.assistant, label: "occ", glow: 0.3 });
    r.sphere(x, y, z, radius, { color: pal.tool, label: "result" });
    r.arrow([x1, y1, z1], [x2, y2, z2], { color: pal.muted });
    r.text(x, y, z, "label", { size: 0.25, bold: true });
  },
});
```

Rules:
- **`draw` must depend only on `t`** (use `Scene3D.seg`, `ease`, `along`, `pulse`), so pausing,
  scrubbing, stepping and `#t=` links all work.
- `box(x, y, z, …)` takes the centre of the **bottom** face; y is up.
- Use palette roles (`pal.user`, `assistant`, `tool`, `system`, `server`, `danger`, `ok`, `cached`,
  `warn`, `muted`), not hard-coded colours, so both themes work.
- Keep facts in step with the docs: the captions quote real function names and measured numbers.
- Check it in two ways:
  1. **Headless:** `node docs/animations/lib/smoke-test.js docs/animations/*.html` runs the engine and each
     scene in Node with a mocked canvas, renders every frame of the timeline and a full orbit, and
     checks the steps are in order. It catches script errors and bad numbers (NaN positions).
  2. **By eye:** open the page with `#step=N` for each step. For screenshots without opening a window,
     Edge can run headless:
     `msedge --headless=new --screenshot=out.png --window-size=1280,900 "file:///D:/open-claude-code/docs/animations/vram.html#step=6"`.
