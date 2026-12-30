#!/usr/bin/env bash
# 一括生成の入力ノードとワークフローを導入する。モデルの再取得は行わない。
# --no-restart: setup.sh から呼ぶとき用。再起動は呼び出し元が行う。
set -Eeuo pipefail
MODEL_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$MODEL_DIR/../.." && pwd)"
source "$REPO_ROOT/scripts/runtime/bootstrap.sh"
expected_root="${RUNTIME_ROOT:-${WORKSPACE:-/workspace}/.qwen_runtime}"
if [[ "${COMFY_DIR:-}" != "$expected_root/instances/qwen-image-2.1-int8-lightning/ComfyUI" ||
      "${PYTHON:-}" != "$expected_root/environments/qwen-image-2.1-int8-lightning/bin/python" ]]; then
    runtime_prepare qwen-image-2.1-int8-lightning
fi
[[ -f "$COMFY_DIR/main.py" ]] || {
    echo 'ERROR: Set up the Qwen Image 2.1 runtime first.' >&2
    exit 1
}
NODE_SOURCE="$MODEL_DIR/custom_nodes/ComfyUI-QwenBatchInput"
NODE_TARGET="$COMFY_DIR/custom_nodes/ComfyUI-QwenBatchInput"
if [[ -e "$NODE_TARGET" && ! -L "$NODE_TARGET" ]]; then
    runtime_die "Existing custom node path: $NODE_TARGET"
fi
ln -sfn "$NODE_SOURCE" "$NODE_TARGET"
if [[ "${1:-}" == --no-restart ]]; then
    exit 0
fi
# runtime.json のワークフローのうち、まだ無いものだけを画面の一覧へ追加する。
runtime_register "$MODEL_DIR/runtime.json" >/dev/null
# 新しいノードはComfyUIの起動時にだけ読み込まれる。実行中・待機中のジョブがあれば中断せず終了する。
RUNTIME_PORT="$(runtime_port "$MODEL_DIR/runtime.json")"
runtime_stop_idle "$RUNTIME_PORT"
runtime_start "$RUNTIME_PORT"
echo '一括生成ノードを導入し、Qwen Image 2.1 のComfyUIを再起動しました。'
