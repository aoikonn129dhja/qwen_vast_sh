// 画面に依存しない処理。Node.jsのテストからも読み込む。

export function defaultName(index) {
    return index < 26 ? String.fromCharCode(65 + index) : String(index + 1);
}

// 全組み合わせを作る。同じ画像のプロンプト違いが続けて並ぶ順にする。
export function buildJobs({ images, prompts }) {
    const rows = prompts
        .map((row, index) => ({ ...row, name: row.name.trim() || defaultName(index) }))
        .filter((row) => row.enabled);
    if (!images.length) return { jobs: [], error: "画像を選択してください" };
    if (!rows.length) return { jobs: [], error: "有効なプロンプトがありません" };
    const empty = rows.find((row) => !row.text.trim());
    if (empty) return { jobs: [], error: `プロンプト「${empty.name}」の本文が空です` };
    return {
        error: null,
        jobs: images.flatMap((image) => rows.map((row) => ({
            image: image.file,
            image_name: image.name,
            prompt: row.text,
            prompt_name: row.name,
        }))),
    };
}

// app.queuePrompt を「組み合わせの数だけキューに入れる」動作に置き換える。
// ComfyUIは1件ごとに widget.beforeQueued を呼ぶので、そこで次の組み合わせへ進める。
export function installBatchQueue(app, findWidgets, notify) {
    const original = app.queuePrompt;
    let submitting = false;
    app.queuePrompt = async function (number, batchCount = 1, ...rest) {
        const widgets = findWidgets();
        if (!widgets.length) return original.call(app, number, batchCount, ...rest);
        const [widget] = widgets;
        const refuse = (message) => {
            notify(message);
            return false;
        };
        if (submitting) return refuse("前回の一括生成をキューに追加中です");
        if (widgets.length > 1) return refuse("「一括生成の入力」は1つだけ有効にしてください");
        if (widget.uploading) return refuse("画像のアップロードが終わるまで待ってください");
        const { jobs, error } = buildJobs(widget.state);
        if (error) return refuse(error);

        submitting = true;
        widget.batch = { jobs, next: 0, current: 0 };
        try {
            return await original.call(app, number, batchCount * jobs.length, ...rest);
        } finally {
            submitting = false;
            // 別の投入処理が動いていた場合は、その処理がこのあと続きを投入する。
            if (!app.processingQueue) widget.batch = null;
        }
    };
}

export function attachJobValue(widget) {
    widget.beforeQueued = () => {
        const { batch } = widget;
        if (!batch) return;
        batch.current = batch.next;
        batch.next = (batch.next + 1) % batch.jobs.length;
    };
    widget.serializeValue = () => {
        const { batch } = widget;
        return (batch ? batch.jobs[batch.current] : buildJobs(widget.state).jobs[0]) ?? null;
    };
}
