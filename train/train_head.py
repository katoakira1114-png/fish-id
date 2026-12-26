#!/usr/bin/env python3
"""特徴ベクトルの上に種の分類器を学習し、評価用写真（学習に無い撮影者）で当たる率を測る。

属・科の確率は、その属・科に入る種の確率の合計。
使い方: python3 train/train_head.py <写真フォルダ> <特徴.npz> [--save 出力.npz]
"""
import argparse
import json

import numpy as np
import torch

from features import load_rows


def load(root, path):
    z = np.load(path)
    by_id = {r["id"]: r for r in load_rows(root)}
    rows = [by_id[i] for i in z["id"]]
    f = torch.from_numpy(z["f"].astype(np.float32))
    return rows, torch.nn.functional.normalize(f, dim=1)


def fit(x, y, n, wd, epochs=30, lr=3e-3, seed=0):
    torch.manual_seed(seed)
    head = torch.nn.Linear(x.shape[1], n)
    torch.nn.init.zeros_(head.weight)
    torch.nn.init.zeros_(head.bias)
    scale = 30.0
    opt = torch.optim.AdamW(head.parameters(), lr=lr, weight_decay=wd)
    steps = epochs * (len(x) // 512 + 1)
    sched = torch.optim.lr_scheduler.OneCycleLR(opt, lr, total_steps=steps, pct_start=0.1)
    # 写真の少ない種が埋もれないよう、枚数の平方根で重みをならす
    count = torch.bincount(y, minlength=n).clamp(min=1).float()
    w = (count.median() / count).sqrt().clamp(0.5, 2.0)
    for _ in range(epochs):
        for b in torch.randperm(len(x)).split(512):
            loss = torch.nn.functional.cross_entropy(head(x[b] * scale), y[b], weight=w, label_smoothing=0.05)
            opt.zero_grad()
            loss.backward()
            opt.step()
            if sched.last_epoch < steps - 1:
                sched.step()
    return head.weight.detach() * scale, head.bias.detach()


def group_probs(p, species_group, n):
    return torch.zeros(len(p), n).index_add_(1, species_group, p)


def topk(p, y, ks):
    rank = (p > p.gather(1, y[:, None])).sum(1)
    return {f"top{k}": round((rank < k).float().mean().item() * 100, 1) for k in ks}


def evaluate(p, rows, species, idx, all_rows=None):
    out = {}
    for level, ks in (("species", (1, 3, 5, 10, 20)), ("genus", (1, 3, 5, 10)), ("family", (1, 3, 5))):
        if level == "species":
            q, lab = p, {s: i for i, s in enumerate(species)}
        else:
            of = {r["species"]: r[level] for r in all_rows or rows}
            names = sorted(set(of.values()))
            lab = {s: i for i, s in enumerate(names)}
            q = group_probs(p, torch.tensor([lab[of[s]] for s in species]), len(names))
        out[level] = topk(q, torch.tensor([lab[rows[i][level]] for i in idx]), ks)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("root")
    ap.add_argument("feats")
    ap.add_argument("--wd", type=float, default=0.05)
    ap.add_argument("--epochs", type=int, default=30)
    ap.add_argument("--save")
    a = ap.parse_args()
    rows, x = load(a.root, a.feats)
    tr = [i for i, r in enumerate(rows) if r["split"] == "train"]
    species = sorted({rows[i]["species"] for i in tr})
    lab = {s: i for i, s in enumerate(species)}
    te = [i for i, r in enumerate(rows) if r["split"] == "test" and r["species"] in lab]
    w, b = fit(x[tr], torch.tensor([lab[rows[i]["species"]] for i in tr]), len(species), a.wd, a.epochs)
    p = (x[te] @ w.T + b).softmax(1)
    print(len(species), "species", len(tr), "train", len(te), "test")
    print(json.dumps(evaluate(p, rows, species, te)))
    if a.save:
        np.savez(a.save, w=w.numpy(), b=b.numpy(), species=species)


if __name__ == "__main__":
    main()
