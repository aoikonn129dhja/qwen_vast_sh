// 画面に依存しない処理。Node.jsのテストからも読み込む。

// 全組み合わせを作る。同じ画像のプロンプト違いが続けて並ぶ順にする。
export function buildJobs({ images, prompts }) {
    const rows = prompts.filter((row) => row.enabled);
    if (!images.length) return { jobs: [], error: "画像を選択してください" };
    if (!rows.length) return { jobs: [], error: "有効なプロンプトがありません" };
    const empty = rows.find((row) => !row.text.trim());
    if (empty) return { jobs: [], error: `${prompts.indexOf(empty) + 1}番目のプロンプトが空です` };
    return {
        error: null,
        jobs: images.flatMap((image) => rows.map((row) => ({
            image: image.file,
            image_name: image.name,
            prompt: row.text,
        }))),
    };
}

export function hasFiles(event) {
    return [...(event.dataTransfer?.types ?? [])].includes("Files");
}

// dataTransferはイベント処理が終わると空になるため、awaitより前に呼ぶこと。
export function droppedImages(event) {
    return [...event.dataTransfer.files].filter((file) => file.type.startsWith("image/"));
}

// スクリーンショットなどは必ずimage.pngという名前で渡されるので、日時の名前に変える。
// 末尾の「 (番号)」は、保存した画像の名前を整えるスクリプトが必要とする形式。
export function pastedImages(files, now = new Date()) {
    const two = (value) => String(value).padStart(2, "0");
    const date = `${now.getFullYear()}${two(now.getMonth() + 1)}${two(now.getDate())}`;
    const time = `${two(now.getHours())}${two(now.getMinutes())}${two(now.getSeconds())}`;
    return [...files].filter((file) => file.type.startsWith("image/")).map((file, index) => (
        file.name === "image.png" ? new File([file], `paste-${date}-${time} (${index + 1}).png`, { type: file.type }) : file
    ));
}

// 一括生成の進捗を数える。通知の回数ではなくサーバーのキューと履歴から求めるので、
// 接続が途切れて通知を取りこぼしても、次の更新で正しい件数に戻る。
// getQueue: キューに残っているIDの配列 / getResult: 履歴の結果（履歴に無ければnull）
export function createProgress({ getQueue, getResult, onChange }) {
    let planned = 0;
    let results = new Map();
    let running = false;
    let again = false;
    const count = (value) => [...results.values()].filter((result) => result === value).length;

    async function refresh() {
        again = true;
        if (running) return;
        running = true;
        try {
            while (again) {
                again = false;
                // キューより先にIDを控える。逆順だと、取得中に追加されたIDを終了済みと誤る。
                const waiting = [...results.keys()].filter((id) => results.get(id) === null);
                if (!waiting.length) break;
                const queued = new Set(await getQueue());
                for (const id of waiting.filter((item) => !queued.has(item))) {
                    results.set(id, (await getResult(id)) === "success" ? "success" : "failed");
                    onChange();
                }
            }
        } catch (error) {
            console.warn("一括生成の進捗を取得できませんでした。次の更新で再取得します", error);
        } finally {
            running = false;
        }
    }

    return {
        refresh,
        // 前回分がすべて終わっていれば0から、残っていれば合算して数える。
        start(jobCount) {
            if (planned === results.size && !count(null)) {
                planned = 0;
                results = new Map();
            }
            planned += jobCount;
            onChange();
        },
        add(id) {
            results.set(id, null);
            onChange();
            return refresh();
        },
        // 途中で投入に失敗した分は合計から外す。
        endSubmission() {
            planned = results.size;
            onChange();
        },
        get value() {
            return { total: planned, done: count("success"), failed: count("failed") };
        },
    };
}

// app.queuePrompt を「組み合わせの数だけキューに入れる」動作に置き換える。
// ComfyUIは1件ごとに widget.beforeQueued を呼ぶので、そこで次の組み合わせへ進める。
export function installBatchQueue(app, findWidgets, notify, progress) {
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
        progress.start(batchCount * jobs.length);
        widget.batch = { jobs, next: 0, current: 0 };
        try {
            return await original.call(app, number, batchCount * jobs.length, ...rest);
        } finally {
            submitting = false;
            // 別の投入処理が動いていた場合は、その処理がこのあと続きを投入する。
            if (!app.processingQueue) {
                widget.batch = null;
                progress.endSubmission();
            }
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
