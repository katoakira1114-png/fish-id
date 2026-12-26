// 写真判定の計算だけをする Web Worker（画面を固まらせないため）。写真は端末の外へ出ない。
import * as ort from "./vendor/ort/ort.wasm.min.mjs";

ort.env.wasm.wasmPaths = new URL("./vendor/ort/", import.meta.url).href;
ort.env.wasm.numThreads = self.crossOriginIsolated ? Math.min(4, navigator.hardwareConcurrency || 1) : 1;

let session = null;

async function download(url, totalBytes) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(`model ${res.status}`);
  if (!res.body) return new Uint8Array(await res.arrayBuffer());
  const reader = res.body.getReader();
  const chunks = [];
  let got = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    chunks.push(value);
    got += value.length;
    postMessage({ type: "progress", ratio: Math.min(1, got / totalBytes) });
  }
  const all = new Uint8Array(got);
  let at = 0;
  for (const c of chunks) {
    all.set(c, at);
    at += c.length;
  }
  return all;
}

function softmax(logits) {
  let max = -Infinity;
  for (const v of logits) if (v > max) max = v;
  const out = new Float32Array(logits.length);
  let sum = 0;
  for (let i = 0; i < logits.length; i++) sum += out[i] = Math.exp(logits[i] - max);
  for (let i = 0; i < out.length; i++) out[i] /= sum;
  return out;
}

self.onmessage = async ({ data }) => {
  try {
    if (data.type === "load") {
      if (!session) {
        const bytes = await download(data.url, data.bytes);
        session = await ort.InferenceSession.create(bytes, { executionProviders: ["wasm"] });
      }
      postMessage({ type: "ready" });
    } else if (data.type === "run") {
      // 切り出し方を変えた数枚を1枚ずつ計算し、確率を平均する
      let mean = null;
      for (const view of data.views) {
        const x = new ort.Tensor("float32", view, [1, 3, data.size, data.size]);
        const p = softmax((await session.run({ image: x })).logits.data);
        if (!mean) mean = p;
        else for (let i = 0; i < p.length; i++) mean[i] += p[i];
      }
      for (let i = 0; i < mean.length; i++) mean[i] /= data.views.length;
      postMessage({ type: "result", seq: data.seq, probs: mean }, [mean.buffer]);
    }
  } catch (e) {
    postMessage({ type: "error", seq: data.seq, message: String((e && e.message) || e) });
  }
};
