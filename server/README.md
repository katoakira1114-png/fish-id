# 大きいモデルの判定サーバー

`POST /identify` に写真を送ると、候補を確率の高い順に返す。写真は保存しない。

1. Colab で学習した `big.onnx` と `big.json` を `server/model/` に置く（リポジトリには入れない）。
2. 手元で動かす: `pip install -r requirements.txt` のあと `ACCESS_KEY=合言葉 uvicorn app:app --port 8080`
3. ネットに置く: `Dockerfile` のまま Google Cloud Run などへ。`ACCESS_KEY` を必ず設定し、最大インスタンス数は1にする。
4. アプリの「写真からの候補」の下にある「大きいモデル（ネット側）の設定」に、URL と合言葉を入れる。
