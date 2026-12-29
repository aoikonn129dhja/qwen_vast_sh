#!/usr/bin/env bash
set -Eeuo pipefail

REPO_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../../.." && pwd)"
mkdir -p "$REPO_ROOT/tmp"
CASE_DIR="$(mktemp -d "$REPO_ROOT/tmp/runtime-test.XXXXXX")"
trap 'rm -r -- "$CASE_DIR"' EXIT

source "$REPO_ROOT/scripts/runtime/bootstrap.sh"
SHARED_COMFY_DIR="$CASE_DIR/ComfyUI"
RUNTIME_INSTANCE="$CASE_DIR/instances/model"
COMFY_DIR="$RUNTIME_INSTANCE/ComfyUI"
PYTHON="$(command -v python3)"
mkdir -p "$SHARED_COMFY_DIR/models/checkpoints" "$SHARED_COMFY_DIR/user/default/workflows"
mkdir -p "$COMFY_DIR/models" "$COMFY_DIR/custom_nodes"
printf 'code\n' > "$COMFY_DIR/main.py"
printf 'placeholder\n' > "$COMFY_DIR/models/README.md"
mkdir -p "$COMFY_DIR/models/configs" "$COMFY_DIR/input"
printf 'config\n' > "$COMFY_DIR/models/configs/keep.yaml"
printf 'input\n' > "$COMFY_DIR/input/keep.txt"
printf 'keep\n' > "$SHARED_COMFY_DIR/models/checkpoints/keep.bin"
printf '{}\n' > "$SHARED_COMFY_DIR/user/default/workflows/keep.json"
before_model="$(sha256sum "$SHARED_COMFY_DIR/models/checkpoints/keep.bin")"
before_workflow="$(sha256sum "$SHARED_COMFY_DIR/user/default/workflows/keep.json")"

runtime_link_data
runtime_link_data

SECOND_COMFY_DIR="$CASE_DIR/instances/second/ComfyUI"
mkdir -p "$SECOND_COMFY_DIR/models" "$SECOND_COMFY_DIR/custom_nodes"
printf 'code\n' > "$SECOND_COMFY_DIR/main.py"
printf 'placeholder\n' > "$SECOND_COMFY_DIR/models/README.md"
COMFY_DIR="$SECOND_COMFY_DIR"
RUNTIME_INSTANCE="$CASE_DIR/instances/second"
runtime_link_data

[ -f "$COMFY_DIR/models/README.md" ]
[ -f "$CASE_DIR/instances/model/ComfyUI/models/configs/keep.yaml" ]
[ -f "$CASE_DIR/instances/model/ComfyUI/input/keep.txt" ]
[ -f "$CASE_DIR/instances/model/extra_model_paths.yaml" ]
[ -f "$CASE_DIR/instances/second/extra_model_paths.yaml" ]
[ -L "$COMFY_DIR/custom_nodes/qwen-runtime" ]
[ "$before_model" = "$(sha256sum "$SHARED_COMFY_DIR/models/checkpoints/keep.bin")" ]
[ "$before_workflow" = "$(sha256sum "$SHARED_COMFY_DIR/user/default/workflows/keep.json")" ]

uv_mock() { printf '%s\n' "$@" > "$CASE_DIR/uv-args"; }
runtime_uv_install_requirements uv_mock /fake/python requirements.txt
[ "$(cat "$CASE_DIR/uv-args")" = $'pip\ninstall\n--python\n/fake/python\n-r\nrequirements.txt' ]
runtime_uv_install_requirements uv_mock /fake/python requirements.txt cu126 constraints.txt
[ "$(cat "$CASE_DIR/uv-args")" = $'pip\ninstall\n--python\n/fake/python\n--torch-backend\ncu126\n--constraint\nconstraints.txt\n-r\nrequirements.txt' ]
printf 'Non-destructive shared data path test passed\n'

# A new environment is pinned; an installed PyTorch keeps its own version.
constraints="$(runtime_torch_constraints)"
"$PYTHON" -c 'import torch' 2>/dev/null || grep -Fxq 'torch==2.16.0' "$constraints"
mkdir -p "$CASE_DIR/site/torch-2.14.1.dist-info"
printf 'Metadata-Version: 2.1\nName: torch\nVersion: 2.14.1+cu126\n' > "$CASE_DIR/site/torch-2.14.1.dist-info/METADATA"
constraints="$(PYTHONPATH="$CASE_DIR/site" runtime_torch_constraints)"
grep -Fxq 'torch==2.14.1+cu126' "$constraints"
grep -q '^torchvision==' "$constraints"
printf 'PyTorch constraint test passed\n'

# Verify both supported implementations without contacting an external service.
runtime_clone_node() {
    printf '%s\n' "$1" "$2" "$3" > "$CASE_DIR/node-args"
    mkdir -p "$3"
    printf 'node\n' > "$3/__init__.py"
    case "$1" in
        *thalismind*) printf 'node\n' > "$3/nodes.py" ;;
        *) printf 'node\n' > "$3/load_image_with_filename.py" ;;
    esac
}
RUNTIME_INSTANCE="$CASE_DIR/instances/qwen-image-edit-2511"
runtime_install_filename_node
[ "$(sed -n '1p' "$CASE_DIR/node-args")" = 'https://github.com/thalismind/ComfyUI-LoadImageWithFilename.git' ]
RUNTIME_INSTANCE="$CASE_DIR/instances/another-model"
runtime_install_filename_node
[ "$(sed -n '1p' "$CASE_DIR/node-args")" = 'https://github.com/kymeraj/comfyui-load-image-with-filename.git' ]
printf 'Filename node selection test passed\n'

# Direct setups enable the authenticated Salad proxy after Gateway readiness,
# preserving other installed models and excluding CLI-only registrations.
RUNTIME_ROOT="$CASE_DIR/runtime"
WORKSPACE="$CASE_DIR"
SALAD_READY_FILE="$CASE_DIR/.salad-setup-ready"
mkdir -p "$RUNTIME_ROOT/state/registered" "$RUNTIME_ROOT/locks"
for model in first second cli; do
    RUNTIME_INSTANCE="$RUNTIME_ROOT/instances/$model"
    kind=comfyui
    [ "$model" != cli ] || kind=cli
    printf '{"runtime_type":"%s"}\n' "$kind" > "$RUNTIME_ROOT/state/registered/$model.json"
    runtime_salad_ready
    runtime_salad_ready
done
[ "$(cat "$SALAD_READY_FILE")" = $'first\nsecond' ]
printf 'Direct Salad setup readiness test passed\n'
