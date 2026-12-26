#!/usr/bin/env python3
"""学習・評価用の写真を手元に取得する（画像はリポジトリに入れない）。

data/<科>/photos/*.csv の iNaturalist の写真を 500px 版で取り、短辺 256px に縮めて保存する。
撮影者ごとに学習用(train)・評価用(test)へ分けるので、同じ人の連写が両方に入ることはない。

使い方: python3 train/fetch_images.py <保存先>
"""
import concurrent.futures as cf
import csv
import glob
import hashlib
import io
import os
import re
import sys
import time
import urllib.error
import urllib.request

from PIL import Image, ImageOps

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HOST = "https://inaturalist-open-data.s3.amazonaws.com/photos/"
TEST_PERCENT = 20


def split_of(author):
    h = int(hashlib.sha1(author.strip().lower().encode()).hexdigest(), 16)
    return "test" if h % 100 < TEST_PERCENT else "train"


def rows():
    seen = {}
    for path in sorted(glob.glob(os.path.join(ROOT, "data/*/photos/*.csv"))):
        species = os.path.basename(path)[:-4]
        family = path.split(os.sep)[-3]
        with open(path, encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                m = re.match(re.escape(HOST) + r"(\d+)/\w+\.(\w+)", r["url"])
                if not m:
                    continue
                pid = m.group(1)
                # 同じ写真が2種に付いている（複数種が写る）ものは正解が決まらないので除く
                if pid in seen and seen[pid]["species"] != species:
                    seen[pid]["dup"] = True
                    continue
                seen[pid] = dict(
                    id=pid, ext=m.group(2), family=family, species=species,
                    genus=species.split()[0], split=split_of(r["author"]),
                    year=(r["observed_on"] or "")[:4], place=r["place"],
                    context=r["context"], license=r["license"], dup=False)
    return [r for r in seen.values() if not r["dup"]]


def fetch(row, out):
    dst = os.path.join(out, "img", row["id"][-2:], row["id"] + ".jpg")
    if os.path.exists(dst):
        return True
    for attempt in range(4):
        try:
            url = f"{HOST}{row['id']}/medium.{row['ext']}"
            data = urllib.request.urlopen(url, timeout=30).read()
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert("RGB")
            s = 256 / min(im.size)
            if s < 1:
                im = im.resize((round(im.width * s), round(im.height * s)), Image.BICUBIC)
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            im.save(dst + ".tmp", "JPEG", quality=92)
            os.replace(dst + ".tmp", dst)
            return True
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                return False
        except Exception:
            pass
        time.sleep(2 ** attempt)
    return False


def main():
    out = sys.argv[1]
    os.makedirs(out, exist_ok=True)
    todo = rows()
    print(len(todo), "photos", flush=True)
    ok = []
    with cf.ThreadPoolExecutor(48) as ex:
        for i, (r, good) in enumerate(zip(todo, ex.map(lambda r: fetch(r, out), todo))):
            if good:
                ok.append(r)
            if i % 5000 == 0:
                print(i, len(ok), flush=True)
    with open(os.path.join(out, "index.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=[k for k in ok[0] if k != "dup"], extrasaction="ignore")
        w.writeheader()
        w.writerows(ok)
    print("done", len(ok))


if __name__ == "__main__":
    main()
