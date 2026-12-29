#!/usr/bin/env bash
# Source this file from a model setup script, then call runtime_prepare MODEL_ID.

runtime_die() { printf 'ERROR: %s\n' "$*" >&2; return 1; }

runtime_make_env() {
    if command -v uv >/dev/null 2>&1; then
        uv venv --python "${BASE_PYTHON:-/venv/main/bin/python}" --seed "$RUNTIME_ENV"
    elif [ -x "$WORKSPACE/bin/uv" ]; then
        "$WORKSPACE/bin/uv" venv --python "${BASE_PYTHON:-/venv/main/bin/python}" --seed "$RUNTIME_ENV"
    else
        "${BASE_PYTHON:-/venv/main/bin/python}" -m venv "$RUNTIME_ENV"
    fi
}

runtime_backup_path() {
    local kind="$1" backup
    backup="$RUNTIME_ROOT/repair-backups/$(basename -- "$RUNTIME_INSTANCE")/$(date -u +%Y%m%dT%H%M%S.%N)-$$-$kind"
    mkdir -p "$(dirname -- "$backup")"
    printf '%s\n' "$backup"
}

runtime_prepare() {
    local model_id="$1"
    [[ "$model_id" =~ ^[a-z0-9][a-z0-9.-]*$ ]] || runtime_die 'Invalid model ID.' || return 1
    WORKSPACE="${WORKSPACE:-/workspace}"
    RUNTIME_ROOT="${RUNTIME_ROOT:-$WORKSPACE/.qwen_runtime}"
    SHARED_COMFY_DIR="$WORKSPACE/ComfyUI"
    RUNTIME_INSTANCE="$RUNTIME_ROOT/instances/$model_id"
    RUNTIME_ENV="$RUNTIME_ROOT/environments/$model_id"
    COMFY_DIR="$RUNTIME_INSTANCE/ComfyUI"
    PYTHON="$RUNTIME_ENV/bin/python"
    COMFY_LOG="$RUNTIME_ROOT/logs/$model_id.log"
    RUNTIME_PID_FILE="$RUNTIME_ROOT/state/$model_id.pid"
    mkdir -p "$RUNTIME_ROOT/locks" "$RUNTIME_ROOT/logs" "$RUNTIME_ROOT/state" "$RUNTIME_INSTANCE" "$SHARED_COMFY_DIR"
    command -v flock >/dev/null 2>&1 || runtime_die 'flock is required.' || return 1
    # All models share downloads, user data and /workspace/bin/uv.
    # Use the workspace (not the model or runtime root) as the lock scope.
    exec {RUNTIME_SETUP_LOCK}>"$WORKSPACE/.qwen-setup.lock"
    if ! flock -xn "$RUNTIME_SETUP_LOCK"; then
        printf 'Another model setup is running; waiting for the workspace setup lock.\n'
        flock -x "$RUNTIME_SETUP_LOCK"
    fi
    if [ -e "$RUNTIME_ENV" ] && { [ ! -x "$PYTHON" ] || ! "$PYTHON" -c 'import sys' >/dev/null 2>&1; }; then
        local backup
        backup="$(runtime_backup_path environment)"
        mv -- "$RUNTIME_ENV" "$backup" || return 1
        printf 'Damaged Python environment preserved: %s\n' "$backup"
    fi
    if [ ! -x "$PYTHON" ]; then
        runtime_make_env
    fi
    export WORKSPACE RUNTIME_ROOT SHARED_COMFY_DIR RUNTIME_INSTANCE RUNTIME_ENV COMFY_DIR PYTHON COMFY_LOG RUNTIME_PID_FILE
}

runtime_link_data() {
    [ -f "$COMFY_DIR/main.py" ] || runtime_die "ComfyUI instance is missing: $COMFY_DIR" || return 1
    local name
    for name in models input output user; do
        mkdir -p "$SHARED_COMFY_DIR/$name"
    done
    "$PYTHON" - "$SHARED_COMFY_DIR" "$RUNTIME_INSTANCE/extra_model_paths.yaml" "$COMFY_DIR" <<'PY'
from pathlib import Path
import sys

base = Path(sys.argv[1])
destination = Path(sys.argv[2])
categories = (
    'checkpoints', 'configs', 'loras', 'vae', 'text_encoders', 'diffusion_models',
    'clip_vision', 'style_models', 'embeddings', 'diffusers', 'vae_approx',
    'controlnet', 'gligen', 'upscale_models', 'latent_upscale_models',
    'hypernetworks', 'photomaker', 'classifiers', 'model_patches',
    'audio_encoders', 'background_removal', 'frame_interpolation',
    'geometry_estimation', 'optical_flow', 'detection', 'LLM',
)
content = 'qwen_runtime:\n  base_path: ' + str(base) + '\n  is_default: true\n'
content += ''.join(f'  {category}: models/{category}\n' for category in categories)
# --models-directory hides the configs shipped with ComfyUI; keep them listed.
content += 'comfyui_code:\n  base_path: ' + sys.argv[3] + '\n  configs: models/configs\n'
temporary = destination.with_suffix('.tmp')
temporary.write_text(content, encoding='utf-8')
temporary.replace(destination)
PY
    local extension_source extension_target
    extension_source="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/comfy_extension"
    extension_target="$COMFY_DIR/custom_nodes/qwen-runtime"
    mkdir -p "$COMFY_DIR/custom_nodes"
    if [ -L "$extension_target" ]; then
        [ "$(readlink -f "$extension_target")" = "$(readlink -f "$extension_source")" ] || runtime_die "Unexpected extension link: $extension_target" || return 1
    elif [ -e "$extension_target" ]; then
        runtime_die "Existing runtime extension path: $extension_target" || return 1
    else
        ln -s "$extension_source" "$extension_target"
    fi
}

# Move weights that a custom node saved inside the instance to the shared folder.
runtime_share_models() {
    "$PYTHON" "$(dirname -- "${BASH_SOURCE[0]}")/shared_models.py" "$COMFY_DIR" "$SHARED_COMFY_DIR/models"
}

runtime_clone_comfy() {
    local config="$1" commit current backup port pid
    commit="$("${BASE_PYTHON:-$PYTHON}" - "$config" <<'PY'
import json, sys
print(json.load(open(sys.argv[1], encoding='utf-8'))['comfy_commit'])
PY
)"
    [[ "$commit" =~ ^[0-9a-f]{40}$ ]] || runtime_die 'Invalid pinned ComfyUI commit.' || return 1
    current=""
    if [ -f "$COMFY_DIR/main.py" ] && [ -d "$COMFY_DIR/.git" ]; then
        current="$(git -C "$COMFY_DIR" rev-parse HEAD 2>/dev/null || true)"
        if [ "$current" = "$commit" ] &&
           ! git -C "$COMFY_DIR" diff --quiet HEAD -- . ':!comfy_extras/nodes_qwen.py'; then
            current="damaged-working-tree"
        fi
    fi
    if [ "${FORCE_COMFY_REPAIR:-0}" = 1 ] && [ -e "$COMFY_DIR" ]; then
        current="forced-repair"
    fi
    if [ -e "$COMFY_DIR" ] && [ "$current" != "$commit" ]; then
        local embedded_model
        runtime_share_models || return 1
        embedded_model="$(find "$COMFY_DIR" -type f \( -iname '*.safetensors' -o -iname '*.gguf' -o -iname '*.ckpt' -o -iname '*.pt' -o -iname '*.pth' -o -iname '*.onnx' \) -print -quit)" || return 1
        [ -z "$embedded_model" ] || runtime_die "Model file inside ComfyUI instance; refusing automatic repair: $embedded_model" || return 1
        port="$(runtime_port "$config")" || return 1
        if [ -s "$RUNTIME_PID_FILE" ]; then
            read -r pid < "$RUNTIME_PID_FILE"
            if runtime_pid_valid "$pid" "$port"; then
                kill "$pid" || return 1
            elif [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
                runtime_die "Unrecognized running process; refusing ComfyUI repair: $pid" || return 1
            fi
        fi
        backup="$(runtime_backup_path ComfyUI)"
        mv -- "$COMFY_DIR" "$backup" || return 1
        printf 'Damaged ComfyUI preserved: %s\n' "$backup"
        if [ -e "$RUNTIME_ENV" ]; then
            backup="$(runtime_backup_path environment)"
            mv -- "$RUNTIME_ENV" "$backup" || return 1
            printf 'Previous Python environment preserved: %s\n' "$backup"
            runtime_make_env || return 1
        fi
    fi
    if [ ! -e "$COMFY_DIR" ]; then
        git init -q "$COMFY_DIR" || return 1
        git -C "$COMFY_DIR" remote add origin "${COMFY_SOURCE_URL:-https://github.com/Comfy-Org/ComfyUI.git}" || return 1
        git -C "$COMFY_DIR" fetch -q --depth 1 origin "$commit" || return 1
        git -C "$COMFY_DIR" checkout -q --detach FETCH_HEAD || return 1
    fi
    runtime_link_data || return 1
    runtime_install_filename_node || return 1
}

runtime_install_filename_node() {
    local url commit destination required
    case "$(basename -- "$RUNTIME_INSTANCE")" in
        qwen-image-edit-2509|qwen-image-edit-2511)
            url="https://github.com/thalismind/ComfyUI-LoadImageWithFilename.git"
            commit="f6321875b3e8c5c200f558a76f6c49bbd0038387"
            destination="$COMFY_DIR/custom_nodes/ComfyUI-LoadImageWithFilename"
            required="nodes.py"
            ;;
        *)
            url="https://github.com/kymeraj/comfyui-load-image-with-filename.git"
            commit="5b57eb29573c173b8f013997adc7d14d94bcd90f"
            destination="$COMFY_DIR/custom_nodes/comfyui-load-image-with-filename"
            required="load_image_with_filename.py"
            ;;
    esac
    runtime_clone_node "$url" "$commit" "$destination" || return 1
    [ -s "$destination/__init__.py" ] && [ -s "$destination/$required" ] ||
        runtime_die "Load Image With Filename node is incomplete: $destination"
}

runtime_clone_node() {
    local url="$1" commit="$2" destination="$3" backup current origin
    [[ "$commit" =~ ^[0-9a-f]{40}$ ]] || runtime_die 'Custom node commit must be a 40-character SHA.' || return 1
    [[ "$destination" == "$COMFY_DIR/custom_nodes/"* ]] || runtime_die 'Custom node path is outside the model instance.' || return 1
    current="$(git -C "$destination" rev-parse HEAD 2>/dev/null || true)"
    origin="$(git -C "$destination" remote get-url origin 2>/dev/null || true)"
    if [ "$current" = "$commit" ] && [ "$origin" = "$url" ] &&
       git -C "$destination" diff --quiet HEAD; then
        return 0
    fi
    if [ -e "$destination" ] || [ -L "$destination" ]; then
        local embedded_model
        runtime_share_models || return 1
        embedded_model="$(find "$destination" -type f \( -iname '*.safetensors' -o -iname '*.gguf' -o -iname '*.ckpt' -o -iname '*.pt' -o -iname '*.pth' -o -iname '*.onnx' \) -print -quit)" || return 1
        [ -z "$embedded_model" ] || runtime_die "Model file inside custom node; refusing automatic repair: $embedded_model" || return 1
        backup="$(runtime_backup_path "$(basename -- "$destination")")"
        mv -- "$destination" "$backup" || return 1
        printf 'Damaged custom node preserved: %s\n' "$backup"
    fi
    mkdir -p "$(dirname -- "$destination")"
    git init -q "$destination" || return 1
    git -C "$destination" remote add origin "$url" || return 1
    git -C "$destination" fetch -q --depth 1 origin "$commit" || return 1
    git -C "$destination" checkout -q --detach FETCH_HEAD || return 1
    [ "$(git -C "$destination" rev-parse HEAD)" = "$commit" ] || runtime_die "Custom node checkout failed: $destination" || return 1
}

runtime_uv_install_requirements() {
    local uv="$1" python="$2" requirements="$3" backend="${4:-}" constraints="${5:-}"
    local options=()
    [ -z "$backend" ] || options+=(--torch-backend "$backend")
    [ -z "$constraints" ] || options+=(--constraint "$constraints")
    "$uv" pip install --python "$python" "${options[@]}" -r "$requirements"
}

# Print a constraints file that keeps an installed PyTorch, or pins the default
# version when the environment is new.
runtime_torch_constraints() {
    local destination="$RUNTIME_INSTANCE/torch-constraints.txt"
    "$PYTHON" - "$(dirname -- "${BASH_SOURCE[0]}")/torch-constraints.txt" > "$destination.tmp" <<'PY' || return 1
from importlib.metadata import PackageNotFoundError, version
import sys
for line in open(sys.argv[1], encoding='utf-8'):
    if line.startswith('#'):
        continue
    name, default = line.strip().split('==')
    try:
        print(f'{name}=={version(name)}')
    except PackageNotFoundError:
        print(f'{name}=={default}')
PY
    mv -f -- "$destination.tmp" "$destination" || return 1
    printf '%s\n' "$destination"
}

runtime_pid_valid() {
    local pid="$1" port="$2" command_line cwd
    [[ "$pid" =~ ^[0-9]+$ ]] && [ -r "/proc/$pid/cmdline" ] || return 1
    command_line="$(tr '\0' ' ' < "/proc/$pid/cmdline")"
    cwd="$(readlink -f "/proc/$pid/cwd" 2>/dev/null || true)"
    [[ "$command_line" == *main.py* && "$command_line" == *"--port $port"* && "$cwd" == "$COMFY_DIR" ]]
}

runtime_port() {
    "$PYTHON" - "$1" <<'PY'
import json, sys
port = json.load(open(sys.argv[1], encoding='utf-8'))['port']
if not isinstance(port, int) or not 1024 <= port <= 65535:
    raise SystemExit('Invalid runtime port')
print(port)
PY
}

# Stop the managed backend so that new custom nodes are loaded on the next start.
# Never interrupt queued or running work.
runtime_stop_idle() {
    local port="$1" pid
    [ -s "$RUNTIME_PID_FILE" ] || return 0
    read -r pid < "$RUNTIME_PID_FILE"
    runtime_pid_valid "$pid" "$port" || return 0
    "$PYTHON" - "$port" <<'PY' || return 1
import json, sys, urllib.request
with urllib.request.urlopen(f'http://127.0.0.1:{sys.argv[1]}/queue', timeout=5) as response:
    queue = json.load(response)
if queue.get('queue_running') or queue.get('queue_pending'):
    raise SystemExit('ERROR: ComfyUI has queued or running work. Wait for it to finish, then run setup again to load the new nodes.')
PY
    printf 'Restarting the ComfyUI backend to load custom nodes.\n'
    kill "$pid" || return 1
    for _ in $(seq 1 30); do
        runtime_pid_valid "$pid" "$port" || return 0
        sleep 1
    done
    runtime_die 'ComfyUI backend did not stop after SIGTERM.'
}

runtime_start() {
    local port="$1" pid
    [[ "$port" =~ ^[0-9]+$ ]] && ((port >= 1024 && port <= 65535)) || runtime_die 'Invalid internal port.' || return 1
    if [ -s "$RUNTIME_PID_FILE" ]; then
        read -r pid < "$RUNTIME_PID_FILE"
        if runtime_pid_valid "$pid" "$port"; then
            if "$PYTHON" - "$port" <<'PY' >/dev/null 2>&1
import sys, urllib.request
urllib.request.urlopen(f'http://127.0.0.1:{sys.argv[1]}/system_stats', timeout=2).read(1)
PY
            then return 0; fi
            runtime_die "Managed process is alive but internal port $port does not respond" || return 1
        fi
    fi
    runtime_share_models || return 1
    (exec {RUNTIME_SETUP_LOCK}>&-; cd "$COMFY_DIR"; nohup "$PYTHON" main.py --listen 127.0.0.1 --port "$port" \
        --extra-model-paths-config "$RUNTIME_INSTANCE/extra_model_paths.yaml" \
        --models-directory "$SHARED_COMFY_DIR/models" \
        --input-directory "$SHARED_COMFY_DIR/input" \
        --output-directory "$SHARED_COMFY_DIR/output" \
        --user-directory "$SHARED_COMFY_DIR/user" \
        > "$COMFY_LOG" 2>&1 & echo $! > "$RUNTIME_PID_FILE")
    read -r pid < "$RUNTIME_PID_FILE"
    for _ in $(seq 1 90); do
        if "$PYTHON" - "$port" <<'PY' >/dev/null 2>&1
import sys, urllib.request
urllib.request.urlopen(f'http://127.0.0.1:{sys.argv[1]}/system_stats', timeout=2).read(1)
PY
        then return 0; fi
        runtime_pid_valid "$pid" "$port" || runtime_die "ComfyUI exited; see $COMFY_LOG" || return 1
        sleep 2
    done
    runtime_die "ComfyUI did not respond; see $COMFY_LOG"
}

runtime_register() {
    local config="$1" port
    [ -f "$config" ] || runtime_die "Runtime config is missing: $config" || return 1
    mkdir -p "$RUNTIME_ROOT/state/registered"
    "$PYTHON" - "$config" "$SHARED_COMFY_DIR/user/default/workflows" <<'PY'
import json
from pathlib import Path
import sys

config_path = Path(sys.argv[1])
destination_dir = Path(sys.argv[2])
config = json.loads(config_path.read_text(encoding='utf-8'))
destination_dir.mkdir(parents=True, exist_ok=True)
for name in config['workflows']:
    destination = destination_dir / name
    if destination.exists():
        continue
    for source in (config_path.parent / 'workflows' / name, config_path.parent / name):
        if source.is_file():
            data = json.loads(source.read_text(encoding='utf-8'))
            data.setdefault('extra', {})['qwen_model_id'] = config['model_id']
            temporary = destination.with_suffix(destination.suffix + '.tmp')
            temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
            temporary.replace(destination)
            break
PY
    "$PYTHON" - "$config" "$RUNTIME_ROOT/state/registered" "$RUNTIME_PID_FILE" "$COMFY_DIR" "$PYTHON" "$COMFY_LOG" "$SHARED_COMFY_DIR" "$RUNTIME_INSTANCE/extra_model_paths.yaml" <<'PY'
import json
from pathlib import Path
import sys

config, registry, pid_file, comfy_dir, python, log_file, shared_comfy_dir, extra_model_paths = sys.argv[1:]
data = json.loads(Path(config).read_text(encoding='utf-8'))
required = {'model_id', 'runtime_type', 'comfy_commit', 'python_requirements',
            'model_paths', 'custom_nodes', 'workflows', 'gpu_policy',
            'unload_strategy', 'port'}
missing = required - data.keys()
if missing:
    raise SystemExit(f'Missing runtime fields: {sorted(missing)}')
if data['runtime_type'] != 'comfyui':
    raise SystemExit('Only ComfyUI runtimes can register with this gateway')
data.update(pid_file=pid_file, comfy_dir=comfy_dir, python=python, log_file=log_file,
            shared_comfy_dir=shared_comfy_dir, extra_model_paths=extra_model_paths)
destination = Path(registry) / (data['model_id'] + '.json')
temporary = destination.with_suffix('.tmp')
temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
temporary.replace(destination)
print(data['port'])
PY
}

runtime_register_cli() {
    local config="$1" engine_dir="$2"
    [ -f "$config" ] && [ -d "$engine_dir" ] || runtime_die 'CLI configuration or engine is missing.' || return 1
    mkdir -p "$RUNTIME_ROOT/state/registered"
    "$PYTHON" - "$config" "$RUNTIME_ROOT/state/registered" "$engine_dir" "$PYTHON" "$RUNTIME_ROOT/state/$(basename -- "$MODEL_DIR").cli.pid" <<'PY'
import json
from pathlib import Path
import sys
config, registry, engine, python, pid_file = sys.argv[1:]
data = json.loads(Path(config).read_text(encoding='utf-8'))
if data['runtime_type'] != 'cli':
    raise SystemExit('CLI registration requires runtime_type=cli')
data.update(engine_dir=engine, python=python, pid_file=pid_file)
destination = Path(registry) / (data['model_id'] + '.json')
temporary = destination.with_suffix('.tmp')
temporary.write_text(json.dumps(data, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
temporary.replace(destination)
PY
}

runtime_salad_ready() {
    # Direct model setup must also enable Salad's authenticated public proxy.
    # Outside Salad, leave the workspace unchanged.
    [ -f /opt/salad/start.sh ] || [ -n "${SALAD_READY_FILE:-}" ] || return 0
    "$PYTHON" - "$RUNTIME_ROOT" "$RUNTIME_INSTANCE" "${SALAD_READY_FILE:-$WORKSPACE/.salad-setup-ready}" <<'PY'
import fcntl
import json
from pathlib import Path
import sys

root, instance, destination = map(Path, sys.argv[1:])
model_id = instance.name
registry = root / 'state' / 'registered' / (model_id + '.json')
if not registry.is_file():
    raise SystemExit(0)
model = json.loads(registry.read_text(encoding='utf-8'))
if model['runtime_type'] != 'comfyui':
    raise SystemExit(0)
with (root / 'locks' / 'salad-ready.lock').open('a') as lock:
    fcntl.flock(lock, fcntl.LOCK_EX)
    models = destination.read_text(encoding='utf-8').splitlines() if destination.exists() else []
    if model_id not in models:
        models.append(model_id)
        temporary = destination.with_name(destination.name + '.runtime.tmp')
        temporary.write_text('\n'.join(models) + '\n', encoding='utf-8')
        temporary.replace(destination)
PY
}

runtime_gateway_start() (
    exec 9>"$RUNTIME_ROOT/locks/gateway.start.lock"
    flock -x 9
    if [ -n "${RUNTIME_SETUP_LOCK:-}" ]; then exec {RUNTIME_SETUP_LOCK}>&-; fi
    local script pid gateway_pid_file="$RUNTIME_ROOT/state/gateway.pid"
    script="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/gateway.py"
    if [ -s "$gateway_pid_file" ]; then
        read -r pid < "$gateway_pid_file"
        if [[ "$pid" =~ ^[0-9]+$ ]] && [ -r "/proc/$pid/cmdline" ] \
            && tr '\0' ' ' < "/proc/$pid/cmdline" | grep -Fq "$script"; then
            if "$PYTHON" - <<'PY' >/dev/null 2>&1
import urllib.request
urllib.request.urlopen('http://127.0.0.1:8188/runtime/healthz', timeout=2).read(1)
PY
            then runtime_salad_ready; return $?; fi
            runtime_die 'Managed Gateway process is alive but does not respond.' || return 1
        fi
    fi
    nohup "$PYTHON" "$script" --root "$RUNTIME_ROOT" --port 8188 \
        > "$RUNTIME_ROOT/logs/gateway.log" 2>&1 9>&- &
    echo "$!" > "$gateway_pid_file"
    for _ in $(seq 1 30); do
        if "$PYTHON" - <<'PY' >/dev/null 2>&1
import urllib.request
urllib.request.urlopen('http://127.0.0.1:8188/runtime/healthz', timeout=2).read(1)
PY
        then runtime_salad_ready; return $?; fi
        sleep 1
    done
    runtime_die "Gateway did not start; see $RUNTIME_ROOT/logs/gateway.log"
)
