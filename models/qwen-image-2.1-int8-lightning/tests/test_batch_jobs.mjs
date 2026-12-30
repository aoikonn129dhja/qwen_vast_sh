// 実行: node --test tests/test_batch_jobs.mjs
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const source = await readFile(new URL("../custom_nodes/ComfyUI-QwenBatchInput/web/batch_jobs.js", import.meta.url));
const { attachJobValue, buildJobs, createProgress, droppedImages, hasFiles, installBatchQueue, pastedImages } =
    await import(`data:text/javascript;base64,${source.toString("base64")}`);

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
