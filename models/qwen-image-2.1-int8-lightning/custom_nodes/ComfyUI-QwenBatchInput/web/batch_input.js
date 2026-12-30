import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import {
    attachJobValue, buildJobs, createPoseFreezer, createProgress, droppedImages, hasFiles, installBatchQueue,
    pastedImages,
} from "./batch_jobs.js";

const NODE_TYPE = "QwenBatchInput";
const UPLOAD_FOLDER = "qwen_batch";

const CSS = `
.qwen-batch { display:flex; flex-direction:column; gap:8px; box-sizing:border-box; height:100%;
  overflow:auto; padding:8px; font:13px sans-serif; color:var(--input-text,#ddd); }
.qwen-batch button { padding:6px 10px; cursor:pointer; color:inherit; border-radius:4px;
  background:var(--comfy-input-bg,#222); border:1px solid var(--border-color,#4e4e4e); }
.qwen-batch textarea { box-sizing:border-box; width:100%; padding:6px;
  font:inherit; color:inherit; background:var(--comfy-input-bg,#222);
  border:1px solid var(--border-color,#4e4e4e); border-radius:4px; }
.qwen-batch textarea { min-height:84px; resize:vertical; }
.qwen-batch-bar { display:flex; gap:8px; align-items:center; }
.qwen-batch-images { display:grid; grid-template-columns:repeat(auto-fill,minmax(96px,1fr)); gap:6px;
  max-height:260px; overflow:auto; flex-shrink:0; }
.qwen-batch.dropping { outline:3px dashed #4a9eff; outline-offset:-3px; }
.qwen-batch-hint { grid-column:1/-1; padding:28px 8px; text-align:center; opacity:.75;
  border:1px dashed var(--border-color,#4e4e4e); border-radius:4px; }
.qwen-batch-image { position:relative; min-width:0; }
.qwen-batch-image img { display:block; width:100%; height:96px; object-fit:contain; }
.qwen-batch-image span { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:11px; }
.qwen-batch-image button { position:absolute; top:2px; right:2px; padding:1px 6px; }
.qwen-batch-row { display:grid; grid-template-columns:36px 1fr 34px; gap:6px; align-items:start; }
.qwen-batch-row.off { opacity:.5; }
.qwen-batch-row input[type=checkbox] { width:18px; height:18px; margin:6px auto; }
.qwen-batch-total { font-weight:bold; }
.qwen-batch-progress { flex-shrink:0; font-size:15px; font-weight:bold; }
.qwen-batch-progress progress { display:block; width:100%; height:12px; margin-top:4px; }
`;

function element(tag, properties = {}, children = []) {
    const node = Object.assign(document.createElement(tag), properties);
    node.append(...children);
    return node;
}

function notify(message, severity = "error") {
    app.extensionManager.toast.add({ severity, summary: "一括生成", detail: message, life: 6000 });
}

function imageUrl(file) {
    const slash = file.lastIndexOf("/");
    const query = new URLSearchParams({
        filename: file.slice(slash + 1), subfolder: file.slice(0, Math.max(slash, 0)),
        type: "input", preview: "webp;70",
    });
    return api.apiURL(`/view?${query}`);
}

async function upload(file) {
    const body = new FormData();
    body.append("image", file);
    body.append("subfolder", UPLOAD_FOLDER);
    body.append("type", "input");
    const response = await api.fetchApi("/upload/image", { method: "POST", body });
    if (!response.ok) throw new Error(`${response.status} ${response.statusText}`);
    const saved = await response.json();
    // 同名の別画像はサーバー側で改名されるため、保存名に使う元の名前は別に持つ。
    return { file: saved.subfolder ? `${saved.subfolder}/${saved.name}` : saved.name, name: file.name };
}

async function getJson(path) {
    const response = await api.fetchApi(path, { cache: "no-store" });
    if (!response.ok) throw new Error(`${path}: ${response.status}`);
    return response.json();
}

// ワークフローのタブを切り替えるとノードは作り直されるため、進捗はノードの外で持つ。
const progressViews = new Set();
const progress = createProgress({
    getQueue: async () => {
        const queue = await getJson("/queue");
        return [...queue.queue_running, ...queue.queue_pending].map((item) => item[1]);
    },
    getResult: async (id) => (await getJson(`/history/${id}`))[id]?.status?.status_str ?? null,
    onChange: () => progressViews.forEach(renderProgress),
});

function renderProgress(view) {
    const { total, done, failed } = progress.value;
    view.hidden = !total;
    if (!total) return;
    const failure = failed ? ` / 失敗・中止 ${failed}枚` : "";
    view.replaceChildren(
        `進捗: ${done}/${total} 枚完了（${Math.floor((done / total) * 100)}%）${failure}`,
        element("progress", { max: total, value: done + failed }),
    );
}

// ポーズスタジオ自身の処理に画像を作らせ、サーバーに届くのを待つ。
const poses = createPoseFreezer(async (nodeId) => {
    const token = Array.from(crypto.getRandomValues(new Uint8Array(16)), (n) => n.toString(16).padStart(2, "0")).join("");
    api.dispatchEvent(new CustomEvent("vnccs_req_pose_sync", {
        detail: { node_id: nodeId, camera_prompt: "", sync_token: token },
    }));
    const response = await api.fetchApi("/qwen_batch/pose", {
        method: "POST", headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ node_id: nodeId, token }),
    });
    if (response.status === 404 || response.status === 405) {
        throw new Error("一括生成ノードの更新を反映するには、ComfyUIサーバーの再起動が必要です");
    }
    const result = await response.json();
    if (!response.ok) throw new Error(`ポーズ画像を保存できませんでした: ${result.error}`);
    return result.id;
});

function trackPrompts() {
    const original = api.queuePrompt;
    api.queuePrompt = async function (number, data, ...rest) {
        await poses.freeze(data.output);
        const response = await original.call(api, number, data, ...rest);
        const isBatch = Object.values(data.output).some((node) => node.class_type === NODE_TYPE);
        if (isBatch && response.prompt_id) progress.add(response.prompt_id);
        return response;
    };
    api.addEventListener("promptQueueing", () => poses.reset());
    api.addEventListener("status", () => progress.refresh());
    api.addEventListener("reconnected", () => progress.refresh());
}

function createWidget(node, inputName) {
    const root = element("div", { className: "qwen-batch" });
    // スクロール操作でキャンバスが拡大縮小しないようにする。
    root.addEventListener("wheel", (event) => event.stopPropagation());

    // addDOMWidgetの処理中にも値が読まれるため、widgetより先に用意する。
    let state = { images: [], prompts: [{ enabled: true, text: "" }] };
    const widget = node.addDOMWidget(inputName, "QWEN_BATCH_JOB", root, {
        getValue: () => JSON.stringify(state),
        setValue: (value) => {
            if (typeof value !== "string" || !value) return;
            const { images, prompts } = JSON.parse(value);
            state = { images, prompts };
            render();
        },
        getMinHeight: () => 420,
        hideOnZoom: false,
    });
    Object.defineProperty(widget, "state", { get: () => state });
    attachJobValue(widget);

    const progressView = element("div", { className: "qwen-batch-progress" });
    progressViews.add(progressView);
    const { onRemove } = widget;
    widget.onRemove = () => {
        progressViews.delete(progressView);
        onRemove?.call(widget);
    };
    renderProgress(progressView);

    const total = element("div", { className: "qwen-batch-total" });
    const status = element("span");
    const picker = element("input", { type: "file", accept: "image/*", multiple: true });
    picker.style.display = "none";
    picker.onchange = () => {
        const files = [...picker.files];
        picker.value = "";
        addFiles(files);
    };

    const waiting = [];
    async function addFiles(files) {
        waiting.push(...files);
        // アップロード中に追加された分は、実行中のループが続けて処理する。
        if (widget.uploading || !waiting.length) return;
        widget.uploading = true;
        const failed = [];
        while (waiting.length) {
            status.textContent = `アップロード中 残り${waiting.length}枚`;
            const file = waiting.shift();
            try {
                const image = await upload(file);
                if (!state.images.some((item) => item.file === image.file)) state.images.push(image);
            } catch (error) {
                failed.push(`${file.name} (${error.message})`);
            }
        }
        widget.uploading = false;
        status.textContent = "";
        render();
        if (failed.length) notify(`アップロードできませんでした: ${failed.join(", ")}`);
    }

    widget.addFiles = addFiles;

    function dropFiles(event) {
        const files = droppedImages(event);
        if (files.length) addFiles(files);
        else notify("画像ファイルをドロップしてください");
    }

    // ComfyUI本体は落とされた画像をワークフローとして開くため、ここで処理済みにする。
    root.addEventListener("dragover", (event) => {
        if (!hasFiles(event)) return;
        event.preventDefault();
        event.stopPropagation();
        event.dataTransfer.dropEffect = "copy";
        root.classList.add("dropping");
    });
    root.addEventListener("dragleave", (event) => {
        if (!root.contains(event.relatedTarget)) root.classList.remove("dropping");
    });
    root.addEventListener("drop", (event) => {
        root.classList.remove("dropping");
        if (!hasFiles(event)) return;
        event.preventDefault();
        event.stopPropagation();
        dropFiles(event);
    });
    // タイトルや枠など、入力欄の外側に落とされた場合はComfyUI本体から呼ばれる。
    node.onDragOver = hasFiles;
    node.onDragDrop = (event) => {
        if (!hasFiles(event)) return false;
        dropFiles(event);
        return true;
    };

    function updateTotal() {
        const { images, prompts } = state;
        const { jobs, error } = buildJobs(state);
        const enabled = prompts.filter((row) => row.enabled).length;
        total.textContent = error ?? `合計: 画像${images.length}枚 x プロンプト${enabled}件 = ${jobs.length}枚`;
    }

    function renderImage(image, index) {
        return element("div", { className: "qwen-batch-image", title: image.name }, [
            element("img", { src: imageUrl(image.file), alt: "", loading: "lazy", draggable: false }),
            element("span", { textContent: image.name }),
            element("button", {
                type: "button", textContent: "×", title: "この画像を外す",
                onclick: () => { state.images.splice(index, 1); render(); },
            }),
        ]);
    }

    function renderRow(row, index) {
        const line = element("div", { className: `qwen-batch-row${row.enabled ? "" : " off"}` });
        line.append(
            element("input", {
                type: "checkbox", checked: row.enabled, title: "有効",
                onchange: (event) => {
                    row.enabled = event.target.checked;
                    line.classList.toggle("off", !row.enabled);
                    updateTotal();
                },
            }),
            element("textarea", {
                value: row.text, placeholder: "プロンプト",
                oninput: (event) => { row.text = event.target.value; updateTotal(); },
            }),
            element("button", {
                type: "button", textContent: "×", title: "このプロンプトを削除",
                onclick: () => { state.prompts.splice(index, 1); render(); },
            }),
        );
        return line;
    }

    function render() {
        const { images, prompts } = state;
        root.replaceChildren(
            picker,
            progressView,
            element("div", { className: "qwen-batch-bar" }, [
                element("button", { type: "button", textContent: "画像を選択（複数可）", onclick: () => picker.click() }),
                element("button", {
                    type: "button", textContent: "画像をすべて外す",
                    onclick: () => { state.images = []; render(); },
                }),
                status,
            ]),
            element("div", { className: "qwen-batch-images" }, images.length ? images.map(renderImage) : [
                element("div", { className: "qwen-batch-hint", textContent: "ここに画像をドラッグ＆ドロップ（複数可）／ Ctrl + V で貼り付け" }),
            ]),
            element("div", { className: "qwen-batch-row" },
                ["有効", "プロンプト", ""].map((textContent) => element("span", { textContent }))),
            ...prompts.map(renderRow),
            element("button", {
                type: "button", textContent: "+ プロンプトを追加",
                onclick: () => {
                    prompts.push({ enabled: true, text: "" });
                    render();
                },
            }),
            total,
        );
        updateTotal();
    }

    render();
    return { widget, minWidth: 480, minHeight: 420 };
}

function findWidgets(graph = app.rootGraph ?? app.graph) {
    return (graph.nodes ?? []).filter((node) => node.mode === 0).flatMap((node) => {
        if (node.subgraph) return findWidgets(node.subgraph);
        return node.comfyClass === NODE_TYPE ? node.widgets.filter((widget) => widget.state) : [];
    });
}

// 画像の貼り付けを、ノードを選択していなくても受け取る。
// ComfyUI本体の処理（Load Imageノードの新規作成）より先に動かすため、captureで登録する。
function pasteImages(event) {
    const images = pastedImages(event.clipboardData?.files ?? []);
    if (!images.length) return;
    const field = event.target instanceof Element && event.target.closest("input, textarea, [contenteditable=true]");
    if (field) {
        // 文字も含む場合は、文字の貼り付けを優先する。
        const hasText = event.clipboardData.types.includes("text/plain");
        if (!field.closest(".qwen-batch") || hasText) return;
    }
    // Load Imageなど、画像を受け取れる別のノードを選択中なら、そちらに任せる。
    const selected = app.canvas?.current_node;
    if (selected?.is_selected && (selected.pasteFile || selected.pasteFiles)) return;
    const widgets = findWidgets();
    if (widgets.length !== 1) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    widgets[0].addFiles(images);
}

app.registerExtension({
    name: "qwen.batch-input",
    getCustomWidgets: () => ({ QWEN_BATCH_JOB: createWidget }),
    setup() {
        document.head.append(element("style", { textContent: CSS }));
        installBatchQueue(app, findWidgets, notify, progress);
        trackPrompts();
        document.addEventListener("paste", pasteImages, { capture: true });
    },
});
