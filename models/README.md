# Models

実行可能なモデルは、それぞれのディレクトリに `model.conf` と `setup.sh` を持ちます。

```bash
cd /workspace/qwen_vast_sh/models/qwen-rapid-aio-nsfw-v23
bash setup.sh
```

新しいモデルを追加するときは、新しいディレクトリにモデル固有の設定、setup、workflow、依存ファイルと `runtime.json` をまとめてください。セットアップはそのディレクトリ内の `setup.sh` を直接実行します。共通ランタイムの仕様は [`scripts/runtime/README.md`](../scripts/runtime/README.md) を参照してください。

2511の公式ComfyUI workflowは `workflows/official.json` に同梱しています。`archive/` は使わないモデルの保管場所で、保守対象外です。
