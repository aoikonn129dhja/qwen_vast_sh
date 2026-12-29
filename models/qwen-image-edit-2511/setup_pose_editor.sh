#!/usr/bin/env bash
set -Eeuo pipefail

MODEL_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd -- "$MODEL_DIR/../.." && pwd)"
source "$REPO_ROOT/scripts/runtime/bootstrap.sh"
runtime_prepare qwen-image-edit-2511
[ -f "$COMFY_DIR/main.py" ] || runtime_die 'Run the 2511 setup first.'
runtime_clone_node https://github.com/Fannovel16/comfyui_controlnet_aux.git \
    a587a4c1594524c1d2de5cd1a86cd868ff448e1c "$COMFY_DIR/custom_nodes/comfyui_controlnet_aux"
runtime_clone_node https://github.com/andreszs/comfyui-openpose-studio.git \
    2075fbe59b88c31fc16d602ca1ff66f81abd9e43 "$COMFY_DIR/custom_nodes/comfyui-openpose-studio"
OPENPOSE_DIR="$COMFY_DIR/custom_nodes/comfyui-openpose-studio"
REFERENCE_DIR="$MODEL_DIR/custom_nodes/ComfyUI-OpenPoseReference"
if git -C "$OPENPOSE_DIR" apply --unidiff-zero --reverse --check "$REFERENCE_DIR/openpose-studio.patch" 2>/dev/null; then
    :
elif git -C "$OPENPOSE_DIR" apply --unidiff-zero --check "$REFERENCE_DIR/openpose-studio.patch"; then
    git -C "$OPENPOSE_DIR" apply --unidiff-zero "$REFERENCE_DIR/openpose-studio.patch"
else
    runtime_die 'OpenPose Studio has conflicting local changes; reference patch was not applied.'
fi
cp "$REFERENCE_DIR/pose_reference.py" "$OPENPOSE_DIR/pose_reference.py"
runtime_uv_install_requirements "$WORKSPACE/bin/uv" "$PYTHON" \
    "$COMFY_DIR/custom_nodes/comfyui_controlnet_aux/requirements.txt" \
    cu126 "$MODEL_DIR/torch-cu126-constraints.txt"
mkdir -p "$COMFY_DIR/custom_nodes/ComfyUI-QwenPoseStages"
cp "$MODEL_DIR/custom_nodes/ComfyUI-QwenPoseStages/__init__.py" \
    "$COMFY_DIR/custom_nodes/ComfyUI-QwenPoseStages/__init__.py"
WORKFLOW_NAME=2511-pose-estimate-edit.json
mkdir -p "$SHARED_COMFY_DIR/user/default/workflows"
if [ ! -e "$SHARED_COMFY_DIR/user/default/workflows/$WORKFLOW_NAME" ]; then
    cp "$MODEL_DIR/workflows/$WORKFLOW_NAME" "$SHARED_COMFY_DIR/user/default/workflows/$WORKFLOW_NAME"
fi
WORKFLOW_NAME='2511-骨格推定-関節編集-画像生成_名前保持.json'
if [ ! -e "$SHARED_COMFY_DIR/user/default/workflows/$WORKFLOW_NAME" ]; then
    cp "$MODEL_DIR/workflows/$WORKFLOW_NAME" "$SHARED_COMFY_DIR/user/default/workflows/$WORKFLOW_NAME"
fi
# Keep DWPose weights outside the node checkout so that later repairs still work.
runtime_share_models
# Custom nodes are loaded only when ComfyUI starts.
RUNTIME_PORT="$(runtime_port "$MODEL_DIR/runtime.json")"
runtime_stop_idle "$RUNTIME_PORT"
runtime_start "$RUNTIME_PORT"
printf '%s\n' 'Pose editor installed and the 2511 backend was restarted.'
