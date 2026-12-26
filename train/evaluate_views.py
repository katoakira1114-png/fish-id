#!/usr/bin/env python3
"""アプリと同じ判定（切り出し方の組み合わせ・日本産の優先）で、評価用写真の当たる率を出す。

評価用写真は、学習に1枚も入っていない撮影者のものだけ。
使い方: python3 train/evaluate_views.py <写真フォルダ> <finetuneの出力.pt> <timmのモデル名> [枚数] [--save 予測.npz]
"""
import argparse
import csv
import json
import os
import random

import numpy as np
import timm
import torch
from PIL import Image

from features import load_rows
from finetune import Net
from train_head import evaluate

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def boxes(w, h):
    s = min(w, h)
    return {"center": ((w - s) / 2, (h - s) / 2, (w + s) / 2, (h + s) / 2), "whole": (0, 0, w, h)}


def region_of():
    with open(os.path.join(ROOT, "data/species_master.csv"), encoding="utf-8-sig") as f:
        return {r["学名"]: r["区分"] for r in csv.DictReader(f)}


def load_net(path, name):
    ck = torch.load(path)
    body = timm.create_model(name, pretrained=False, num_classes=0)
    n, d = ck["net"]["head.weight"].shape
    net = Net(body, torch.zeros(n, d), torch.zeros(n))
    net.load_state_dict(ck["net"])
    return net.eval(), ck["species"], body.pretrained_cfg


class Views(torch.utils.data.Dataset):
    def __init__(self, root, rows, cfg):
        self.root, self.rows, self.size = root, rows, cfg["input_size"][-1]
        self.mean = torch.tensor(cfg["mean"]).view(3, 1, 1)
        self.std = torch.tensor(cfg["std"]).view(3, 1, 1)

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, i):
        pid = self.rows[i]["id"]
        im = Image.open(os.path.join(self.root, "img", pid[-2:], pid + ".jpg"))
        out = []
        for box in boxes(*im.size).values():
            v = im.resize((self.size, self.size), Image.BICUBIC, box=box)
            v = torch.from_numpy(np.asarray(v).copy()).permute(2, 0, 1).float() / 255
            out.append((v - self.mean) / self.std)
        return torch.stack(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("ckpt")
    ap.add_argument("name")
    ap.add_argument("n", type=int, nargs="?", default=0)
    ap.add_argument("--save")
    a = ap.parse_args()
    net, species, cfg = load_net(a.ckpt, a.name)
    known = set(species)
    rows = [r for r in load_rows(a.root) if r["split"] == "test" and r["species"] in known]
    if a.n:
        rows = random.Random(1).sample(rows, min(a.n, len(rows)))
    logits = []
    with torch.inference_mode(), torch.autocast("cpu", torch.bfloat16):
        for x in torch.utils.data.DataLoader(Views(a.root, rows, cfg), batch_size=32, num_workers=1):
            logits.append(net(x.flatten(0, 1)).float().view(len(x), 2, -1))
    logits = torch.cat(logits)
    if a.save:
        np.savez(a.save, logits=logits.numpy().astype(np.float16), id=[r["id"] for r in rows], species=species)
    report(logits, rows, species, load_rows(a.root))


def report(logits, rows, species, all_rows, quiet=False):
    region = region_of()
    near = torch.tensor([region.get(s) != "日本産" for s in species])
    everything = list(range(len(rows)))
    japan = [i for i in everything if rows[i]["place"] == "Japan"]
    p = logits.softmax(2)
    variants = {"center": p[:, 0], "whole": p[:, 1], "both": p.mean(1)}
    for f in (0.3, 0.1):
        q = p.mean(1) * torch.where(near, f, 1.0)
        variants[f"both,near x{f}"] = q / q.sum(1, keepdim=True)
    for title, idx in (("all", everything), ("Japan", japan)):
        if not idx:
            continue
        lines = [f"{k:16s} {json.dumps(evaluate(q[idx], rows, species, idx, all_rows))}" for k, q in variants.items()]
        if not quiet:
            print("==", title, len(idx), "photos", *lines, sep="\n")


if __name__ == "__main__":
    main()
