// 実行: node --test tests/test_batch_jobs.mjs
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const source = await readFile(new URL("../custom_nodes/ComfyUI-QwenBatchInput/web/batch_jobs.js", import.meta.url));
const {
    attachJobValue, buildJobs, createPoseFreezer, createProgress, droppedImages, hasFiles, installBatchQueue, pastedImages,
} = await import(`data:text/javascript;base64,${source.toString("base64")}`);

const state = (images, rows) => ({
    images: Array.from({ length: images }, (_, i) => ({ file: `qwen_batch/${i}.png`, name: `photo${i}.png` })),
    prompts: rows.map(([text, enabled = true]) => ({ text, enabled })),
});

// 固定版ComfyUIの app.queuePrompt と同じ順序で、beforeQueued -> 値の取得 -> afterを行う。
function fakeApp(widget, failAt = Infinity) {
    const app = {
        sent: [], processingQueue: false,
        async queuePrompt(number, batchCount, options) {
            app.options = options;
            app.processingQueue = true;
            for (let i = 0; i < batchCount; i++) {
                widget.beforeQueued();
                await null;
                if (app.sent.length === failAt) break;
                app.sent.push(widget.serializeValue());
            }
            app.processingQueue = false;
            return true;
        },
    };
    return app;
}
function setup(value, failAt) {
    const widget = { state: value };
    attachJobValue(widget);
    const app = fakeApp(widget, failAt);
    const messages = [];
    const widgets = [widget];
    const server = { queue: [], history: {} };
    const progress = createProgress({
        getQueue: async () => [...server.queue], getResult: async (id) => server.history[id] ?? null, onChange() {},
    });
    installBatchQueue(app, () => widgets, (message) => messages.push(message), progress);
    return { app, widget, widgets, messages, server, progress };
}
const labels = (jobs) => jobs.map((job) => `${job.image_name}:${job.prompt}`);

test("10 images x 3 prompts makes 30 distinct jobs", async () => {
    const { app, widget } = setup(state(10, [["a"], ["b"], ["c"]]));
    const options = { queueNodeIds: ["1"] };
    assert.equal(await app.queuePrompt(0, 1, options), true);
    assert.equal(new Set(labels(app.sent)).size, 30);
    assert.deepEqual(labels(app.sent).slice(0, 4), ["photo0.png:a", "photo0.png:b", "photo0.png:c", "photo1.png:a"]);
    assert.equal(app.sent[1].prompt, "b");
    assert.equal(app.options, options);
    assert.equal(widget.batch, null);
});

test("batch count repeats every combination", async () => {
    const { app } = setup(state(2, [["a"], ["b"]]));
    await app.queuePrompt(0, 2);
    assert.equal(app.sent.length, 8);
    assert.deepEqual(labels(app.sent).slice(0, 4), labels(app.sent).slice(4));
});

test("disabled rows are skipped", () => {
    const { jobs } = buildJobs(state(1, [["a", false], ["b"]]));
    assert.deepEqual(labels(jobs), ["photo0.png:b"]);
});

test("incomplete input is not queued", async () => {
    for (const value of [state(0, [["a"]]), state(1, [["a", false]]), state(1, [[" "]])]) {
        const { app, messages } = setup(value);
        assert.equal(await app.queuePrompt(0, 1), false);
        assert.equal(app.sent.length, 0);
        assert.equal(messages.length, 1);
    }
});

test("a second press while submitting, an upload, and two nodes are refused", async () => {
    const first = setup(state(2, [["a"]]));
    const running = first.app.queuePrompt(0, 1);
    assert.equal(await first.app.queuePrompt(0, 1), false);
    await running;
    assert.equal(first.app.sent.length, 2);

    const second = setup(state(1, [["a"]]));
    second.widget.uploading = true;
    assert.equal(await second.app.queuePrompt(0, 1), false);

    const third = setup(state(1, [["a"]]));
    third.widgets.push(third.widget);
    assert.equal(await third.app.queuePrompt(0, 1), false);
});

test("an aborted submission starts over from the first job", async () => {
    const { app } = setup(state(3, [["a"]]), 1);
    await app.queuePrompt(0, 1);
    app.sent.length = 0;
    await app.queuePrompt(0, 1);
    assert.deepEqual(labels(app.sent), ["photo0.png:a"]);
});

test("workflows without the node are untouched", async () => {
    const { app, widgets } = setup(state(3, [["a"]]));
    widgets.length = 0;
    await app.queuePrompt(0, 1);
    assert.equal(app.sent.length, 1);
});

test("progress counts finished, failed and cancelled jobs from the server state", async () => {
    const { server, progress } = setup(state(1, [["a"]]));
    progress.start(4);
    assert.deepEqual(progress.value, { total: 4, done: 0, failed: 0 });
    for (const id of ["1", "2", "3", "4"]) {
        server.queue.push(id);
        await progress.add(id);
    }
    progress.endSubmission();
    server.queue = ["3", "4"];
    server.history = { 1: "success", 2: "error" };
    await progress.refresh();
    assert.deepEqual(progress.value, { total: 4, done: 1, failed: 1 });

    // 実行中に追加した分は合算し、履歴に残らない取り消しは失敗・中止に数える。
    progress.start(1);
    server.queue = ["5"];
    server.history[3] = "success";
    await progress.add("5");
    progress.endSubmission();
    assert.deepEqual(progress.value, { total: 5, done: 2, failed: 2 });
    server.queue = [];
    server.history[5] = "success";
    await progress.refresh();
    assert.deepEqual(progress.value, { total: 5, done: 3, failed: 2 });

    progress.start(2);
    assert.deepEqual(progress.value, { total: 2, done: 0, failed: 0 });
});

test("a job queued while the server is being read stays unfinished", async () => {
    let release;
    let queue = [];
    const progress = createProgress({
        getQueue: () => new Promise((resolve) => { release = () => resolve(queue); }),
        getResult: async () => "success", onChange() {},
    });
    progress.start(2);
    const first = progress.add("1");
    progress.add("2");
    release();
    await new Promise(setImmediate);
    assert.deepEqual(progress.value, { total: 2, done: 1, failed: 0 });
    queue = ["2"];
    release();
    await first;
    assert.deepEqual(progress.value, { total: 2, done: 1, failed: 0 });
});

test("the total is set at the start of submission", async () => {
    const { app, progress } = setup(state(10, [["a"], ["b"]]));
    const running = app.queuePrompt(0, 1);
    assert.equal(progress.value.total, 20);
    await running;
});

test("every dropped image is taken and other files are ignored", () => {
    const file = (name, type) => ({ name, type });
    const event = { dataTransfer: { types: ["Files"], files: [
        file("a.png", "image/png"), file("b.json", "application/json"), file("c.jpg", "image/jpeg"), file("folder", ""),
    ] } };
    assert.equal(hasFiles(event), true);
    assert.deepEqual(droppedImages(event).map(({ name }) => name), ["a.png", "c.jpg"]);
    assert.equal(hasFiles({ dataTransfer: { types: ["text/plain"], files: [] } }), false);
    assert.equal(hasFiles({}), false);
});

test("pasted screenshots get a unique name and copied files keep theirs", async () => {
    const files = [
        new File(["x"], "image.png", { type: "image/png" }), new File(["y"], "sample (1).jpg", { type: "image/jpeg" }),
        new File(["z"], "note.txt", { type: "text/plain" }),
    ];
    const images = pastedImages(files, new Date(2026, 0, 2, 3, 4, 5));
    assert.deepEqual(images.map(({ name }) => name), ["paste-20260102-030405 (1).png", "sample (1).jpg"]);
    assert.equal(images[0].type, "image/png");
    assert.equal(await images[0].text(), "x");
});

// ComfyUIと同じく、投入のたびに「いま画面にあるタブ」を読む代役。
function tabbedApp(tabs) {
    const wait = () => new Promise((resolve) => setTimeout(resolve, 2));
    const widgets = Object.fromEntries(Object.entries(tabs).map(([name, value]) => {
        const widget = { state: value };
        attachJobValue(widget);
        return [name, widget];
    }));
    const app = {
        sent: [], processingQueue: false, current: Object.keys(tabs)[0],
        async loadGraphData(name) {
            await wait();
            app.current = name;
        },
        async queuePrompt(number, batchCount) {
            app.processingQueue = true;
            for (let i = 0; i < batchCount; i++) {
                widgets[app.current].beforeQueued();
                await wait();
                app.sent.push(`${app.current}:${widgets[app.current].serializeValue().image_name}`);
            }
            app.processingQueue = false;
            return true;
        },
    };
    const messages = [];
    const progress = createProgress({ getQueue: async () => [], getResult: async () => null, onChange() {} });
    installBatchQueue(app, () => [widgets[app.current]], (message) => messages.push(message), progress);
    return { app, messages };
}

test("running three tabs in a row queues each tab once", async () => {
    const { app } = tabbedApp({ A: state(1, [["a"]]), B: state(1, [["b"]]), C: state(1, [["c"]]) });
    await Promise.all([
        app.queuePrompt(0, 1), app.loadGraphData("B"), app.queuePrompt(0, 1), app.loadGraphData("C"), app.queuePrompt(0, 1),
    ]);
    assert.deepEqual(app.sent, ["A:photo0.png", "B:photo0.png", "C:photo0.png"]);
});

test("switching tabs during submission does not mix the remaining jobs", async () => {
    const { app } = tabbedApp({ A: state(3, [["a"]]), B: state(2, [["b"]]) });
    await Promise.all([app.queuePrompt(0, 1), app.loadGraphData("B"), app.queuePrompt(0, 1)]);
    assert.deepEqual(app.sent, ["A:photo0.png", "A:photo1.png", "A:photo2.png", "B:photo0.png", "B:photo1.png"]);
});

test("a double press while a tab is opening queues it once, and a failed load does not block", async () => {
    const { app, messages } = tabbedApp({ A: state(1, [["a"]]), B: state(1, [["b"]]) });
    const load = app.loadGraphData("B");
    const results = await Promise.all([app.queuePrompt(0, 1), app.queuePrompt(0, 1)]);
    await load;
    assert.deepEqual(results, [true, false]);
    assert.deepEqual(app.sent, ["B:photo0.png"]);
    assert.equal(messages.length, 1);

    const broken = { async loadGraphData() { throw new Error("broken"); }, async queuePrompt() { return true; } };
    installBatchQueue(broken, () => [], () => {}, null);
    await assert.rejects(broken.loadGraphData(), /broken/);
    assert.equal(await broken.queuePrompt(0, 1), true);
});

test("the pose is fixed at submission and reused within one submission", async () => {
    const captured = [];
    const poses = createPoseFreezer(async (id) => { captured.push(id); return `pose${captured.length}`; });
    const studio = (data, inputs = {}) => ({ 508: {
        class_type: "VNCCS_PoseStudio", inputs: { pose_data: JSON.stringify(data), ...inputs },
    } });
    const frozen = async (output) => {
        await poses.freeze(output);
        return JSON.parse(output[508].inputs.pose_data).qwen_batch_pose;
    };
    assert.equal(await frozen(studio({ pose: 1 })), "pose1");
    assert.equal(await frozen(studio({ pose: 1 })), "pose1");
    assert.equal(await frozen(studio({ pose: 2 })), "pose2");
    poses.reset();
    assert.equal(await frozen(studio({ pose: 1 })), "pose3");
    assert.equal(await frozen(studio({ pose: 1 }, { pose_image: ["9", 0] })), undefined);
    assert.equal(await frozen(studio({ pose: 1 }, { camera_prompt: ["9", 0] })), undefined);
    assert.equal(await frozen(studio({ export: { editor_mode: "animation" } })), undefined);
    assert.equal(await frozen(studio({ export: { debugMode: true } })), undefined);
});
