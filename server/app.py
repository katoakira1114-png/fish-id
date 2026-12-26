"""大きいモデルの判定サーバー。POST /identify に写真（JPEG など）を送ると、候補を確率の高い順に返す。

同じフォルダの model/big.onnx と model/big.json（train/train_gpu.py が書き出す）を使う。写真は保存しない。
環境変数 ACCESS_KEY を設定すると、ヘッダ X-Key が一致する相手だけに答える。
"""
import hmac
import io
import json
import os
from contextlib import asynccontextmanager

import numpy as np
import onnxruntime as ort
from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from PIL import Image, ImageOps

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL = os.environ.get("MODEL", os.path.join(HERE, "model/big"))
KEY = os.environ.get("ACCESS_KEY", "")
MAX_BYTES = 6_000_000
Image.MAX_IMAGE_PIXELS = 50_000_000
state = {}


@asynccontextmanager
async def lifespan(_app):
    with open(MODEL + ".json", encoding="utf-8") as f:
        state["meta"] = json.load(f)
    state["net"] = ort.InferenceSession(MODEL + ".onnx", providers=["CPUExecutionProvider"])
    yield


app = FastAPI(lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["https://katoakira1114-png.github.io", "http://localhost:8080"],
                   allow_methods=["GET", "POST"], allow_headers=["X-Key", "Content-Type"])


def views(im, size):
    """中央の正方形と全体の2枚（app/photo-id.js・train/evaluate_views.py と同じ）。"""
    w, h = im.size
    s = min(w, h)
    boxes = [((w - s) / 2, (h - s) / 2, (w + s) / 2, (h + s) / 2)]
    if max(w, h) / s > 1.05:
        boxes.append((0, 0, w, h))
    return [np.asarray(im.resize((size, size), Image.BICUBIC, box=b)) for b in boxes]


def identify(data):
    meta = state["meta"]
    try:
        im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
    except Exception as e:
        raise HTTPException(400, "写真として読めません") from e
    mean, std = (np.array(meta[k], np.float32)[:, None, None] for k in ("mean", "std"))
    p = 0
    vs = views(im, meta["size"])
    for v in vs:
        x = (v.transpose(2, 0, 1).astype(np.float32) / 255 - mean) / std
        z = state["net"].run(["logits"], {"image": x[None]})[0][0]
        e = np.exp(z - z.max())
        p = p + e / e.sum() / len(vs)
    top = np.argsort(-p)[:100]
    return [dict(p=round(float(p[i]), 5), species=meta["species"][i]) for i in top if p[i] >= 0.0002]


@app.get("/health")
def health():
    return dict(ok=True, species=len(state["meta"]["species"]))


@app.post("/identify")
async def post_identify(request: Request):
    if KEY and not hmac.compare_digest(request.headers.get("x-key", "").encode(), KEY.encode()):
        raise HTTPException(401, "鍵が違います")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_BYTES:
            raise HTTPException(413, "写真が大きすぎます")
    return dict(results=await run_in_threadpool(identify, bytes(data)))
