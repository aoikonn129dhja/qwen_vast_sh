---
name: salad-cloud-cli
description: このリポジトリのSaladCloud Container GroupをCLIで確認・起動・停止する。APIキーはローカル.envから読み込み、ブラウザ操作や毎回のコマンド調査なしで操作する。
---

# SaladCloud CLI

リポジトリルートから、Python標準ライブラリだけのCLIを実行する。パッケージ導入は不要。

```powershell
python .agents/skills/salad-cloud-cli/scripts/salad_cli.py status qwen-edit-2511
python .agents/skills/salad-cloud-cli/scripts/salad_cli.py list
python .agents/skills/salad-cloud-cli/scripts/salad_cli.py gpus
```

CLIはルートの`.env`を読み込む。必要な値は`SALAD_API_KEY`、`SALAD_ORGANIZATION`、`SALAD_PROJECT`。`.env`は開いて表示しない。キー未設定の場合はユーザーにローカルで入力してもらう。キーをチャット、ログ、引数、コミットに含めない。

CLIの操作は`status`、`list`、`gpus`、`start`、`stop`だけで、Groupの作成には対応していない。

## 起動・停止

```powershell
python .agents/skills/salad-cloud-cli/scripts/salad_cli.py start qwen-edit-2511 --allow-paid
python .agents/skills/salad-cloud-cli/scripts/salad_cli.py stop qwen-edit-2511
```

`--allow-paid`はユーザーの課金を伴う起動の許可がある場合だけ付ける。スキルの使用やキー設定だけでは起動の許可にならない。停止はユーザーの停止指示または既に承認された終了条件に従う。停止でコンテナ内の生成物が失われ得るため、保存を先に済ませる。変更後は最新状態を確認し、遷移途中を完了扱いしない。

statusにはGateway URLが出る。ComfyUI表示確認はユーザーにURLを案内する。ブラウザ操作はAGENTS.mdの制限に従う。CLIではログ取得や生成を行わない。

## 保守・検証

```powershell
python -m unittest discover -s .agents/skills/salad-cloud-cli/scripts -p "test_*.py"
```

APIエラーはHTTPステータスだけを表示する。レスポンス本文や認証ヘッダーを出力しない。400/404などでスキーマ変更が疑われる場合だけ[公式API仕様](https://github.com/SaladTechnologies/salad-cloud-docs/blob/main/api-specs/salad-cloud.yaml)を確認する。Project一覧APIは存在しない。scopeはPortal URLの`/organizations/<name>/projects/<name>/`または.envから取得する。
