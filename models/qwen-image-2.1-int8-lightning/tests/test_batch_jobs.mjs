// 実行: node --test tests/test_batch_jobs.mjs
import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import test from "node:test";

const source = await readFile(new URL("../custom_nodes/ComfyUI-QwenBatchInput/web/batch_jobs.js", import.meta.url));
const { attachJobValue, buildJobs, defaultName, installBatchQueue } =
    await import(`data:text/javascript;base64,${source.toString("base64")}`);

const state = (images, rows) => ({
    images: Array.from({ length: images }, (_, i) => ({ file: `qwen_batch/${i}.png`, name: `photo${i}.png` })),
    prompts: rows.map(([name, text, enabled = true]) => ({ name, text, enabled })),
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
    installBatchQueue(app, () => widgets, (message) => messages.push(message));
    return { app, widget, widgets, messages };
}
const labels = (jobs) => jobs.map((job) => `${job.image_name}:${job.prompt_name}`);

test("10 images x 3 prompts makes 30 distinct jobs", async () => {
    const { app, widget } = setup(state(10, [["A", "a"], ["B", "b"], ["C", "c"]]));
    const options = { queueNodeIds: ["1"] };
    assert.equal(await app.queuePrompt(0, 1, options), true);
    assert.equal(new Set(labels(app.sent)).size, 30);
    assert.deepEqual(labels(app.sent).slice(0, 4), ["photo0.png:A", "photo0.png:B", "photo0.png:C", "photo1.png:A"]);
    assert.equal(app.sent[1].prompt, "b");
    assert.equal(app.options, options);
    assert.equal(widget.batch, null);
});

test("batch count repeats every combination", async () => {
    const { app } = setup(state(2, [["A", "a"], ["B", "b"]]));
    await app.queuePrompt(0, 2);
    assert.equal(app.sent.length, 8);
    assert.deepEqual(labels(app.sent).slice(0, 4), labels(app.sent).slice(4));
});

test("disabled rows are skipped and blank names use the row letter", () => {
    const { jobs } = buildJobs(state(1, [["A", "a", false], [" ", "b"]]));
    assert.deepEqual(labels(jobs), ["photo0.png:B"]);
    assert.equal(defaultName(26), "27");
});

test("incomplete input is not queued", async () => {
    for (const value of [state(0, [["A", "a"]]), state(1, [["A", "a", false]]), state(1, [["A", " "]])]) {
        const { app, messages } = setup(value);
        assert.equal(await app.queuePrompt(0, 1), false);
        assert.equal(app.sent.length, 0);
        assert.equal(messages.length, 1);
    }
});

test("a second press while submitting, an upload, and two nodes are refused", async () => {
    const first = setup(state(2, [["A", "a"]]));
    const running = first.app.queuePrompt(0, 1);
    assert.equal(await first.app.queuePrompt(0, 1), false);
    await running;
    assert.equal(first.app.sent.length, 2);

    const second = setup(state(1, [["A", "a"]]));
    second.widget.uploading = true;
    assert.equal(await second.app.queuePrompt(0, 1), false);

    const third = setup(state(1, [["A", "a"]]));
    third.widgets.push(third.widget);
    assert.equal(await third.app.queuePrompt(0, 1), false);
});

test("an aborted submission starts over from the first job", async () => {
    const { app } = setup(state(3, [["A", "a"]]), 1);
    await app.queuePrompt(0, 1);
    app.sent.length = 0;
    await app.queuePrompt(0, 1);
    assert.deepEqual(labels(app.sent), ["photo0.png:A"]);
});

test("workflows without the node are untouched", async () => {
    const { app, widgets } = setup(state(3, [["A", "a"]]));
    widgets.length = 0;
    await app.queuePrompt(0, 1);
    assert.equal(app.sent.length, 1);
});
