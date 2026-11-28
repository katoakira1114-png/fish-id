# HANDOVER.md — 日本産・近海産魚類同定アプリ (`fish-id`)

> **リポジトリ**: https://github.com/katoakira1114-png/fish-id （public / GitHub Pages公開中）
> **公開URL**: https://katoakira1114-png.github.io/fish-id/
> **ローカル（Googleドライブ同期）**: `G:\マイドライブ\fish-id`
> **最終更新確認コミット**: `523e5a7` (`main` / PR #46)

---

## 1. 目的と現在の状態・最新バージョン

- **目的**: 日本産魚類および日本近海（台湾・フィリピン北部・韓国・中国沿岸・ロシア沿海州）で記録がある未記録種を対象とした、現場（八重山・釣り場）でも使えるブラウザ版PWAの魚類同定データベース。
- **現在の状態**: **進行中（データベース全科・PWA基盤構築済み、科別説明文と論文根拠の拡充フェーズ）**
- **最新状況（`523e5a7`, PR #46時点）**:
  - `data/species_master.csv`: 計 **6,682種**（区分「日本産」4,256種 / 「近海のみ」2,426種）
  - `app/data/families.json`: 全 **426科・6,683種** の静的JSONを生成済み（`app/data/` 配下に427ファイル）。
  - 説明文（`drafts` 経由で `color_pattern` が埋まっている科）は現在 **3科**:
    - ベラ科 (`labridae`): 239種中 172種（#14）
    - ハタ科 (`epinephelidae`): 86種中 73種（#21）
    - スズメダイ科 (`pomacentridae`): 185種中 56種（初期56種＋PR #44で日本産抜け補完など）
  - Service Worker キャッシュ名（`app/sw.js`）: `APP_CACHE = "fish-id-shell-v9"`, `PHOTO_CACHE = "fish-id-photos-v1"`
  - 直近の運用変更（PR #46, `2026-11-23〜`）:
    - Claudeのクラウド定期実行は停止中（PRレビューとマージはユーザー依頼時に実施）。
    - Antigravity 側の指示をトークン節約版（`tasks/ANTIGRAVITY_LOOP.md`）に変更し、1回あたり最大40種・待機ループ禁止で `task 004` の説明文を順番に進める運用。

---

## 2. フォルダ構成と主要ファイルの役割

```
fish-id/
├── README.md                        # プロジェクト概要・基本分担ルール
├── ROADMAP.md                       # 全体ロードマップと進捗チェックリスト
├── app/                             # GitHub Pages 公開用の静的PWA
│   ├── index.html                   # 科選択・検索・種詳細表示UI
│   ├── app.js                       # クライアントロジック（形質絞り込み・写真表示・要確認バッジ等）
│   ├── style.css                    # モバイル/現場向けスタイル
│   ├── manifest.json                # PWAマニフェスト
│   ├── sw.js                        # Service Worker（APP_CACHE 更新必須）
│   └── data/
│       ├── families.json            # 全426科インデックス（427ファイルのうち1つ）
│       └── <family_slug>.json       # 科別のPWA用データ（426ファイル）
├── data/                            # 元データ・作業用CSV/JSON
│   ├── species_master.csv           # 日本産＋近海種の統合マスター（6,682行）
│   ├── families_summary.csv         # 科別の種数・メタサマリー
│   └── <family_slug>/               # 科別ディレクトリ（例: pomacentridae, labridae, epinephelidae 等）
│       ├── traits.csv               # FishBase v24.07 由来の形質表
│       ├── photo_scores.csv         # IS-Netによる写真鮮明度スコア（存在する場合）
│       ├── drafts.jsonl             # task 004 の1行1種短縮形式メモ
│       ├── drafts/<学名>.json       # 1種1ファイルの同定下書き（出典付き）
│       ├── photos/<学名>.csv        # CCライセンス確認済み写真URL一覧（画像は保存しない）
│       ├── literature/<学名>.json   # OpenAlex / J-STAGE オープンアクセス論文候補
│       └── evidence/<学名>.json     # task 003 で抽出した論文同定根拠
├── scripts/                         # データ生成・ビルド用Pythonスクリプト
│   ├── build_traits.py              # FishBase v24.07 Parquet から traits.csv を生成
│   ├── fetch_gbif_photos.py         # GBIF API から CC0/CC-BY/CC-BY-NC 写真URL一覧を取得
│   ├── worklist.py                  # 説明文未作成種のリスト抽出（トークン節約用）
│   ├── expand_drafts.py             # drafts.jsonl を drafts/<学名>.json に展開
│   ├── score_photos.py              # IS-Net (ONNX) による写真候補の自動スコアリング
│   ├── find_literature.py           # OpenAlex / J-STAGE からのオープンアクセス論文検索
│   └── build_app_data.py            # data/<科>/ を統合し app/data/<科>.json と families.json を生成
└── tasks/                           # AIエージェント向け手順書
    ├── ANTIGRAVITY_LOOP.md          # 現行の Antigravity 用作業順番表・トークン節約指示
    ├── 001-pomacentridae.md         # タスク001形式（詳細JSON下書き）
    ├── 002-training-photos.md       # タスク002形式（釣果優先の学習用写真選定）
    ├── 003-literature-evidence.md   # タスク003形式（OA論文からの同定根拠抽出）
    └── 004-family-drafts.md         # タスク004形式（現行の省トークン版説明文作成）
```

---

## 3. 動かし方（セットアップ・実行・ビルド・デプロイ）

> 前提環境: Windows（PowerShell / Git Bash）、Python 3、GitHub CLI (`gh`)、Googleドライブデスクトップ同期 (`G:\マイドライブ\fish-id`)。一部スクリプト内 docstring は `python3` 表記だが Windows では `python` を使用。

### 3-1. ローカルでのPWA動作確認
GitHub Pages（`https://katoakira1114-png.github.io/fish-id/`）で自動公開されているが、ローカル確認時は静的サーバーで `app/` を配信する（Service Worker や `fetch()` が `file://` では動かないため）。

```powershell
cd G:\マイドライブ\fish-id\app
python -m http.server 8080
# ブラウザで http://localhost:8080 を開く
```

### 3-2. 説明文データの追加・PWA再ビルド手順（`task 004` フロー）
1. **Issue とブランチを切る**:
   ```powershell
   cd G:\マイドライブ\fish-id
   gh issue view <Issue番号>
   git checkout main
   git pull --ff-only origin main
   git checkout -b issue-<Issue番号>
   ```
2. **未作成種リストの確認（最大40種）**:
   ```powershell
   python scripts\worklist.py <科スラグ>
   ```
3. **説明文作成と展開**:
   - 各行の FishBase URL を参照し、`data\<科スラグ>\drafts.jsonl` に1行1種で追記（`sci`, `color`, `marks`, `similar`, `src`）。
   - 1種1ファイルの JSON に展開（既存ファイルは上書きされない）:
     ```powershell
     python scripts\expand_drafts.py <科スラグ>
     ```
4. **PWA用 JSON の再ビルド**:
   ```powershell
   python scripts\build_app_data.py <科スラグ>
   ```
5. **キャッシュバージョン更新**:
   - `app\sw.js` 1行目の `const APP_CACHE = "fish-id-shell-v9";` の番号を `+1` する（例: `v10`）。
6. **PR作成**:
   - `issue-<番号>` を push し、PR本文に `Closes #<番号>`（残種がある場合は `Refs #<番号>`）を記載して PR を作成する。

### 3-3. 形質表・写真・論文候補の一括取得（必要時のみ）
- FishBase 形質表（`duckdb` が必要）:
  ```powershell
  python scripts\build_traits.py <FamilyName>
  # 例: python scripts\build_traits.py --all
  ```
- GBIF 写真URL収集:
  ```powershell
  python scripts\fetch_gbif_photos.py <科スラグ>
  ```
- 写真自動スコアリング（`onnxruntime`, `pillow`, `numpy`, `isnet.onnx` が必要）:
  ```powershell
  python scripts\score_photos.py <科スラグ> --model isnet.onnx
  ```
- オープンアクセス論文候補検索:
  ```powershell
  python scripts\find_literature.py <科スラグ> --limit 10
  ```

### 3-4. デプロイ
- GitHub Pages（`legacy` ビルド、`main` ブランチのルート `/`、HTTPS強制）が有効になっており、`main` へ PR がマージされると自動で `https://katoakira1114-png.github.io/fish-id/` に反映される。

---

## 4. 外部サービスとデータの場所

- **GitHub リポジトリ**: `https://github.com/katoakira1114-png/fish-id`（public）
- **GitHub Pages 公開URL**: `https://katoakira1114-png.github.io/fish-id/`（`app/` へは `.../app/` またはサービス側ルーティング — 公開直下構造は要確認（未確認））
- **ローカル／Googleドライブ**: `G:\マイドライブ\fish-id`
- **参照外部データソース（スクリプトから利用）**:
  - FishBase Parquet v24.07: `https://data.source.coop/cboettig/fishbase/fb/v24.07/parquet/`
  - FishBase Summaryページ: `https://www.fishbase.se/summary/<SpecCode>`
  - GBIF API（CC写真検索・日本/台湾/韓国/フィリピン/中国優先）
  - OpenAlex API (`https://api.openalex.org`) & J-STAGE API (`https://api.jstage.jst.go.jp/searchapi/do`)
  - 標準和名照合: 日本産魚類全種目録（本村, 2026） / 日本産魚類検索 第三版（中坊, 2013）等
- **除外した大きなファイル**: なし（このリポジトリ自体が元々Git管理下であり、画像バイナリを保存しない設計のため容量は軽量）。

---

## 5. 必要なシークレット

- **リポジトリ・外部APIともにシークレット不要**（FishBase / GBIF / OpenAlex / J-STAGE はすべて認証キー不要の公開API・公開データセット）。
- Git / PR 操作にはローカルPCの `gh` CLI 認証（`katoakira1114-png`）を使用する。

---

## 6. 設計上の決定事項と理由

1. **画像バイナリをリポジトリに入れない設計**:
   - 容量肥大と著作権トラブルを防ぐため、`data/<科>/photos/<学名>.csv` には許可されたライセンス（**`CC0` / `CC-BY` / `CC-BY-NC` のみ**、`by-sa`/`by-nd`/`by-nc-sa`/`by-nc-nd` は除外）の写真 **URLと出典メタデータのみ** を保持し、画像はクライアント側から直接読み込む（Service Worker 側で `PHOTO_CACHE` キャッシュ）。
2. **データパイプラインの2段階分離**:
   - 形質表（FishBase Parquet）と写真URL一覧（GBIF API）は機械的に全426科を一括生成済み（`build_traits.py`, `fetch_gbif_photos.py`）。
   - 現場向けの簡潔な日本語解説・識別点（`drafts`）は `task 004` で釣果の多い重要科から段階的に埋める方式。`families.json` は「説明文がある科を先頭に、残りは種数降順」でソートされる。
3. **トークン節約ルール（PR #46 / `2026-11-23` 変更）**:
   - ポーリング（レビュー待ち・定期ループ）を廃止し、1作業1ブランチ最大40種でPRを出して停止する。`species_master.csv`（1.1MB）や `app/data/*.json` をLLMに直接読ませず、`worklist.py` を使う。
4. **誤同定種の明示的除外**:
   - `Abudefduf saxatilis`（大西洋種）、`Amphiprion bicinctus`（紅海種）はGBIF上の八重山記録が誤同定とみられるため除外済み（`README.md`, 2026-11-21）。

---

## 7. やりかけの作業・次のタスク・既知の問題・未確認点

### オープン中の GitHub Issue（すべて `antigravity` ラベル付き・全14件）
`tasks/ANTIGRAVITY_LOOP.md` の順番表による優先順位は次のとおり:
1. **#36**: 説明文: タイ・フエフキ・イサキ・イトヨリ（task 004）
2. **#35**: 説明文: メバル・カサゴ・コチ・アイナメ（task 004）
3. **#38**: 説明文: サバ・カマス・ボラ・キス・スズキ（task 004）
4. **#37**: 説明文: フグ・カワハギ・モンガラ・ハコフグ・ハリセンボン（task 004）
5. **#25 / #26**: アジ科 (#25)・フエダイ科 (#26) — 写真一覧は作成済みのため説明文のみ作成
6. **#39 → #40 → #41 → #42 → #43**: 残りの海産重要科の task 004 説明文（ヒメジ等 → ブダイ等 → チョウチョウウオ等 → ヒラメ・カレイ等 → ウツボ・サメ・エイ等）
7. **保留中（明示指示があるまで触らない）**:
   - **#27**: 写真からの候補出し v1（属レベル、端末内 ONNX 等）
   - **#29**: 写真からの候補出し: 高精度版（PC/クラウド）
   - **#31**: ハタ科: オープンアクセス論文から同定根拠を集める（task 003）

### 未確認の点・注意点
- （未確認）公開URL `https://katoakira1114-png.github.io/fish-id/` のルートに `index.html` が無い（アプリ実体は `app/index.html` 配下）ため、実際のアクセスパスが `/fish-id/app/` であるか、ルートリダイレクト設定があるかは本番アクセス未確認。
- （未確認）`species_master.csv` は 6,682行だが `app/data/families.json` の合計 `species_count` は 6,683種となっている（1種差分の原因未確認）。
- ローカルリポジトリ上に過去の作業用ブランチ（`issue-4`, `issue-7`, `issue-8`, `issue-13`, `issue-17`, `issue-18`, `task-001-pomacentridae`, `task-002-photos`）が残っている（クリーンな状態だが、今後の作業時は必ず最新 `main` から `issue-<番号>` を切ること）。

---

## 8. 会話ベース・非明文化の好み／引き継ぎ前提

- **ポーリング・無限自動ループは禁止**: 以前は Claude の定期監視や5分おき待機運用を試みていたが、トークン消費過多のため `2026-11-23` 以降は厳禁となった。「ユーザーが『続き』と言ったときに1 Issue だけ進めて PR を出し止まる」のが現行合意。
- **用途優先順位**: 八重山（石垣島・西表島）での実際の釣り・採集現場での視認同定が最優先。学術的な細部よりも、釣り上げた個体のパッと見の特徴（体色、斑紋、尾鰭・背鰭の形、歯・口）を優先する。ハゼ科（645種）など釣り対象外の微小魚は後回し。
- 本ハンドオーバー作業中は `Googleドライブ (G:\マイドライブ\fish-id)` 上で `issue-17` ブランチのまま古い状態だったものを `main`（`523e5a7`, PR #46）へ fast-forward 同期済み。

---

## 9. このプロジェクトの絶対ルール

1. **1 Issue = 1 ブランチ (`issue-<番号>`) = 1 Pull Request**。`main` へ直接 push しない（今回の `HANDOVER.md` 追加のみ例外）。
2. **画像バイナリを Git リポジトリに絶対にコミットしない**。URLと出典メタデータのみ管理する。
3. **ライセンス厳守**: 写真は **`CC0` / `CC-BY` / `CC-BY-NC` のみ**（SA・ND付きは除外）。
4. **推測禁止・出典必須**: FishBase等に記述が無い種は推測で埋めずスキップする。`drafts/<学名>.json` 等すべての値に出典を明記する。
5. **再ビルドとキャッシュ更新をワンセットにする**: 科データを更新したら同じ PR 内で必ず `python scripts/build_app_data.py <科スラグ>` を実行し、`app/sw.js` の `APP_CACHE` バージョン番号を `+1` する。
6. **`tasks/ANTIGRAVITY_LOOP.md` の除外ルール**: `data/species_master.csv` や `app/data/*.json` を丸ごとコンテキストに読み込まない。最大40種/回を守る。
