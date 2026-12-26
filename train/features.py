#!/usr/bin/env python3
"""土台モデルで写真の特徴ベクトルを計算して保存する（CPU で動く）。

使い方: python3 train/features.py <写真フォルダ> <timmのモデル名> <重みファイル> <出力.npz> [種の間引き数]
"""
import csv
import os
import random
import sys

import numpy as np
import timm
import torch
from PIL import Image


class Photos(torch.utils.data.Dataset):
    """短辺を基準に中央の正方形を切り出す。アプリ側（app/photo-id.js）と同じ前処理にすること。"""

    def __init__(self, root, rows, size, mean, std):
        self.root, self.rows, self.size = root, rows, size
        self.mean = torch.tensor(mean).view(3, 1, 1)
        self.std = torch.tensor(std).view(3, 1, 1)

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, i):
        pid = self.rows[i]["id"]
        im = Image.open(os.path.join(self.root, "img", pid[-2:], pid + ".jpg"))
        w, h = im.size
        s = min(w, h)
        x0, y0 = (w - s) // 2, (h - s) // 2
        im = im.resize((self.size, self.size), Image.BICUBIC, box=(x0, y0, x0 + s, y0 + s))
        x = torch.from_numpy(np.asarray(im).copy()).permute(2, 0, 1).float() / 255
        return (x - self.mean) / self.std


def load_rows(root, limit=0):
    with open(os.path.join(root, "index.csv"), encoding="utf-8") as f:
        rows = list(csv.DictReader(f))
    if limit:
        species = sorted({r["species"] for r in rows})
        keep = set(random.Random(0).sample(species, limit))
        rows = [r for r in rows if r["species"] in keep]
    return rows


def build(name, weights):
    model = timm.create_model(name, pretrained=False, num_classes=0)
    if weights.endswith(".npz"):  # Google の公開重み（JAX 形式）
        model.load_pretrained(weights)
    else:
        timm.models.load_checkpoint(model, weights)
    return model.eval()


def main():
    root, name, weights, out = sys.argv[1:5]
    rows = load_rows(root, int(sys.argv[5]) if len(sys.argv) > 5 else 0)
    model = build(name, weights)
    cfg = model.pretrained_cfg
    ds = Photos(root, rows, cfg["input_size"][-1], cfg["mean"], cfg["std"])
    feats = []
    with torch.inference_mode(), torch.autocast("cpu", torch.bfloat16):
        for i, x in enumerate(torch.utils.data.DataLoader(ds, batch_size=64, num_workers=1)):
            feats.append(model(x).float().numpy().astype(np.float16))
            if i % 100 == 0:
                print(i * 64, "/", len(rows), flush=True)
    np.savez(out, f=np.concatenate(feats), id=[r["id"] for r in rows])


if __name__ == "__main__":
    main()
