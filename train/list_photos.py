#!/usr/bin/env python3
"""学習用に、GBIF 経由で iNaturalist の研究用グレードの写真番号を種ごとに最大 900 枚集める。

写真そのものではなく番号だけの一覧 train/photo_list.csv.gz を作る（1行 = 写真番号, 拡張子, 種, 国, 分け方）。
撮影者で学習用・評価用を分けるのは fetch_images.py と同じ。番号から https://www.inaturalist.org/photos/<番号> で
撮影者とライセンス（CC0 / CC-BY / CC-BY-NC のみ）を確かめられる。
"""
import concurrent.futures as cf
import csv
import gzip
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request

from fetch_images import ROOT, split_of

INAT = "50c9509d-22c7-4a22-a47d-8c48425ef4a7"
PAGE = 300


def get(params):
    url = "https://api.gbif.org/v1/occurrence/search?" + urllib.parse.urlencode(params, doseq=True)
    for i in range(6):
        try:
            with urllib.request.urlopen(url, timeout=90) as r:
                return json.load(r)
        except Exception:  # noqa: BLE001  混雑時は待って取り直す
            time.sleep(2 ** i)
    raise RuntimeError(url)


def photos_of(species):
    q = dict(datasetKey=INAT, mediaType="StillImage", scientificName=species, limit=PAGE,
             license=["CC0_1_0", "CC_BY_4_0", "CC_BY_NC_4_0"])
    first = get(q)
    pages = [first]
    # 新しい順に偏らないよう、真ん中と最後のページも取る
    n = min(first["count"], 100000)
    offsets = [o for o in (PAGE, 2 * PAGE) if o < n] if n <= 3 * PAGE else [n // 2, n - PAGE]
    pages += [get({**q, "offset": o}) for o in offsets]
    out = {}
    for o in (o for p in pages for o in p["results"]):
        if o.get("species") != species and not o.get("scientificName", "").startswith(species):
            continue
        for m in o.get("media", [])[:2]:  # 1記録2枚まで（連写だらけにしない）
            hit = re.search(r"inaturalist-open-data\.s3\.amazonaws\.com/photos/(\d+)/\w+\.(\w+)", m.get("identifier") or "")
            lic = (m.get("license") or "").lower()
            if not hit or "nd" in lic.split("/licenses/")[-1] or "sa" in lic.split("/licenses/")[-1]:
                continue
            who = m.get("rightsHolder") or m.get("creator") or o.get("recordedBy") or ""
            out[hit.group(1)] = (hit.group(1), hit.group(2), species, o.get("countryCode") or "", split_of(who))
    return list(out.values())


def main():
    with open(os.path.join(ROOT, "data/species_master.csv"), encoding="utf-8-sig") as f:
        names = sorted({r["学名"] for r in csv.DictReader(f)})
    rows, failed = [], []
    with cf.ThreadPoolExecutor(12) as ex:
        jobs = {ex.submit(photos_of, s): s for s in names}
        for i, j in enumerate(cf.as_completed(jobs)):
            try:
                rows += j.result()
            except Exception as e:  # noqa: BLE001
                failed.append(jobs[j])
                print("!", jobs[j], str(e)[:80], file=sys.stderr)
            if i % 500 == 0:
                print(i, len(rows), flush=True)
    owner = {}
    for r in rows:
        owner.setdefault(r[0], set()).add(r[2])
    rows = sorted((r for r in rows if len(owner[r[0]]) == 1), key=lambda r: (r[2], int(r[0])))
    with gzip.open(os.path.join(ROOT, "train/photo_list.csv.gz"), "wt", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["id", "ext", "species", "country", "split"])
        w.writerows(rows)
    print(len(rows), "photos", len({r[2] for r in rows}), "species; failed", len(failed))


if __name__ == "__main__":
    main()
