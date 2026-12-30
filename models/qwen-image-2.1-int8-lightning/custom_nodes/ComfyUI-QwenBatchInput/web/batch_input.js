import { app } from "../../scripts/app.js";
import { api } from "../../scripts/api.js";
import { attachJobValue, buildJobs, defaultName, installBatchQueue } from "./batch_jobs.js";

const NODE_TYPE = "QwenBatchInput";
const UPLOAD_FOLDER = "qwen_batch";

const CSS = `
.qwen-batch { display:flex; flex-direction:column; gap:8px; box-sizing:border-box; height:100%;
  overflow:auto; padding:8px; font:13px sans-serif; color:var(--input-text,#ddd); }
.qwen-batch button { padding:6px 10px; cursor:pointer; color:inherit; border-radius:4px;
  background:var(--comfy-input-bg,#222); border:1px solid var(--border-color,#4e4e4e); }
.qwen-batch input[type=text], .qwen-batch textarea { box-sizing:border-box; width:100%; padding:6px;
  font:inherit; color:inherit; background:var(--comfy-input-bg,#222);
  border:1px solid var(--border-color,#4e4e4e); border-radius:4px; }
.qwen-batch textarea { min-height:84px; resize:vertical; }
.qwen-batch-bar { display:flex; gap:8px; align-items:center; }
.qwen-batch-images { display:grid; grid-template-columns:repeat(auto-fill,minmax(96px,1fr)); gap:6px;
  max-height:260px; overflow:auto; flex-shrink:0; }
.qwen-batch-image { position:relative; min-width:0; }
.qwen-batch-image img { display:block; width:100%; height:96px; object-fit:contain; }
.qwen-batch-image span { display:block; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; font-size:11px; }
.qwen-batch-image button { position:absolute; top:2px; right:2px; padding:1px 6px; }
.qwen-batch-row { display:grid; grid-template-columns:36px 90px 1fr 34px; gap:6px; align-items:start; }
.qwen-batch-row.off { opacity:.5; }
.qwen-batch-row input[type=checkbox] { width:18px; height:18px; margin:6px auto; }
.qwen-batch-total { font-weight:bold; }
`;

function element(tag, properties = {}, children = []) {
    const node = Object.assign(document.createElement(tag), properties);
    node.append(...children);
    return node;
}

function notify(message) {
    app.extensionManager.toast.add({ severity: "error", summary: "一括生成", detail: message, life: 6000 });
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

function createWidget(node, inputName) {
    const root = element("div", { className: "qwen-batch" });
    // スクロール操作でキャンバスが拡大縮小しないようにする。
    root.addEventListener("wheel", (event) => event.stopPropagation());

    // addDOMWidgetの処理中にも値が読まれるため、widgetより先に用意する。
    let state = { images: [], prompts: [{ enabled: true, name: "A", text: "" }] };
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

    const total = element("div", { className: "qwen-batch-total" });
    const status = element("span");
    const picker = element("input", { type: "file", accept: "image/*", multiple: true });
    picker.style.display = "none";
    picker.onchange = async () => {
        const files = [...picker.files];
        picker.value = "";
        if (!files.length || widget.uploading) return;
        widget.uploading = true;
        const failed = [];
        for (const [index, file] of files.entries()) {
            status.textContent = `アップロード中 ${index + 1} / ${files.length}`;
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
    };

    function updateTotal() {
        const { images, prompts } = state;
        const { jobs, error } = buildJobs(state);
        const enabled = prompts.filter((row) => row.enabled).length;
        total.textContent = error ?? `合計: 画像${images.length}枚 x プロンプト${enabled}件 = ${jobs.length}枚`;
    }

    function renderImage(image, index) {
        return element("div", { className: "qwen-batch-image", title: image.name }, [
            element("img", { src: imageUrl(image.file), alt: "", loading: "lazy" }),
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
            element("input", {
                type: "text", value: row.name, placeholder: defaultName(index), title: "ファイル名に付く名前",
                oninput: (event) => { row.name = event.target.value; updateTotal(); },
            }),
            element("textarea", {
                value: row.text, placeholder: "プロンプト",
                oninput: (event) => { row.text = event.target.value; updateTotal(); },
            }),
            element("button", {
                type: "button", textContent: "×", title: "この行を削除",
                onclick: () => { state.prompts.splice(index, 1); render(); },
            }),
        );
        return line;
    }

    function render() {
        const { images, prompts } = state;
        root.replaceChildren(
            picker,
            element("div", { className: "qwen-batch-bar" }, [
                element("button", { type: "button", textContent: "画像を選択（複数可）", onclick: () => picker.click() }),
                element("button", {
                    type: "button", textContent: "画像をすべて外す",
                    onclick: () => { state.images = []; render(); },
                }),
                status,
            ]),
            element("div", { className: "qwen-batch-images" }, images.map(renderImage)),
            element("div", { className: "qwen-batch-row" },
                ["有効", "名前", "プロンプト", ""].map((textContent) => element("span", { textContent }))),
            ...prompts.map(renderRow),
            element("button", {
                type: "button", textContent: "+ 行を追加",
                onclick: () => {
                    const used = new Set(prompts.map((row) => row.name));
                    let index = 0;
                    while (used.has(defaultName(index))) index += 1;
                    prompts.push({ enabled: true, name: defaultName(index), text: "" });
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

app.registerExtension({
    name: "qwen.batch-input",
    getCustomWidgets: () => ({ QWEN_BATCH_JOB: createWidget }),
    setup() {
        document.head.append(element("style", { textContent: CSS }));
        installBatchQueue(app, findWidgets, notify);
    },
});
