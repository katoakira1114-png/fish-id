"use strict";
// 写真から候補を出す（端末内で計算し、写真は送信しない）。
// モデルの作り方と当たる率は train/README.md。app.js の jumpToSearchItem() を使う。

const PhotoId = (() => {
  const MODEL_CACHE = "fish-id-model-v1"; // sw.js と同じ名前にする
  const PAGE = 12;

  let meta = null; // model/labels.json
  let worker = null;
  let loading = null;
  let bitmap = null; // 縮めた写真（canvas）
  let box = null; // 魚を囲んだ枠 {x, y, w, h}（写真に対する 0〜1）
  let probs = null;
  let dropped = new Set();
  let shown = PAGE;
  let seq = 0;
  let ui = null;
  let bySci = null; // 学名 → probs の番号
  let notify = () => {};
  const SERVER_KEY = "fish-id-server"; // {url, key}: 大きいモデルの判定サーバー（server/）。未設定なら端末内だけで判定する

  const esc = (s) =>
    String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

  function buildUi() {
    if (ui) return;
    const panel = document.createElement("section");
    panel.className = "pid-panel hidden";
    panel.setAttribute("aria-label", "写真からの候補");
    panel.innerHTML = `
      <div class="pid-head"><h2 class="section-heading">写真からの候補</h2>
        <button type="button" class="btn btn-text pid-close">閉じる</button></div>
      <div class="pid-stage"><canvas class="pid-canvas"></canvas><div class="pid-box hidden"></div></div>
      <div class="pid-hint"><span>魚を指で囲むと当たりやすくなります</span>
        <button type="button" class="btn btn-text pid-reset hidden">囲みを消す</button></div>
      <p class="pid-status" role="status"></p>
      <p class="pid-net"></p>
      <div class="pid-genera"></div>
      <div class="pid-list"></div>
      <button type="button" class="btn btn-secondary btn-compact pid-more hidden">次の候補を見る</button>
      <button type="button" class="btn btn-text pid-undo hidden"></button>
      <details class="pid-server"><summary>大きいモデル（ネット側）の設定</summary>
        <label>サーバーのURL <input type="url" class="pid-url" placeholder="https://…" autocomplete="off" /></label>
        <label>合言葉 <input type="password" class="pid-key" autocomplete="off" /></label>
        <button type="button" class="btn btn-secondary btn-compact pid-save">保存</button>
        <p>設定すると、端末内の結果をすぐ出したあと、魚の部分の写真をそのサーバーへ送って確かめ直します。空にすると送りません。</p></details>`;
    document.querySelector(".main-container").prepend(panel);
    const q = (c) => panel.querySelector(c);
    ui = {
      panel, canvas: q(".pid-canvas"), stage: q(".pid-stage"), box: q(".pid-box"), reset: q(".pid-reset"),
      status: q(".pid-status"), genera: q(".pid-genera"), list: q(".pid-list"), more: q(".pid-more"), undo: q(".pid-undo"), net: q(".pid-net"),
    };
    q(".pid-close").addEventListener("click", () => panel.classList.add("hidden"));
    ui.reset.addEventListener("click", () => {
      box = null;
      drawBox();
      classify();
    });
    ui.more.addEventListener("click", () => {
      shown += PAGE;
      renderResults();
    });
    const saved = server();
    q(".pid-url").value = saved.url || "";
    q(".pid-key").value = saved.key || "";
    q(".pid-save").addEventListener("click", () => {
      localStorage.setItem(SERVER_KEY, JSON.stringify({ url: q(".pid-url").value.trim().replace(/\/+$/, ""), key: q(".pid-key").value }));
      q(".pid-server").open = false;
      if (bitmap) classify();
    });
    ui.undo.addEventListener("click", () => {
      dropped = new Set();
      renderResults();
    });
    panel.addEventListener("click", onResultClick);
    bindBoxDrag();
  }

  function onResultClick(e) {
    const drop = e.target.closest("[data-drop]");
    if (drop) {
      dropped.add(Number(drop.dataset.drop));
      renderResults();
      return;
    }
    const sp = e.target.closest("[data-sp]");
    const genus = e.target.closest("[data-genus]");
    if (sp) {
      const [sci, , slug] = meta.species[Number(sp.dataset.sp)];
      jumpToSearchItem({ slug, genus: sci.split(" ")[0], sci });
    } else if (genus) {
      jumpToSearchItem({ slug: genus.dataset.slug, genus: genus.dataset.genus });
      document.getElementById("tile-grid")?.scrollIntoView({ behavior: "smooth" });
    }
  }

  function bindBoxDrag() {
    let start = null;
    const at = (e) => {
      const r = ui.canvas.getBoundingClientRect();
      const clamp = (v) => Math.min(1, Math.max(0, v));
      return { x: clamp((e.clientX - r.left) / r.width), y: clamp((e.clientY - r.top) / r.height) };
    };
    ui.canvas.addEventListener("pointerdown", (e) => {
      start = at(e);
      ui.canvas.setPointerCapture(e.pointerId);
    });
    ui.canvas.addEventListener("pointermove", (e) => {
      if (!start) return;
      const p = at(e);
      box = { x: Math.min(start.x, p.x), y: Math.min(start.y, p.y), w: Math.abs(p.x - start.x), h: Math.abs(p.y - start.y) };
      drawBox();
    });
    const end = () => {
      if (!start) return;
      start = null;
      if (!box) return;
      // 触れただけ・小さすぎる枠は囲みとみなさない
      if (box.w * bitmap.width < 40 || box.h * bitmap.height < 40) {
        box = null;
        drawBox();
        return;
      }
      classify();
    };
    ui.canvas.addEventListener("pointerup", end);
    ui.canvas.addEventListener("pointercancel", end);
  }

  function drawBox() {
    ui.box.classList.toggle("hidden", !box);
    ui.reset.classList.toggle("hidden", !box);
    if (!box) return;
    const c = ui.canvas;
    ui.box.style.left = `${c.offsetLeft + box.x * c.offsetWidth}px`;
    ui.box.style.top = `${c.offsetTop + box.y * c.offsetHeight}px`;
    ui.box.style.width = `${box.w * c.offsetWidth}px`;
    ui.box.style.height = `${box.h * c.offsetHeight}px`;
  }

  async function loadMeta() {
    if (!meta) {
      const res = await fetch("./model/labels.json");
      if (!res.ok) throw new Error(`labels ${res.status}`);
      meta = await res.json();
    }
    return meta;
  }

  async function modelIsStored() {
    try {
      const m = await loadMeta();
      const cache = await caches.open(MODEL_CACHE);
      return Boolean(await cache.match(new URL(`./model/${m.model}`, location.href).href));
    } catch (_) {
      return false;
    }
  }

  function startWorker() {
    if (loading) return loading;
    loading = (async () => {
      const m = await loadMeta();
      worker = new Worker("./photo-id-worker.js", { type: "module" });
      await new Promise((resolve, reject) => {
        worker.onerror = (e) => reject(new Error(e.message || "worker"));
        worker.onmessage = ({ data }) => {
          if (data.type === "progress") setStatus(`判定データを読み込み中… ${Math.round(data.ratio * 100)}%`);
          else if (data.type === "ready") resolve();
          else if (data.type === "error") reject(new Error(data.message));
        };
        worker.postMessage({ type: "load", url: new URL(`./model/${m.model}`, location.href).href, bytes: m.bytes });
      });
      worker.onmessage = onWorkerMessage;
    })();
    loading.catch(() => {
      if (worker) worker.terminate();
      worker = null;
      loading = null;
    });
    return loading;
  }

  function onWorkerMessage({ data }) {
    if (data.seq !== seq) return; // 囲み直した後に届いた古い結果
    if (data.type === "error") {
      setStatus(`判定できませんでした（${data.message}）`);
      return;
    }
    probs = data.probs;
    shown = PAGE;
    renderResults();
    askServer(seq);
  }

  function server() {
    try {
      return JSON.parse(localStorage.getItem(SERVER_KEY)) || {};
    } catch (_) {
      return {};
    }
  }

  // 囲んだ部分だけを長辺 672px に縮めて送る（位置情報などの付帯情報は canvas を通すと消える）
  async function askServer(mine) {
    const { url, key } = server();
    if (!url) return;
    ui.net.textContent = "大きいモデルで確かめています…";
    const abort = new AbortController();
    const timer = setTimeout(() => abort.abort(), 60000); // 休止中のサーバーは起きるのに時間がかかる
    try {
      const b = box || { x: 0, y: 0, w: 1, h: 1 };
      const w = b.w * bitmap.width, h = b.h * bitmap.height, s = Math.min(1, 672 / Math.max(w, h));
      const c = document.createElement("canvas");
      c.width = Math.round(w * s);
      c.height = Math.round(h * s);
      const g = c.getContext("2d");
      g.imageSmoothingQuality = "high";
      g.drawImage(bitmap, b.x * bitmap.width, b.y * bitmap.height, w, h, 0, 0, c.width, c.height);
      const blob = await new Promise((ok) => c.toBlob(ok, "image/jpeg", 0.9));
      const res = await fetch(`${url}/identify`, { method: "POST", body: blob, headers: key ? { "X-Key": key } : {}, signal: abort.signal });
      if (!res.ok) throw new Error(res.status === 401 ? "合言葉が違います" : `応答 ${res.status}`);
      const { results } = await res.json();
      if (mine !== seq) return;
      blend(results);
      ui.net.textContent = "✓ 大きいモデルの判定を反映しました";
      renderResults();
    } catch (e) {
      if (mine !== seq) return;
      const why = e.name === "AbortError" ? "時間切れ" : e instanceof TypeError ? "つながりません" : e.message;
      ui.net.textContent = `大きいモデルは使えませんでした（${why}）。端末内の判定を表示しています。`;
    } finally {
      clearTimeout(timer);
    }
  }

  // 大きいモデルを重く見て混ぜる。端末内のモデルが知らない種は候補に足す
  function blend(results) {
    index();
    const mixed = Array.from(probs, (p) => p * 0.25);
    for (const { p, species } of results) {
      if (!bySci.has(species[0])) {
        bySci.set(species[0], meta.species.length);
        meta.species.push(species);
      }
      const i = bySci.get(species[0]);
      while (mixed.length <= i) mixed.push(0);
      mixed[i] += p * 0.75;
    }
    probs = Float32Array.from(mixed);
  }

  function index() {
    if (!bySci) bySci = new Map(meta.species.map((r, i) => [r[0], i]));
    return bySci;
  }

  function probOf(sci) {
    if (!probs) return null;
    const i = index().get(sci);
    return i === undefined || i >= probs.length ? null : probs[i];
  }

  const setStatus = (t) => {
    ui.status.textContent = t;
  };

  // sx,sy,sw,sh を size×size に。大きく縮めるときは半分ずつ縮めて、学習時（PIL）の縮小に近づける
  function crop(sx, sy, sw, sh, size) {
    let src = bitmap;
    while (Math.min(sw, sh) > size * 2) {
      const c = document.createElement("canvas");
      c.width = Math.round(sw / 2);
      c.height = Math.round(sh / 2);
      c.getContext("2d").drawImage(src, sx, sy, sw, sh, 0, 0, c.width, c.height);
      src = c;
      sx = sy = 0;
      sw = c.width;
      sh = c.height;
    }
    const c = document.createElement("canvas");
    c.width = c.height = size;
    const g = c.getContext("2d", { willReadFrequently: true });
    g.imageSmoothingQuality = "high";
    g.drawImage(src, sx, sy, sw, sh, 0, 0, size, size);
    const d = g.getImageData(0, 0, size, size).data;
    const out = new Float32Array(3 * size * size);
    for (let i = 0, n = size * size; i < n; i++)
      for (let k = 0; k < 3; k++) out[k * n + i] = (d[i * 4 + k] / 255 - meta.mean[k]) / meta.std[k];
    return out;
  }

  // 中央の正方形と、全体を正方形に縮めたものの2枚（train/evaluate_views.py で比べて決めた）
  function makeViews() {
    const W = bitmap.width, H = bitmap.height;
    const b = box || { x: 0, y: 0, w: 1, h: 1 };
    const x = b.x * W, y = b.y * H, w = b.w * W, h = b.h * H;
    const s = Math.min(w, h);
    const views = [crop(x + (w - s) / 2, y + (h - s) / 2, s, s, meta.size)];
    if (Math.max(w, h) / s > 1.05) views.push(crop(x, y, w, h, meta.size));
    return views;
  }

  async function classify() {
    if (!bitmap) return;
    const mine = ++seq;
    probs = null;
    dropped = new Set();
    ui.genera.innerHTML = ui.list.innerHTML = "";
    ui.more.classList.add("hidden");
    ui.undo.classList.add("hidden");
    ui.net.textContent = "";
    notify();
    try {
      setStatus("判定データを読み込み中…");
      await startWorker();
      if (mine !== seq) return;
      setStatus("判定中…");
      const views = makeViews();
      worker.postMessage({ type: "run", seq: mine, size: meta.size, views }, views.map((v) => v.buffer));
    } catch (e) {
      if (mine !== seq) return;
      setStatus(navigator.onLine === false
        ? "判定データがまだ保存されていません。電波のある所で一度「写真から候補」を押してください。"
        : `判定データを読み込めませんでした（${e.message}）。もう一度ボタンを押してください。`);
    }
  }

  const pct = (p) => (p >= 0.995 ? "99%" : p >= 0.01 ? `${Math.round(p * 100)}%` : "1%未満");

  function renderResults() {
    ui.undo.textContent = `✕で消した${dropped.size}種を戻す`;
    ui.undo.classList.toggle("hidden", dropped.size === 0);
    const order = Array.from(probs.keys()).filter((i) => !dropped.has(i)).sort((a, b) => probs[b] - probs[a]);
    const genera = new Map();
    for (const i of order) {
      const [sci, , slug, genusJa] = meta.species[i];
      const g = sci.split(" ")[0];
      const cur = genera.get(g) || { g, slug, genusJa, p: 0 };
      cur.p += probs[i];
      genera.set(g, cur);
    }
    const top = [...genera.values()].sort((a, b) => b.p - a.p).slice(0, 6).filter((g, i) => i < 3 || g.p >= 0.02);
    const best = top[0].p;
    setStatus(best >= 0.8 ? "属はかなり絞れています。種は写真を見比べて確かめてください。"
      : best >= 0.4 ? "いくつかの属に割れています。違うものは ✕ で消してください。"
      : "自信の低い判定です。魚を囲み直すか、横から大きく写した写真で試してください。");
    ui.genera.innerHTML = top.map((g) =>
      `<button type="button" class="pid-chip" data-genus="${esc(g.g)}" data-slug="${esc(g.slug)}">${esc(g.genusJa || g.g)} <b>${pct(g.p)}</b></button>`).join("");
    ui.list.innerHTML = order.slice(0, shown).map((i) => {
      const [sci, ja, slug, , region, photo] = meta.species[i];
      const fam = meta.families[slug] || slug;
      return `<div class="pid-item"><button type="button" class="pid-open" data-sp="${i}">
        <img loading="lazy" alt="" src="${esc(photo)}" />
        <span class="pid-name">${esc(ja || sci)}</span><span class="pid-sub">${esc(ja ? sci : "")} ${esc(fam)}${region ? "" : "・日本未記録"}</span>
        <span class="pid-bar"><i style="width:${Math.max(2, probs[i] * 100)}%"></i></span><span class="pid-pct">${pct(probs[i])}</span></button>
        <button type="button" class="pid-drop" data-drop="${i}" aria-label="${esc(ja || sci)}を候補から消す">✕</button></div>`;
    }).join("");
    ui.more.classList.toggle("hidden", order.length <= shown || shown >= 60);
    notify();
  }

  async function setPhoto(file) {
    buildUi();
    seq++;
    box = null;
    probs = null;
    const img = await createImageBitmap(file, { imageOrientation: "from-image" });
    const s = Math.min(1, 1600 / Math.max(img.width, img.height));
    bitmap = document.createElement("canvas");
    bitmap.width = Math.round(img.width * s);
    bitmap.height = Math.round(img.height * s);
    bitmap.getContext("2d").drawImage(img, 0, 0, bitmap.width, bitmap.height);
    img.close();
    ui.canvas.width = bitmap.width;
    ui.canvas.height = bitmap.height;
    ui.canvas.getContext("2d").drawImage(bitmap, 0, 0);
    drawBox();
    // 判定データを保存済みなら、ボタンを押さなくても判定する（初回は通信量が大きいのでボタンで）
    if (await modelIsStored()) start();
  }

  function start() {
    buildUi();
    if (!bitmap) return false;
    ui.panel.classList.remove("hidden");
    drawBox();
    if (probs) return true;
    classify();
    return true;
  }

  function clear() {
    seq++;
    bitmap = box = probs = null;
    if (ui) ui.panel.classList.add("hidden");
    notify();
  }

  async function sizeText() {
    if (await modelIsStored()) return "";
    const m = await loadMeta();
    return `初回だけ約${Math.round((m.bytes + m.runtime_bytes) / 1e6)}MB読み込みます`;
  }

  window.addEventListener("resize", () => ui && drawBox());
  return {
    setPhoto, start, clear, sizeText, probOf,
    hasResult: () => Boolean(probs),
    onChange: (fn) => {
      notify = fn;
    },
  };
})();
