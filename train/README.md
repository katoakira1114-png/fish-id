# 写真判定モデルの作り方と当たる率

| | スマホ内（`app/model/`） | ネット側（`server/`） |
|---|---|---|
| 土台 | ViT-S/16（Google の公開重み、ImageNet-21k） | BioCLIP 2（ViT-L/14、生物の写真で事前学習） |
| 大きさ | 約25MB（ほかに計算ライブラリ15MB） | 約300MB（見込み） |
| 状態 | v1 を組み込み済み | 学習前（ノートと判定サーバーは用意済み） |

## スマホ内モデル v1 の当たる率（2026-12-26）

学習に1枚も入れていない撮影者の写真で測った（iNaturalist の研究用グレード、水中写真が多い）。候補は 3,805種。

| | 1位 | 上位3 | 上位5 | 上位10 |
|---|---|---|---|---|
| 種・全部（18,201枚） | 49.7% | 64.4% | 69.6% | 75.7% |
| 属・全部 | 60.8% | 74.9% | 79.9% | 85.1% |
| 種・日本で撮影（1,802枚） | 37.6% | 53.1% | 59.3% | 67.0% |
| 属・日本で撮影 | 50.4% | 68.7% | 76.2% | 82.7% |

- 上の表は軽量化（int8）前の値。軽量化後は同じ600枚で 1位 45.7→45.5%、上位10 75.3→73.2%。
- 表示する%は実際の当たる率にほぼ合う（80%以上と出た163枚の正解率は88%、20%未満と出た112枚は9%）。
- 日本未記録の種は確率を0.3倍にしている。温度（%の合わせ込み）は評価用写真の半分で決めた。
- 釣った魚を陸で撮った写真での当たる率はまだ測っていない。種名の分かる釣果写真が集まったら測る。
- 学習写真が無い約2,900種は、写真判定の候補に出ない。

## 手順

```
python3 train/fetch_images.py <写真>                      # 約10万枚を取得（3GB）
python3 train/features.py <写真> vit_small_patch16_224.augreg_in21k <重み.npz> s16.npz
python3 train/train_head.py <写真> s16.npz --epochs 15 --save head.npz
python3 train/finetune.py <写真> vit_small_patch16_224.augreg_in21k <重み.npz> head.npz ft.pt --epochs 4
python3 train/evaluate_views.py <写真> ft.pt vit_small_patch16_224.augreg_in21k --save pred.npz
python3 train/export_app_model.py <写真> ft.pt vit_small_patch16_224.augreg_in21k pred.npz v1
```

モデルを替えるときは版（v1）を上げ、`app/sw.js` と `app/photo-id.js` の `MODEL_CACHE` の番号も上げる。

大きいモデルは `fish_big_model.ipynb` を Colab（L4）で開いて「すべてのセルを実行」。`photo_list.csv.gz`（82万枚の番号、`list_photos.py` で作成）から
1種500枚までを使い、大きいモデルとスマホ用の次の版を続けて学習して、ドライブの `fish-id-models` に書き出す。

写真のライセンスは CC0 / CC-BY / CC-BY-NC。NC を含むので、モデルは私的・非営利の利用に限る。
