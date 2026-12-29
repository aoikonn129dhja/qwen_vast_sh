# Issue Report: ComfyUI VNCCS PoseStudio — SAM 3D Body の `torch.jit.load` エラー

- **作成日:** 2026-12-29
- **対象:** ComfyUI / `ComfyUI_VNCCS_Utils` / VNCCS PoseStudio / SAM 3D Body
- **状態:** **解決済み（実機で再起動後の動作確認済み）**
- **修正対象:** `vnccs_sam3d/sam_3d_body/models/heads/mhr_head.py`
- **修正内容:** `torch.jit.load(...)` を `torch.jit._serialization.load(...)` に変更

---

## 1. 概要

VNCCS PoseStudio ノードで画像をImportすると、SAM 3D Bodyによる処理が始まる段階で、次のエラーが発生した。

```text
Failed to import image with SAM 3D Body: module 'torch.jit' has no attribute 'load'
```

調査の結果、ComfyUI本体が使用しているPyTorch環境は `2.16.0+cu132` であり、この環境では `torch.jit.load` が存在しない一方、内部実装の `torch.jit._serialization.load` は存在することを確認した。

VNCCS側のソースコードは `torch.jit.load(...)` を呼び出していたため、この呼び出しを `torch.jit._serialization.load(...)` に置換した。

修正後、ComfyUIを専用の再起動スクリプトで再起動し、ユーザーがVNCCS PoseStudioの画像Importを再実行したところ、**問題なく動作した**。

### 最終的な原因

ComfyUIの実行環境で `torch.jit.load` が利用できないのに、VNCCSのSAM 3D Body実装がそのAPIを直接呼び出していたこと。

### 最終的な修正

```diff
- self.mhr = torch.jit.load(
+ self.mhr = torch.jit._serialization.load(
```

PyTorchの再インストールやバージョン変更は行っていない。

---

## 2. 発生した症状

VNCCS PoseStudioノードでアニメイラストをImportし、マネキンを生成しようとした際にエラーが表示された。

```text
Failed to import image with SAM 3D Body: module 'torch.jit' has no attribute 'load'
```

画面上ではエラーの確認ダイアログが表示された。

この時点では、画像処理全体のどの段階で失敗したかは未確定だった。後続の調査で、SAM 3D BodyのMHRモデルをロードする箇所が直接の原因と判明した。

---

## 3. 実行環境

### 3.1 ComfyUIの実際の実行環境

プロセス確認結果：

```text
root       539 20.2 29.7 376748412 23869088 ?  Sl   05:03  10:10 /workspace/.qwen_runtime/environments/qwen-image-2.1-int8-lightning/bin/python main.py --listen 127.0.0.1 --port 18211 --extra-model-paths-config /workspace/.qwen_runtime/instances/qwen-image-2.1-int8-lightning/extra_model_paths.yaml --input-directory /workspace/ComfyUI/input --output-directory /workspace/ComfyUI/output --user-directory /workspace/ComfyUI/user
```

実際にComfyUIを起動していたPython：

```text
/workspace/.qwen_runtime/environments/qwen-image-2.1-int8-lightning/bin/python
```

Pythonバージョン：

```text
Python 3.12.3
```

PyTorchバージョン：

```text
2.16.0+cu132
```

PyTorchの実体：

```text
/workspace/.qwen_runtime/environments/qwen-image-2.1-int8-lightning/lib/python3.12/site-packages/torch/__init__.py
```

`torch.jit` の実体：

```text
/workspace/.qwen_runtime/environments/qwen-image-2.1-int8-lightning/lib/python3.12/site-packages/torch/jit/__init__.py
```

### 3.2 調査時に混同した別Python環境

最初に `python` コマンドで調査した際には、次の別環境が使われていた。

```text
Python: /venv/main/bin/python
Python version: 3.12.3
PyTorch version: 2.11.0+cu130
PyTorch location: /usr/local/lib/python3.12/dist-packages/torch/__init__.py
```

この環境では以下の結果だった。

```text
torch.jit.load exists: True
torch.jit.load: <function load at 0x787aad75cfe0>
_serialization.load exists: True
_serialization.load: <function load at 0x787aad75cfe0>
```

この結果はComfyUIの実行環境を示していなかった。

**重要:** この環境では `torch.jit.load` が存在するため、ここで修正スクリプトを実行すると「修正不要」と判定され、処理が中止される。ComfyUIの問題を調査・修正するときは、必ずComfyUIプロセスが実際に使っているPython実行ファイルを指定すること。

---

## 4. 調査で特定したファイル

ComfyUI配下で `mhr_head.py` を検索した結果、2つのファイルが見つかった。

### 4.1 VNCCS側のファイル（今回の修正対象）

```text
/workspace/.qwen_runtime/instances/qwen-image-2.1-int8-lightning/ComfyUI/custom_nodes/ComfyUI_VNCCS_Utils/vnccs_sam3d/sam_3d_body/models/heads/mhr_head.py
```

114行目に、次のコードがあった。

```python
self.mhr = torch.jit.load(
    mhr_model_path,
    map_location=("cuda" if torch.cuda.is_available() else "cpu"),
)
```

### 4.2 ComfyUI本体側のファイル

```text
/workspace/.qwen_runtime/instances/qwen-image-2.1-int8-lightning/ComfyUI/comfy/ldm/sam3d_body/mhr/mhr_head.py
```

このファイルも検索で見つかったが、今回の `torch.jit.load` 呼び出し箇所として検出されたのはVNCCS側のファイルだった。したがって、ComfyUI本体側のファイルは変更していない。

---

## 5. 実際のComfyUI環境で取得した診断結果

以下は、ComfyUI専用Pythonを明示して実行した診断結果である。

### 5.1 実行したコマンド

```bash
PY="/workspace/.qwen_runtime/environments/qwen-image-2.1-int8-lightning/bin/python"

echo "=== Actual ComfyUI Python ==="
"$PY" --version

echo ""
echo "=== Actual ComfyUI PyTorch ==="

"$PY" - <<'PY'
import sys
import torch

print("Python:", sys.executable)
print("PyTorch version:", torch.__version__)
print("PyTorch location:", torch.__file__)
print("torch.jit location:", getattr(torch.jit, "__file__", "N/A"))
print("torch.jit.load exists:", hasattr(torch.jit, "load"))
print("torch.jit.load:", getattr(torch.jit, "load", None))

try:
    from torch.jit import _serialization
    print("_serialization.load exists:", hasattr(_serialization, "load"))
    print("_serialization.load:", _serialization.load)
except Exception as e:
    print("_serialization ERROR:", repr(e))

print("torch.jit.load module:",
      getattr(getattr(torch.jit, "load", None), "__module__", None))
PY

echo ""
echo "=== Process details ==="
ps -p 539 -o pid,args
```

### 5.2 取得した結果

```text
=== Actual ComfyUI Python ===
Python 3.12.3

=== Actual ComfyUI PyTorch ===
Python: /workspace/.qwen_runtime/environments/qwen-image-2.1-int8-lightning/bin/python
PyTorch version: 2.16.0+cu132
PyTorch location: /workspace/.qwen_runtime/environments/qwen-image-2.1-int8-lightning/lib/python3.12/site-packages/torch/__init__.py
torch.jit location: /workspace/.qwen_runtime/environments/qwen-image-2.1-int8-lightning/lib/python3.12/site-packages/torch/jit/__init__.py
torch.jit.load exists: False
torch.jit.load: None
_serialization.load exists: True
_serialization.load: <function load at 0x77a903aa1d00>
torch.jit.load module: None

=== Process details ===
  PID COMMAND
  539 /workspace/.qwen_runtime/environments/qwen-image-2.1-int8-lightning/bin/python main.py --listen 127.0.0.1 --port 1
```

### 5.3 診断結果の解釈

実際のComfyUI環境では、以下の状態だった。

| API | 結果 |
|---|---|
| `torch.jit.load` | 存在しない |
| `torch.jit._serialization.load` | 存在する |

VNCCSのコードは `torch.jit.load` を呼び出しているため、エラーメッセージと診断結果が一致する。

この調査で、少なくとも今回の実行環境における直接の原因は特定できた。

---

## 6. 最初の調査で発生した手順上の問題

### 6.1 PowerShell用コマンドをBashに貼り付けた

最初に提示された調査コマンドはPowerShell用だったが、実行環境はLinuxのBashだった。

プロンプト：

```text
root@592174e1-8f0e-447e-9f6c-406f5c66670a:/#
```

そのため、次のようなエラーが発生した。

```text
bash: syntax error near unexpected token `('
bash: \python_embeded\python.exe,: command not found
bash: \.venv\Scripts\python.exe,: command not found
bash: Where-Object: command not found
bash: Select-Object: command not found
bash: Write-Host: command not found
```

これはPythonやPyTorchの問題ではなく、シェルの種類とコマンドの不一致によるものだった。

以降はLinux/Bash向けのコマンドで調査した。

### 6.2 `python` がComfyUIとは別の環境を指していた

Bashで `python` を実行した結果：

```text
/venv/main/bin/python
Python 3.12.3
```

この環境ではPyTorch `2.11.0+cu130` であり、`torch.jit.load` が存在していた。

そのため、これだけではComfyUIの問題を再現できなかった。

プロセス一覧からComfyUIの実行コマンドを確認し、実際のPython実行ファイルを特定した。

### 6.3 最初の修正スクリプトも別Pythonで実行した

最初の修正スクリプトは次のように実行していた。

```bash
python - <<'PY'
```

これは `/venv/main/bin/python` を使うため、次の条件判定で中止された。

```python
if hasattr(torch.jit, "load"):
    raise SystemExit(
        "中止：torch.jit.load が存在するため、修正は不要です。"
    )
```

実際の出力：

```text
中止：torch.jit.load が存在するため、修正は不要です。
```

この時点では、対象ファイルの修正は実施されていない。

### 6.4 ComfyUI専用Pythonを明示して解決

以降は、次のようにComfyUI専用Pythonを指定した。

```bash
PY="/workspace/.qwen_runtime/environments/qwen-image-2.1-int8-lightning/bin/python"
"$PY" - <<'PY'
```

これにより、正しい環境で修正条件を確認できた。

---

## 7. 実施した修正

### 7.1 修正対象

```text
/workspace/.qwen_runtime/instances/qwen-image-2.1-int8-lightning/ComfyUI/custom_nodes/ComfyUI_VNCCS_Utils/vnccs_sam3d/sam_3d_body/models/heads/mhr_head.py
```

### 7.2 修正前

```python
self.mhr = torch.jit.load(
    mhr_model_path,
    map_location=("cuda" if torch.cuda.is_available() else "cpu"),
)
```

### 7.3 修正後

```python
self.mhr = torch.jit._serialization.load(
    mhr_model_path,
    map_location=("cuda" if torch.cuda.is_available() else "cpu"),
)
```

変更はこの呼び出し名の1箇所だけ。`mhr_model_path`、`map_location`、CPU/CUDAの選択ロジックなどは変更していない。

### 7.4 実際に実行した修正スクリプト

```bash
PY="/workspace/.qwen_runtime/environments/qwen-image-2.1-int8-lightning/bin/python"

"$PY" - <<'PY'
from pathlib import Path
from datetime import datetime
import shutil
import sys
import torch

file = Path(
    "/workspace/.qwen_runtime/instances/"
    "qwen-image-2.1-int8-lightning/ComfyUI/"
    "custom_nodes/ComfyUI_VNCCS_Utils/"
    "vnccs_sam3d/sam_3d_body/models/heads/mhr_head.py"
)

print("Python:", sys.executable)
print("PyTorch:", torch.__version__)
print("torch.jit.load exists:", hasattr(torch.jit, "load"))

if hasattr(torch.jit, "load"):
    raise SystemExit("中止：この環境では修正不要です。")

if not callable(torch.jit._serialization.load):
    raise SystemExit("中止：代替APIが利用できません。")

if not file.is_file():
    raise SystemExit(f"ファイルがありません: {file}")

src = file.read_text(encoding="utf-8")

old = "torch.jit.load("
new = "torch.jit._serialization.load("

count = src.count(old)

if count != 1:
    raise SystemExit(f"中止：対象箇所が{count}箇所です。")

backup = file.with_name(
    file.name + ".bak_" + datetime.now().strftime("%Y%m%d_%H%M%S")
)

shutil.copy2(file, backup)
file.write_text(src.replace(old, new), encoding="utf-8")

print("\n修正完了")
print("変更箇所:", count)
print("バックアップ:", backup)
print("変更後:", new)
PY
```

### 7.5 修正スクリプトの実行結果

```text
Python: /workspace/.qwen_runtime/environments/qwen-image-2.1-int8-lightning/bin/python
PyTorch: 2.16.0+cu132
torch.jit.load exists: False

修正完了
変更箇所: 1
バックアップ: /workspace/.qwen_runtime/instances/qwen-image-2.1-int8-lightning/ComfyUI/custom_nodes/ComfyUI_VNCCS_Utils/vnccs_sam3d/sam_3d_body/models/heads/mhr_head.py.bak_20261229_055729
変更後: torch.jit._serialization.load(
```

### 7.6 修正後のソース確認

実行コマンド：

```bash
grep -n -A3 -B2 'self.mhr = torch.jit' \
/workspace/.qwen_runtime/instances/qwen-image-2.1-int8-lightning/ComfyUI/custom_nodes/ComfyUI_VNCCS_Utils/vnccs_sam3d/sam_3d_body/models/heads/mhr_head.py
```

結果：

```text
112-            )
113-        else:
114:            self.mhr = torch.jit._serialization.load(
115-                mhr_model_path,
116-                map_location=("cuda" if torch.cuda.is_available() else "cpu"),
117-            )
```

修正がファイルに反映されたことを確認した。

---

## 8. ComfyUIの再起動

ComfyUIは次のスクリプトで再起動した。

```bash
bash /workspace/qwen_vast_sh/scripts/restart_comfyui.sh
```

再起動時のログ：

```text
再起動対象: 1個
  qwen-image-2.1-int8-lightning: PID=539, port=18211
起動要求: qwen-image-2.1-int8-lightning (log: /workspace/.qwen_runtime/logs/restart-qwen-image-2.1-int8-lightning-20261229T055539Z-539.log)
API確認: 1 / 1個
```

その後、再起動スクリプトをもう一度実行した際のログ：

```text
再起動対象: 1個
  qwen-image-2.1-int8-lightning: PID=9695, port=18211
起動要求: qwen-image-2.1-int8-lightning (log: /workspace/.qwen_runtime/logs/restart-qwen-image-2.1-int8-lightning-20261229T055744Z-9695.log)
API確認: 1 / 1個
```

PIDが `539` から `9695` に変わっており、プロセスが再起動されたことも確認できる。

---

## 9. 最終動作確認

再起動後、ユーザーがVNCCS PoseStudioで画像Importを再実行した。

結果：

> 問題なく動きました。

したがって、今回の `torch.jit.load` エラーについては修正後の動作確認まで完了している。

ただし、あらゆる入力画像・全機能・別環境での動作まで網羅的に検証したわけではない。

---

## 10. 修正時に変更しなかったもの

今回、次の変更は実施していない。

- PyTorchの再インストール
- PyTorchのダウングレードまたはアップグレード
- CUDA関連パッケージの変更
- `torch.jit` モジュール自体の改変
- ComfyUI本体側の `mhr_head.py` の変更
- MHRモデルファイルの変更
- `map_location` の変更
- VNCCSの他の処理ロジックの変更

今回の解決に必要だったのは、VNCCS側のMHRモデルロード呼び出し1箇所の変更だった。

---

## 11. Claude Codeに依頼するリポジトリ修正

このレポートを読んだうえで、Claude Codeには次の作業を依頼する。

### 目的

今回の環境依存の不具合を、リポジトリのソースコード側で恒久的に修正する。

### 調査・実装してほしいこと

1. リポジトリ内で `torch.jit.load` の呼び出し箇所を検索する。
2. 今回のVNCCS SAM 3D Bodyに該当するMHRモデルロード処理を特定する。
3. `torch.jit._serialization.load` への直接置換が、プロジェクトのサポート対象PyTorch環境に対して適切か検討する。
4. 可能なら、公開APIと互換性を保つ方法を優先する。例えば、`torch.jit.load` が存在する環境では公開APIを使い、存在しない環境では確認済みの代替APIへフォールバックする実装を検討する。
5. ただし、フォールバックを追加する場合は、代替APIの存在確認と呼び出し可能性を確認し、利用できない場合には原因がわかる明確なエラーを出す。
6. 既存のコード規約・依存関係・PyTorchのサポート方針を確認する。
7. 変更範囲は必要最小限にする。
8. テストを追加する。少なくとも、`torch.jit.load` が存在する環境と存在しない環境の両方を想定した分岐テスト、または同等のモックテストを検討する。
9. MHRモデルの実ロードを含むテストが可能なら実施する。モデルファイルやGPUが必要で実行できない場合は、その制約を明記する。
10. 修正前後の差分、テスト結果、残る制約を報告する。

### 実装上の注意

`torch.jit._serialization` はアンダースコア付きの内部実装モジュールであり、公開APIと同等の長期互換性が保証されると決めつけないこと。

今回の環境では次の事実を確認している。

```python
hasattr(torch.jit, "load")                         # False
callable(torch.jit._serialization.load)            # True
```

一方、別のPython環境（PyTorch `2.11.0+cu130`）では次の状態だった。

```python
hasattr(torch.jit, "load")                         # True
callable(torch.jit._serialization.load)            # True
```

したがって、環境差を考慮した実装にすること。

また、今回の実行環境で確認した `torch.jit._serialization.load` が、プロジェクトのすべての対応環境で利用できるとは限らない。実際の依存関係・対象バージョンを確認して判断すること。

---

## 12. 今後同種の問題を調査するときの注意事項

### 12.1 `python` とComfyUIのPythonが同じとは限らない

今回の最大の調査上の落とし穴。

この環境では、

```text
python
```

は `/venv/main/bin/python` を指していたが、ComfyUIは次を使っていた。

```text
/workspace/.qwen_runtime/environments/qwen-image-2.1-int8-lightning/bin/python
```

ComfyUIの依存パッケージを調査するときは、プロセス一覧で実行コマンドを確認し、そのPythonを明示して使う。

### 12.2 シェルの種類を確認する

今回の実行環境はLinux/Bashだった。PowerShell用の `$root`、`Get-Location`、`Where-Object`、`Write-Host` などは使用できない。

プロンプト例：

```text
root@...:/#
```

この形式なら、通常はLinuxのシェルとしてBash向けコマンドを使う。

### 12.3 エラー文とソースコードの呼び出し箇所を照合する

今回のエラー：

```text
module 'torch.jit' has no attribute 'load'
```

ソースコード：

```python
self.mhr = torch.jit.load(...)
```

実行環境での確認：

```python
hasattr(torch.jit, "load")  # False
```

この3点が一致したことで原因を特定できた。

### 12.4 ソース変更後はComfyUIプロセスを再起動する

Pythonモジュールはプロセス内に読み込まれるため、ソースファイルを書き換えただけでは実行中のプロセスに反映されない。今回も専用スクリプトでComfyUIを再起動した。

---

## 13. 結論

今回の不具合は、ComfyUI本体のPyTorch環境と調査に使ったデフォルトPython環境が異なることに気づくまで、原因の切り分けに手間取った。

最終的には、ComfyUI専用Pythonで次の状態を確認した。

- PyTorch `2.16.0+cu132`
- `torch.jit.load` は存在しない
- `torch.jit._serialization.load` は存在する

VNCCSのMHRモデルロード処理を次のように変更した。

```diff
- torch.jit.load(
+ torch.jit._serialization.load(
```

バックアップを作成したうえで1箇所だけ変更し、ComfyUIを再起動。再度の画像Importで正常動作を確認した。

**現在の実機環境では解決済み。次の作業は、この環境依存の修正をリポジトリ側で安全に恒久化すること。**
