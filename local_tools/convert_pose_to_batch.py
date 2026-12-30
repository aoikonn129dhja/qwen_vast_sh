"""カレントディレクトリのポーズスタジオ用ワークフローJSONを、一括生成版に上書き変換する。

実行: 変換したいJSONのあるフォルダで python convert_pose_to_batch.py
画像読み込みノードを「一括生成の入力」に置き換えるだけで、ほかの設定は変更しない。
"""

import json
import os
from pathlib import Path
import sys

# プロンプトはポーズスタジオ側を使う。空だと一括生成ノードが実行を拒否するため、仮の文字を入れる。
JOB = json.dumps({"images": [], "prompts": [{"enabled": True, "text": "あ"}]},
                 ensure_ascii=False, separators=(",", ":"))


def convert(workflow):
    """workflowを書き換える。対象外なら理由を返し、変換したらNoneを返す。"""
    nodes = workflow.get("nodes") if isinstance(workflow, dict) else None
    if not isinstance(nodes, list):
        return "ComfyUIのワークフローではない"
    types = [node.get("type") for node in nodes]
    if "VNCCS_PoseStudio" not in types:
        return "ポーズスタジオがない"
    if "QwenBatchInput" in types:
        return "変換済み"
    loaders = [node for node in nodes if node.get("type") == "LoadImageWithFilename"]
    if len(loaders) != 1:
        return f"LoadImageWithFilenameが{len(loaders)}個ある（1個のときだけ変換）"
    loader = loaders[0]
    outputs = loader.get("outputs", [])
    if [output.get("name") for output in outputs] != ["image", "mask", "filename"]:
        return "画像読み込みノードの出力が想定と異なる"
    if outputs[1].get("links"):
        return "画像読み込みノードのmaskが使われている"

    # imageとfilenameの出力番号は両ノードで同じなので、IDを保てば接続はそのまま使える。
    outputs[1] = {"name": "prompt", "type": "STRING", "links": []}
    loader.update({
        "type": "QwenBatchInput",
        "inputs": [],
        "properties": {"Node name for S&R": "QwenBatchInput"},
        "widgets_values": [JOB],
        "widgets_values_named": {"job": JOB},
    })
    return None


def convert_file(path):
    text = path.read_bytes().decode("utf-8-sig")
    workflow = json.loads(text)
    reason = convert(workflow)
    if reason is None:
        style = {"indent": 2} if "\n" in text.strip() else {"separators": (",", ":")}
        result = json.dumps(workflow, ensure_ascii=False, **style)
        if "\r\n" in text:
            result = result.replace("\n", "\r\n")
        # 書き込みの途中で失敗しても、元のJSONが壊れないようにする。
        temporary = path.with_name(path.name + ".tmp")
        temporary.write_bytes(result.encode("utf-8"))
        os.replace(temporary, path)
    return reason


def main():
    converted = failed = 0
    paths = sorted(path for path in Path.cwd().iterdir() if path.is_file() and path.suffix.lower() == ".json")
    for path in paths:
        try:
            reason = convert_file(path)
        except (OSError, ValueError) as error:
            failed += 1
            print(f"失敗: {path.name}: {error}")
            continue
        if reason is None:
            converted += 1
            print(f"変換: {path.name}")
        else:
            print(f"対象外: {path.name}: {reason}")
    print(f"変換 {converted}件 / 対象外 {len(paths) - converted - failed}件 / 失敗 {failed}件")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
