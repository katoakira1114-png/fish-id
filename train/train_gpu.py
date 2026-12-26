#!/usr/bin/env python3
"""大量の写真で判定モデルを学習する（GPU 用。Colab の fish_big_model.ipynb から呼ぶ）。

--kind big   : BioCLIP 2（ViT-L/14、生物の写真2億枚で事前学習）を魚で追加学習 → ネット側の判定サーバー用
--kind phone : ViT-S/16 を同じ写真で追加学習 → スマホ内の判定用
途中で切れても、同じコマンドで保存先から続きを再開する。評価は学習に入れていない撮影者の写真だけで行う。

使い方: python3 train/train_gpu.py --kind big --photos <写真置き場> --out <保存先> [--per-species 300] [--epochs 4]
"""
import argparse
import csv
import gzip
import json
import math
import os
import random
import time
import urllib.request

import numpy as np
import torch

import fetch_images
from evaluate_views import Views, region_of, report
from finetune import Net, TrainPhotos

ROOT = fetch_images.ROOT
VIT_S = "https://storage.googleapis.com/vit_models/augreg/S_16-i21k-300ep-lr_0.001-aug_light1-wd_0.03-do_0.0-sd_0.0.npz"


def photo_rows(per_species, limit):
    """学習用（photo_list.csv.gz と data/ の一覧）と、評価用（data/ の一覧だけ = スマホ用と同じ写真）。"""
    base = fetch_images.rows()
    test = [r for r in base if r["split"] == "test"]
    test_ids = {r["id"] for r in test}
    by = {}
    for r in base:
        if r["split"] == "train":
            by.setdefault(r["species"], {})[r["id"]] = r
    with gzip.open(os.path.join(ROOT, "train/photo_list.csv.gz"), "rt", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["split"] == "train" and r["id"] not in test_ids:
                by.setdefault(r["species"], {}).setdefault(r["id"], r)
    names = sorted(s for s in by if len(by[s]) >= 3)
    if limit:
        names = sorted(random.Random(0).sample(names, limit))
    train = []
    for s in names:
        # data/ の一覧（日本・近海を優先して選んだもの）は必ず入れ、残りを無作為に足す
        own = [r for r in by[s].values() if "genus" in r]
        more = [r for r in by[s].values() if "genus" not in r]
        random.Random(s).shuffle(more)
        train += (own + more)[:per_species]
    keep = set(names)
    return train, [r for r in test if r["species"] in keep], names


def download(rows, out):
    import concurrent.futures as cf
    good, t = [], time.time()
    with cf.ThreadPoolExecutor(64) as ex:
        for i, (r, ok) in enumerate(zip(rows, ex.map(lambda r: fetch_images.fetch(r, out), rows))):
            if ok:
                good.append(r)
            if i % 20000 == 0:
                print(f"photos {i}/{len(rows)} {time.time() - t:.0f}s", flush=True)
    print("photos ready", len(good), "/", len(rows), flush=True)
    if len(good) < 0.9 * len(rows):
        raise SystemExit("写真の1割以上が取れませんでした。時間をおいて、もう一度実行してください。")
    return good


def build_body(kind, cache):
    """(土台, 出力の次元, 前処理の設定, 学習の浅い順に並べた層のまとまり)"""
    if kind == "phone":
        from features import build
        path = os.path.join(cache, "vit_s.npz")
        if not os.path.exists(path):
            urllib.request.urlretrieve(VIT_S, path + ".part")
            os.replace(path + ".part", path)
        body = build("vit_small_patch16_224.augreg_in21k", path)
        cfg, dim = body.pretrained_cfg, body.num_features
        layers = [[body.patch_embed], *[[b] for b in body.blocks], [body.norm]]
        return body, dim, dict(size=224, mean=cfg["mean"], std=cfg["std"]), layers
    import open_clip
    if kind == "big":
        clip = open_clip.create_model("hf-hub:imageomics/bioclip-2")
    else:  # "try": 重みなしの小さな模型。配管の確認だけに使う
        clip = open_clip.create_model("ViT-B-32", pretrained=None)
    body = clip.visual.float()
    size = body.image_size[0] if isinstance(body.image_size, (tuple, list)) else body.image_size
    blocks = list(body.transformer.resblocks)
    layers = [[body.conv1, body.ln_pre], *[[b] for b in blocks], [body.ln_post]]
    if hasattr(body.transformer, "grad_checkpointing") and kind == "big":
        body.set_grad_checkpointing(True)
    return body, body.output_dim, dict(size=size, mean=open_clip.OPENAI_DATASET_MEAN, std=open_clip.OPENAI_DATASET_STD), layers


def param_groups(net, layers, lr, decay, head_lr):
    groups, seen = [], set()
    for depth, mods in enumerate(layers):
        ps = [p for m in mods for p in m.parameters() if p.requires_grad]
        seen |= {id(p) for p in ps}
        groups.append(dict(params=ps, lr=lr * decay ** (len(layers) - 1 - depth), weight_decay=0.05))
    head = list(net.head.parameters())
    rest = [p for p in net.parameters() if id(p) not in seen and all(p is not h for h in head)]
    groups.append(dict(params=rest, lr=lr * decay ** len(layers), weight_decay=0.0))
    groups.append(dict(params=head, lr=head_lr, weight_decay=0.0))
    return groups


def save(path, obj):
    torch.save(obj, path + ".tmp")
    os.replace(path + ".tmp", path)


def predict(net, rows, photos, cfg, dev, bs):
    ds = Views(photos, rows, dict(input_size=(3, cfg["size"], cfg["size"]), mean=cfg["mean"], std=cfg["std"]))
    out = []
    net.eval()
    with torch.inference_mode(), torch.autocast(dev, torch.bfloat16):
        for x in torch.utils.data.DataLoader(ds, batch_size=bs, num_workers=os.cpu_count()):
            out.append(net(x.flatten(0, 1).to(dev)).float().cpu().view(len(x), 2, -1).half())
    return torch.cat(out).float()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kind", choices=["big", "phone", "try"], required=True)
    ap.add_argument("--photos", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--per-species", type=int, default=300)
    ap.add_argument("--epochs", type=int, default=4)
    ap.add_argument("--batch", type=int, default=128)
    ap.add_argument("--lr", type=float, default=0)
    ap.add_argument("--limit", type=int, default=0, help="試験用: 種の数を絞る")
    ap.add_argument("--save-every", type=int, default=3000)
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    os.makedirs(a.photos, exist_ok=True)
    dev = "cuda" if torch.cuda.is_available() else "cpu"
    torch.backends.cuda.matmul.allow_tf32 = True
    torch.backends.cudnn.allow_tf32 = True

    train, test, names = photo_rows(a.per_species, a.limit)
    print(len(names), "species", len(train), "train", len(test), "test", flush=True)
    good = {r["id"] for r in download(train + test, a.photos)}
    train = [r for r in train if r["id"] in good]
    test = [r for r in test if r["id"] in good]
    lab = {s: i for i, s in enumerate(names)}
    y = [lab[r["species"]] for r in train]

    body, dim, cfg, layers = build_body(a.kind, a.photos)
    net = Net(body, torch.zeros(len(names), dim), torch.zeros(len(names))).to(dev)
    lr = a.lr or {"big": 3e-5, "phone": 2e-4, "try": 1e-4}[a.kind]
    # 分類器の入力は長さ1にそろえてあるので、分類器の学習率は大きめにする
    opt = torch.optim.AdamW(param_groups(net, layers, lr, {"big": 0.8}.get(a.kind, 0.75), 0.05))
    per_epoch = len(train) // a.batch
    total = a.epochs * per_epoch
    sched = torch.optim.lr_scheduler.LambdaLR(
        opt, lambda s: min(1, (s + 1) / min(1000, total / 10)) * 0.5 * (1 + math.cos(math.pi * min(1, s / total))))
    count = torch.bincount(torch.tensor(y), minlength=len(names)).clamp(min=1).float()
    weight = (count.median() / count).sqrt().clamp(0.5, 3.0).to(dev)

    ckpt = os.path.join(a.out, f"{a.kind}.ckpt")
    step = 0
    if os.path.exists(ckpt):
        ck = torch.load(ckpt, map_location="cpu")
        if ck["species"] != names or ck["total"] != total:
            raise SystemExit(f"{ckpt} は別の条件で学習した途中経過です。--out を別のフォルダにしてください。")
        net.load_state_dict(ck["net"])
        opt.load_state_dict(ck["opt"])
        sched.load_state_dict(ck["sched"])
        step = ck["step"]
        print("続きから再開: step", step, flush=True)

    ds = TrainPhotos(a.photos, train, y, cfg["size"], cfg["mean"], cfg["std"])
    t, done, avg = time.time(), 0, None
    net.train()
    while step < total:
        ep = step // per_epoch
        order = torch.randperm(len(train), generator=torch.Generator().manual_seed(ep)).tolist()
        order = order[(step % per_epoch) * a.batch: per_epoch * a.batch]
        dl = torch.utils.data.DataLoader(ds, batch_size=a.batch, sampler=order, num_workers=os.cpu_count(),
                                         pin_memory=dev == "cuda", worker_init_fn=lambda w: random.seed(step * 100 + w))
        for x, t_y in dl:
            with torch.autocast(dev, torch.bfloat16):
                out = net(x.to(dev, non_blocking=True))
            loss = torch.nn.functional.cross_entropy(out.float(), t_y.to(dev), weight=weight, label_smoothing=0.05)
            opt.zero_grad(set_to_none=True)
            loss.backward()
            torch.nn.utils.clip_grad_norm_(net.parameters(), 5.0)
            opt.step()
            sched.step()
            step += 1
            done += 1
            if step % 100 == 0 or step == total:
                v = loss.item()
                avg = v if avg is None else 0.9 * avg + 0.1 * v
                rate = done * a.batch / (time.time() - t)
                print(f"{step}/{total} loss {avg:.3f} {rate:.0f} img/s 残り {(total - step) * a.batch / rate / 3600:.1f} 時間", flush=True)
            if step % a.save_every == 0 or step == total:
                save(ckpt, dict(net=net.state_dict(), opt=opt.state_dict(), sched=sched.state_dict(),
                                step=step, total=total, species=names))

    # 書き出しを先に済ませ、評価で何か起きても学習結果は残るようにする
    if hasattr(body, "set_grad_checkpointing"):
        body.set_grad_checkpointing(False)
    save(os.path.join(a.out, f"{a.kind}.pt"),
         dict(net={k: v.cpu() for k, v in net.state_dict().items()}, species=names, cfg=cfg))
    logits = predict(net, test, a.photos, cfg, dev, a.batch)
    np.savez(os.path.join(a.out, f"{a.kind}_pred.npz"), logits=logits.numpy().astype(np.float16),
             id=[r["id"] for r in test], species=names)
    report(logits, test, names, fetch_images.rows())
    export(net.cpu().float().eval(), logits, test, names, cfg, os.path.join(a.out, f"{a.kind}.onnx"))
    print("完了:", a.out, os.listdir(a.out), flush=True)


def export(net, logits, test, names, cfg, path):
    """温度と日本産の優先を焼き込んだ int8 の ONNX と、名前の一覧を書き出す。"""
    from export_app_model import AppNet, near_bias, species_info, temperature_of, to_int8
    lab = {s: i for i, s in enumerate(names)}
    t = temperature_of(logits, torch.tensor([lab[r["species"]] for r in test]))
    region = region_of()
    to_int8(AppNet(net, t, near_bias(names, region, 0.3)).eval(), cfg["size"], path)
    info = species_info()[0]
    rows = []
    for s in names:
        ja, slug, genus_ja, url = info.get(s, ["", "", "", ""])
        rows.append([s, ja, slug, genus_ja, int(region.get(s) == "日本産"), url])
    with open(path.replace(".onnx", ".json"), "w", encoding="utf-8") as f:
        json.dump(dict(size=cfg["size"], mean=list(cfg["mean"]), std=list(cfg["std"]), species=rows,
                       temperature=t), f, ensure_ascii=False)


if __name__ == "__main__":
    main()
