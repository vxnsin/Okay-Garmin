/* Pixel mosaics: text, images and level meters drawn as tiles with a fine joint.
   Tiles pop in scattered from top left to bottom right, with a short burst of
   blue noise first. One putImageData per frame keeps it cheap. */

const Mosaic = (() => {
  const FONT = {
    A: ".###. #...# #...# ##### #...# #...# #...#",
    B: "####. #...# #...# ####. #...# #...# ####.",
    C: ".###. #...# #.... #.... #.... #...# .###.",
    D: "####. #...# #...# #...# #...# #...# ####.",
    E: "##### #.... #.... ####. #.... #.... #####",
    F: "##### #.... #.... ####. #.... #.... #....",
    G: ".###. #...# #.... #.### #...# #...# .####",
    H: "#...# #...# #...# ##### #...# #...# #...#",
    I: ".###. ..#.. ..#.. ..#.. ..#.. ..#.. .###.",
    J: "..### ...#. ...#. ...#. ...#. #..#. .##..",
    K: "#...# #..#. #.#.. ##... #.#.. #..#. #...#",
    L: "#.... #.... #.... #.... #.... #.... #####",
    M: "#...# ##.## #.#.# #.#.# #...# #...# #...#",
    N: "#...# #...# ##..# #.#.# #..## #...# #...#",
    O: ".###. #...# #...# #...# #...# #...# .###.",
    P: "####. #...# #...# ####. #.... #.... #....",
    Q: ".###. #...# #...# #...# #.#.# #..#. .##.#",
    R: "####. #...# #...# ####. #.#.. #..#. #...#",
    S: ".#### #.... #.... .###. ....# ....# ####.",
    T: "##### ..#.. ..#.. ..#.. ..#.. ..#.. ..#..",
    U: "#...# #...# #...# #...# #...# #...# .###.",
    V: "#...# #...# #...# #...# #...# .#.#. ..#..",
    W: "#...# #...# #...# #.#.# #.#.# #.#.# .#.#.",
    X: "#...# #...# .#.#. ..#.. .#.#. #...# #...#",
    Y: "#...# #...# .#.#. ..#.. ..#.. ..#.. ..#..",
    Z: "##### ....# ...#. ..#.. .#... #.... #####",
    0: ".###. #...# #..## #.#.# ##..# #...# .###.",
    1: "..#.. .##.. ..#.. ..#.. ..#.. ..#.. .###.",
    2: ".###. #...# ....# ...#. ..#.. .#... #####",
    3: "####. ....# ....# .###. ....# ....# ####.",
    4: "...#. ..##. .#.#. #..#. ##### ...#. ...#.",
    5: "##### #.... ####. ....# ....# #...# .###.",
    6: ".###. #.... #.... ####. #...# #...# .###.",
    7: "##### ....# ...#. ..#.. .#... .#... .#...",
    8: ".###. #...# #...# .###. #...# #...# .###.",
    9: ".###. #...# #...# .#### ....# ....# .###.",
    "-": "..... ..... ..... ##### ..... ..... .....",
    ".": "..... ..... ..... ..... ..... .##.. .##..",
    ":": "..... .##.. .##.. ..... .##.. .##.. .....",
    "!": "..#.. ..#.. ..#.. ..#.. ..#.. ..... ..#..",
    "?": ".###. #...# ....# ...#. ..#.. ..... ..#..",
    "/": "....# ....# ...#. ..#.. .#... #.... #....",
    "_": "..... ..... ..... ..... ..... ..... #####",
    " ": "..... ..... ..... ..... ..... ..... .....",
  };
  const FOLD = { Ä: "A", Ö: "O", Ü: "U", ß: "S" };

  const hex = (c) => [parseInt(c.slice(1, 3), 16), parseInt(c.slice(3, 5), 16), parseInt(c.slice(5, 7), 16)];
  const NOISE = ["#2f7bff", "#123a80", "#1d5ad0", "#0a1c40"].map(hex);
  const dpr = () => Math.min(2, window.devicePixelRatio || 1);

  function glyphs(text) {
    const cols = [];
    for (const raw of text.toUpperCase()) {
      const ch = FOLD[raw] || raw;
      const rows = (FONT[ch] || FONT["?"]).split(" ");
      for (let x = 0; x < 5; x++) cols.push(rows.map((r) => r[x] === "#"));
      cols.push(Array(7).fill(false));
    }
    cols.pop();
    return cols;
  }

  /* A tile grid painted into a canvas. cells[y*W+x] = [r,g,b] or null (empty). */
  function Grid(canvas, W, H, opts = {}) {
    const cell = opts.cell || 6;
    const gap = opts.gap ?? 1;
    const r = dpr();
    const px = Math.max(2, Math.round(cell * r));
    canvas.width = W * px;
    canvas.height = H * px;
    canvas.style.width = (W * px) / r + "px";
    canvas.style.height = (H * px) / r + "px";
    const ctx = canvas.getContext("2d");
    const img = ctx.createImageData(canvas.width, canvas.height);
    const empty = hex(opts.empty || "#070b12");
    const g = Math.max(1, Math.round(gap * r));

    function paint(cells) {
      const d = img.data;
      d.fill(0);
      for (let y = 0; y < H; y++) {
        for (let x = 0; x < W; x++) {
          const c = cells[y * W + x] || empty;
          for (let yy = 0; yy < px - g; yy++) {
            let o = ((y * px + yy) * canvas.width + x * px) * 4;
            for (let xx = 0; xx < px - g; xx++, o += 4) {
              d[o] = c[0];
              d[o + 1] = c[1];
              d[o + 2] = c[2];
              d[o + 3] = 255;
            }
          }
        }
      }
      ctx.putImageData(img, 0, 0);
    }
    return { paint, W, H };
  }

  /* Reveal target cells with the scattered pop-in. Returns a stop function. */
  function reveal(grid, target, opts = {}) {
    const { W, H } = grid;
    const spread = opts.spread ?? 900;
    const order = new Float32Array(W * H);
    for (let y = 0; y < H; y++)
      for (let x = 0; x < W; x++)
        order[y * W + x] = ((x / W) * 0.65 + (y / H) * 0.35) * spread + Math.random() * spread * 0.35;
    const start = performance.now() + (opts.delay || 0);
    const cells = new Array(W * H).fill(null);
    let raf = 0;
    let dead = false;
    const frame = (now) => {
      if (dead) return;
      const t = now - start;
      let busy = false;
      for (let i = 0; i < cells.length; i++) {
        const at = order[i];
        if (t < at - 140) {
          cells[i] = null;
          busy = true;
        } else if (t < at) {
          cells[i] = target[i] ? NOISE[(Math.random() * NOISE.length) | 0] : Math.random() < 0.3 ? NOISE[3] : null;
          busy = true;
        } else cells[i] = target[i];
      }
      grid.paint(cells);
      if (busy) raf = requestAnimationFrame(frame);
      else if (opts.done) opts.done();
    };
    raf = requestAnimationFrame(frame);
    return () => {
      dead = true;
      cancelAnimationFrame(raf);
    };
  }

  function text(canvas, str, opts = {}) {
    const cols = glyphs(str);
    const pad = opts.pad ?? 1;
    const W = cols.length + pad * 2;
    const H = 7 + pad * 2;
    const grid = Grid(canvas, W, H, opts);
    const on = hex(opts.color || "#ffffff");
    const accent = hex(opts.accent || "#2f7bff");
    const target = new Array(W * H).fill(null);
    const lit = [];
    cols.forEach((col, x) =>
      col.forEach((v, y) => {
        if (!v) return;
        const i = (y + pad) * W + x + pad;
        // A diagonal blue band through the white letters.
        const band = Math.abs(((x + y * 0.6) % 22) - 11) < 2;
        target[i] = band && opts.band !== false ? accent : on;
        lit.push(i);
      })
    );
    let stop = () => {};
    if (opts.instant) grid.paint(target);
    else stop = reveal(grid, target, opts);

    // Level reaction: lit tiles shift towards blue, empty tiles sparkle.
    function level(l) {
      const cells = target.slice();
      if (l > 0.02) {
        for (const i of lit) if (Math.random() < l * 0.9) cells[i] = accent;
        for (let n = 0; n < l * 40; n++) {
          const i = (Math.random() * cells.length) | 0;
          if (!cells[i]) cells[i] = NOISE[3];
        }
      }
      grid.paint(cells);
    }
    return { stop, level, repaint: () => grid.paint(target) };
  }

  function loadImage(src) {
    return new Promise((res) => {
      const img = new Image();
      img.crossOrigin = "anonymous";
      img.onload = () => res(img);
      img.onerror = () => res(null);
      img.src = src;
    });
  }

  async function image(canvas, src, opts = {}) {
    const W = opts.w || 24;
    const H = opts.h || 24;
    const img = await loadImage(src);
    if (!img) return false;
    const c = document.createElement("canvas");
    c.width = W;
    c.height = H;
    const x = c.getContext("2d", { willReadFrequently: true });
    x.imageSmoothingQuality = "high";
    const ratio = Math.max(W / img.naturalWidth, H / img.naturalHeight);
    const sw = W / ratio;
    const sh = H / ratio;
    x.drawImage(img, (img.naturalWidth - sw) / 2, (img.naturalHeight - sh) / 2, sw, sh, 0, 0, W, H);
    let data;
    try {
      data = x.getImageData(0, 0, W, H).data;
    } catch (e) {
      return false;
    }
    const target = [];
    for (let i = 0; i < W * H; i++) target.push([data[i * 4], data[i * 4 + 1], data[i * 4 + 2]]);
    const grid = Grid(canvas, W, H, opts);
    reveal(grid, target, { spread: 500, ...opts });
    return true;
  }

  /* An equaliser of tile columns. set(level) each tick; it smooths on its own. */
  function meter(canvas, opts = {}) {
    const W = opts.w || 32;
    const H = opts.h || 6;
    const grid = Grid(canvas, W, H, opts);
    const on = hex(opts.color || "#2f7bff");
    const peak = hex("#ffffff");
    const heights = new Float32Array(W);
    let target = 0;
    let raf = 0;
    let last = 0;
    function tick(now) {
      raf = requestAnimationFrame(tick);
      if (now - last < 50) return;
      last = now;
      const cells = new Array(W * H).fill(null);
      for (let x = 0; x < W; x++) {
        const centre = 1 - Math.abs(x - (W - 1) / 2) / W;
        const want = Math.min(1, target * (0.55 + Math.random() * 0.7) * (0.6 + centre * 0.8));
        heights[x] += (want - heights[x]) * 0.45;
        const h = Math.round(heights[x] * H);
        for (let y = 0; y < h; y++) cells[(H - 1 - y) * W + x] = y === h - 1 && h > H * 0.7 ? peak : on;
      }
      grid.paint(cells);
    }
    raf = requestAnimationFrame(tick);
    return {
      set: (l) => (target = Math.min(1, l * 2.2)),
      stop: () => cancelAnimationFrame(raf),
    };
  }

  /* Sparse ASCII field behind everything; a few characters flicker. */
  function noise(el, opts = {}) {
    const chars = opts.chars || " .:-=+*#%";
    let cols = 0;
    let rows = 0;
    let grid = [];
    function build() {
      cols = Math.ceil(el.clientWidth / 8.4) + 1;
      rows = Math.ceil(el.clientHeight / 14) + 1;
      grid = [];
      for (let y = 0; y < rows; y++) {
        let line = "";
        for (let x = 0; x < cols; x++) {
          const n = Math.sin(x * 0.11 + y * 0.07) * Math.cos(y * 0.13 - x * 0.05);
          line += n > 0.55 && Math.random() < 0.6 ? chars[(Math.random() * chars.length) | 0] : Math.random() < 0.015 ? "." : " ";
        }
        grid.push(line);
      }
      el.textContent = grid.join("\n");
    }
    build();
    window.addEventListener("resize", build);
    const id = setInterval(() => {
      if (document.hidden || !grid.length) return;
      const y = (Math.random() * rows) | 0;
      const line = grid[y].split("");
      for (let k = 0; k < 6; k++) line[(Math.random() * cols) | 0] = Math.random() < 0.5 ? " " : chars[(Math.random() * chars.length) | 0];
      grid[y] = line.join("");
      el.textContent = grid.join("\n");
    }, 400);
    return () => clearInterval(id);
  }

  /* Scramble a text element into place, letter by letter. */
  function scramble(el, str, speed = 28) {
    const GL = "░▒▓█<>/\\|=+*#";
    const order = [...str].map((_, i) => i).sort(() => Math.random() - 0.5);
    const on = new Set();
    let k = 0;
    clearInterval(el._scr);
    el._scr = setInterval(() => {
      for (let n = 0; n < 2 && k < order.length; n++) on.add(order[k++]);
      el.textContent = [...str].map((c, i) => (on.has(i) || c === " " ? c : GL[(Math.random() * GL.length) | 0])).join("");
      if (k >= order.length) {
        clearInterval(el._scr);
        el.textContent = str;
      }
    }, speed);
  }

  return { text, image, meter, noise, scramble };
})();
