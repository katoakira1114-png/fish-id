#!/usr/bin/env python3
"""学習したモデルを、アプリ用の app/model/（int8 の ONNX と labels.json）に書き出す。

確率が実際の当たる率に近づくよう、評価用写真の半分で温度を合わせる。
日本未記録（近海のみ）の種は確率を下げて出す（--near、evaluate_views.py で比べた値）。
使い方: python3 train/export_app_model.py <写真フォルダ> <finetuneの出力.pt> <timmのモデル名> <evaluate_viewsの予測.npz> <版>
"""
import argparse
import glob
import json
import math
import os
import tempfile

import numpy as np
import torch
from onnxruntime.quantization import QuantType, quantize_dynamic

from evaluate_views import ROOT, load_net, region_of
from features import load_rows


def temperature_of(logits, y):
    """評価用写真の半分だけを使い、確率が実際の当たる率に近づく温度を選ぶ。"""
    logits, y = logits[::2], y[::2]
    best = None
    for t in np.arange(0.5, 2.51, 0.05):
        p = (logits / t).softmax(2).mean(1)
        nll = -p.gather(1, y[:, None]).clamp(min=1e-9).log().mean().item()
        if best is None or nll < best[0]:
            best = (nll, float(t))
    return best[1]


def near_bias(species, region, near):
    return torch.tensor([0.0 if region.get(s) == "日本産" else math.log(near) for s in species])


def to_int8(model, size, path):
    for m in model.modules():
        if hasattr(m, "fused_attn"):
            m.fused_attn = False
    tmp = os.path.join(tempfile.gettempdir(), os.path.basename(path) + ".fp32")
    torch.onnx.export(model, (torch.zeros(1, 3, size, size),), tmp, input_names=["image"], output_names=["logits"],
                      opset_version=17, dynamo=False)
    quantize_dynamic(tmp, path, weight_type=QuantType.QInt8, per_channel=True, op_types_to_quantize=["MatMul", "Gemm"])
    os.remove(tmp)


class AppNet(torch.nn.Module):
    def __init__(self, net, temperature, bias):
        super().__init__()
        self.net, self.t = net, temperature
        self.register_buffer("bias", bias)

    def forward(self, image):
        return self.net(image) / self.t + self.bias


def species_info():
    info, families = {}, {}
    for path in glob.glob(os.path.join(ROOT, "app/data/*.json")):
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        if "species" not in d or "family_slug" not in d:
            continue
        families[d["family_slug"]] = d["family_ja"] or d["family"]
        for s in d["species"]:
            url = ((s.get("photo") or {}).get("url") or "").replace("/large.", "/medium.")
            info[s["scientific_name"]] = [s["ja_name"] or "", d["family_slug"], s["genus_ja"] or "", url]
    return info, families


def main():
    ap = argparse.ArgumentParser()
    for k in ("root", "ckpt", "name", "preds", "version"):
        ap.add_argument(k)
    ap.add_argument("--near", type=float, default=0.3)
    a = ap.parse_args()
    net, species, cfg = load_net(a.ckpt, a.name)
    z = np.load(a.preds)
    rows = {r["id"]: r for r in load_rows(a.root)}
    lab = {str(s): i for i, s in enumerate(z["species"])}
    t = temperature_of(torch.from_numpy(z["logits"].astype(np.float32)),
                       torch.tensor([lab[rows[str(i)]["species"]] for i in z["id"]]))
    print("temperature", t)
    region = region_of()
    size = cfg["input_size"][-1]
    out = os.path.join(ROOT, "app/model")
    os.makedirs(out, exist_ok=True)
    name = f"fish-{a.version}.onnx"
    to_int8(AppNet(net, t, near_bias(species, region, a.near)).eval(), size, os.path.join(out, name))
    info, families = species_info()
    missing = [s for s in species if s not in info]
    if missing:
        raise SystemExit(f"アプリのデータに無い種: {missing[:5]} ほか {len(missing)}")
    rows = []
    for s in species:
        ja, slug, genus_ja, url = info[s]
        rows.append([s, ja, slug, genus_ja, int(region.get(s) == "日本産"), url])
    used = {r[2] for r in rows}
    vendor = os.path.join(ROOT, "app/vendor/ort")
    meta = dict(model=name, bytes=os.path.getsize(os.path.join(out, name)),
                runtime_bytes=sum(os.path.getsize(os.path.join(vendor, f)) for f in os.listdir(vendor)),
                size=size, mean=list(cfg["mean"]), std=list(cfg["std"]),
                families={k: v for k, v in sorted(families.items()) if k in used}, species=rows)
    with open(os.path.join(out, "labels.json"), "w", encoding="utf-8") as f:
        json.dump(meta, f, ensure_ascii=False, separators=(",", ":"))
    print(name, meta["bytes"], "bytes", len(rows), "species")


if __name__ == "__main__":
    main()
