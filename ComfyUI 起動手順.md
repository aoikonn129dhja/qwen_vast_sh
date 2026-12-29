# salada

起動済みのコンテナにSSH接続し、そのターミナルで実行。

1. clone

```bash
git clone https://github.com/aoikonn129dhja/qwen_vast_sh.git /workspace/qwen_vast_sh
```

2. モデルをセットアップして起動

```bash
# Qwen Rapid v19
cd /workspace/qwen_vast_sh/models/qwen-rapid-aio-nsfw-v19 && bash setup.sh

# Qwen Rapid v23
cd /workspace/qwen_vast_sh/models/qwen-rapid-aio-nsfw-v23 && bash setup.sh

# Qwen Image Edit 2509
cd /workspace/qwen_vast_sh/models/qwen-image-edit-2509 && bash setup.sh

# Qwen Image Edit 2511
cd /workspace/qwen_vast_sh/models/qwen-image-edit-2511 && bash setup.sh

# LTX-2.3 Q4
cd /workspace/qwen_vast_sh/models/ltx-2.3-uncensored-v1.4-q4 && bash setup.sh

# Wan2.2 TI2V 5B Turbo
cd /workspace/qwen_vast_sh/models/wan2.2-ti2v-5b-turbo && bash setup.sh

# 推し
# qwen-image-2.1-int8-lightning
cd /workspace/qwen_vast_sh/models/qwen-image-2.1-int8-lightning && bash setup.sh
```

3. `Model setup complete` が出たら、Saladの Access Domain Name (Open) のURLを開く.
user:
salad
pass:
o0eLUAdQD2FLPl9pIqF5eWSZM0nAPAvMMOnMH2SHC2k


# vast

PyTorch系インスタンスを起動し、**Open → Jupyter → Terminal** で実行。
1. clone
2. モデルをセットアップして起動（例：Qwen Image 2.1 INT8 Lightning）
3. 完了したら、Vastの **Tunnels → Manage Tunnels** に次を入力し、**Create New Tunnel** を押す。

```text
http://localhost:8188
```

4. 作成された **Tunnel URL** を開く。

# 補足

### 自動画像回収スクリプト (Vast.ai)
Windowsでリポジトリのルートに移動して
```sh
python local_tools\vast_comfy_output_sync_and_log.py
```

を実行,comfy UIのURLを入力.例えば`https://but-fig-leading-sperm.trycloudflare.com/`
保存先はスクリプト内で指定された `D:\po\NSFW_cos\tmp`。

### タスクマネージャーの開き方
```bash
watch -n 1 nvidia-smi
```

見やすい版（GPU・VRAM・温度のバーと詳細情報を同時表示）:

```bash
bash /workspace/qwen_vast_sh/scripts/gpu_task_manager.sh
```

### ComfyUIの再起動
#### 再起動コマンド
```sh
bash /workspace/qwen_vast_sh/scripts/restart_comfyui.sh
```

### モデルをVRAMにロード/アンロード
モデルはワークフロー実行時に自動でVRAMへ読み込まれるため、ロードコマンドは不要。
別モデルへ切り替えるときは以下のアンロードコマンドを使用
```sh
python /workspace/qwen_vast_sh/scripts/runtime/runtime_control.py unload
```