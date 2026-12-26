#!/usr/bin/env python3
"""土台モデルの後ろ側のブロックと種の分類器を、魚の写真で追加学習する（CPU で動く）。

途中経過を毎エポック保存し、同じコマンドで続きから再開する。
使い方: python3 train/finetune.py <写真フォルダ> <timmのモデル名> <重み> <最初の分類器.npz> <出力.pt> [--epochs 3] [--freeze 6]
"""
import argparse
import math
import os
import random
import time

import numpy as np
import torch
from PIL import Image, ImageEnhance

from features import build, load_rows


class TrainPhotos(torch.utils.data.Dataset):
    """切り出す位置・大きさ・縦横比・明るさ・左右を毎回変える。"""

    def __init__(self, root, rows, labels, size, mean, std):
        self.root, self.rows, self.labels, self.size = root, rows, labels, size
        self.mean = torch.tensor(mean).view(3, 1, 1)
        self.std = torch.tensor(std).view(3, 1, 1)

    def __len__(self):
        return len(self.rows)

    def __getitem__(self, i):
        pid = self.rows[i]["id"]
        im = Image.open(os.path.join(self.root, "img", pid[-2:], pid + ".jpg"))
        w, h = im.size
        if random.random() < 0.25:
            box = (0, 0, w, h)  # 全体を正方形に縮める（アプリの2枚目と同じ）
        else:
            area = random.uniform(0.35, 1.0) * w * h
            ratio = math.exp(random.uniform(-0.4, 0.4))
            cw, ch = min(w, math.sqrt(area * ratio)), min(h, math.sqrt(area / ratio))
            x, y = random.uniform(0, w - cw), random.uniform(0, h - ch)
            box = (x, y, x + cw, y + ch)
        im = im.resize((self.size, self.size), Image.BICUBIC, box=box)
        if random.random() < 0.5:
            im = im.transpose(Image.FLIP_LEFT_RIGHT)
        for enhance in (ImageEnhance.Brightness, ImageEnhance.Contrast, ImageEnhance.Color):
            im = enhance(im).enhance(random.uniform(0.7, 1.3))
        x = torch.from_numpy(np.asarray(im).copy()).permute(2, 0, 1).float() / 255
        return (x - self.mean) / self.std, self.labels[i]


class Net(torch.nn.Module):
    def __init__(self, body, w, b):
        super().__init__()
        self.body = body
        self.head = torch.nn.Linear(w.shape[1], w.shape[0])
        self.head.weight.data = torch.as_tensor(w).clone()
        self.head.bias.data = torch.as_tensor(b).clone()

    def forward(self, x):
        f = torch.nn.functional.normalize(self.body(x).float(), dim=1)
        with torch.autocast(x.device.type, enabled=False):  # 低精度だと僅差の候補が同点になる
            return self.head(f)


def main():
    ap = argparse.ArgumentParser()
    for k in ("root", "name", "weights", "head", "out"):
        ap.add_argument(k)
    ap.add_argument("--epochs", type=int, default=3)
    ap.add_argument("--freeze", type=int, default=6)
    ap.add_argument("--lr", type=float, default=5e-5)
    ap.add_argument("--head-lr", type=float, default=1e-2)
    ap.add_argument("--limit", type=int, default=0)
    a = ap.parse_args()

    z = np.load(a.head)
    species = [str(s) for s in z["species"]]
    lab = {s: i for i, s in enumerate(species)}
    rows = [r for r in load_rows(a.root, a.limit) if r["split"] == "train" and r["species"] in lab]
    y = [lab[r["species"]] for r in rows]
    body = build(a.name, a.weights)
    cfg = body.pretrained_cfg
    net = Net(body, z["w"], z["b"])
    for m in [body.patch_embed, *body.blocks[:a.freeze]]:
        m.requires_grad_(False)
    body.pos_embed.requires_grad_(False)
    body.cls_token.requires_grad_(False)
    groups = [dict(params=[p for p in body.parameters() if p.requires_grad], lr=a.lr, weight_decay=0.05),
              dict(params=net.head.parameters(), lr=a.head_lr, weight_decay=0.0)]
    opt = torch.optim.AdamW(groups)
    bs = 64
    steps = a.epochs * (len(rows) // bs)
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min(1, (s + 1) / 200) * 0.5 * (1 + math.cos(math.pi * min(1, s / steps))))
    count = torch.bincount(torch.tensor(y), minlength=len(species)).clamp(min=1).float()
    cw = (count.median() / count).sqrt().clamp(0.5, 2.0)

    first = 0
    if os.path.exists(a.out):
        ck = torch.load(a.out)
        if ck["epoch"] < a.epochs:
            net.load_state_dict(ck["net"])
            opt.load_state_dict(ck["opt"])
            sched.load_state_dict(ck["sched"])
        first = ck["epoch"]
    for ep in range(first, a.epochs):
        random.seed(ep)
        torch.manual_seed(ep)
        dl = torch.utils.data.DataLoader(TrainPhotos(a.root, rows, y, cfg["input_size"][-1], cfg["mean"], cfg["std"]),
                                         batch_size=bs, shuffle=True, drop_last=True, num_workers=1)
        t, avg = time.time(), None
        for i, (x, t_y) in enumerate(dl):
            with torch.autocast("cpu", torch.bfloat16):
                out = net(x)
            loss = torch.nn.functional.cross_entropy(out.float(), t_y, weight=cw, label_smoothing=0.05)
            opt.zero_grad()
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 5.0)
            opt.step()
            sched.step()
            avg = loss.item() if avg is None else 0.98 * avg + 0.02 * loss.item()
            if i % 100 == 0:
                print(f"epoch {ep} {i * bs}/{len(rows)} loss {avg:.3f} {(i + 1) * bs / (time.time() - t):.0f} img/s", flush=True)
        torch.save(dict(net=net.state_dict(), opt=opt.state_dict(), sched=sched.state_dict(), epoch=ep + 1,
                        species=species), a.out + ".tmp")
        os.replace(a.out + ".tmp", a.out)
        print("saved epoch", ep + 1, flush=True)


if __name__ == "__main__":
    main()
