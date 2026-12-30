"""複数画像 x 複数プロンプトの入力ノード。

組み合わせの展開は web/batch_input.js が行い、1件ずつ別のジョブとしてキューに入れる。
このノードが実行時に受け取るのは、そのうちの1件だけ。
"""

import asyncio
import functools
import hashlib
import json
import os
import re
import time

import folder_paths
import node_helpers
import nodes
import numpy as np
import torch
from aiohttp import web
from PIL import Image, ImageOps
from server import PromptServer


def output_name(image_name):
    """SaveImage の filename_prefix に渡せる、拡張子なしの元の名前を返す。"""
    stem = os.path.splitext(image_name)[0]
    # % は SaveImage の置換記号、/ はサブフォルダとして解釈されるため置き換える。
    return re.sub(r'[<>:"/\\|?*%\x00-\x1f]', "_", stem).strip(" .")


class QwenBatchInput:
    CATEGORY = "image"
    DESCRIPTION = "複数の画像と複数のプロンプトを登録し、全組み合わせを1件ずつキューに入れます。"
    RETURN_TYPES = ("IMAGE", "STRING", "STRING")
    RETURN_NAMES = ("image", "prompt", "filename")
    FUNCTION = "load"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"job": ("QWEN_BATCH_JOB", {})}}

    @classmethod
    def VALIDATE_INPUTS(cls, job):
        keys = ("image", "image_name", "prompt")
        if not isinstance(job, dict) or not all(isinstance(job.get(key), str) for key in keys):
            return "画像とプロンプトを1つ以上登録してください"
        if not folder_paths.exists_annotated_filepath(job["image"]):
            return f"画像が見つかりません: {job['image']}"
        return True

    def load(self, job):
        path = folder_paths.get_annotated_filepath(job["image"])
        image = node_helpers.pillow(Image.open, path)
        image = node_helpers.pillow(ImageOps.exif_transpose, image).convert("RGB")
        pixels = torch.from_numpy(np.array(image).astype(np.float32) / 255.0)[None,]
        return (pixels, job["prompt"], output_name(job["image_name"]))


POSE_KEY = "qwen_batch_pose"
# ポーズスタジオの画面側は、3Dモデルの準備を最大120秒待つ。
POSE_TIMEOUT = 130


def pose_path(pose_id):
    if not re.fullmatch(r"[0-9a-f]{64}", str(pose_id)):
        raise ValueError("ポーズ画像のIDが不正です")
    return os.path.join(folder_paths.get_temp_directory(), f"qwen_batch_pose_{pose_id}.json")


def use_saved_pose(generate):
    """投入時に保存したポーズ画像があれば、画面へ要求せずにそれを使う。"""

    @functools.wraps(generate)
    def wrapper(self, pose_data="{}", *args, **kwargs):
        try:
            pose_id = json.loads(pose_data).get(POSE_KEY)
        except (AttributeError, TypeError, ValueError):
            pose_id = None
        if pose_id:
            try:
                with open(pose_path(pose_id), encoding="utf-8") as file:
                    pose_data = file.read()
            except FileNotFoundError:
                raise RuntimeError("保存したポーズ画像がありません。もう一度実行ボタンを押してください") from None
            # unique_id が無ければ、ポーズスタジオは画面への要求を行わない。
            kwargs["unique_id"] = None
        return generate(self, pose_data, *args, **kwargs)

    wrapper.uses_saved_pose = True
    return wrapper


def save_pose(source):
    """画面から届いたポーズ画像を、内容から決まるIDで保存し直す。"""
    with open(source, encoding="utf-8") as file:
        data = json.load(file)
    os.remove(source)
    if data.get("sync_error"):
        raise RuntimeError(data["sync_error"])
    data.pop("node_id", None)
    data.pop("sync_token", None)
    text = json.dumps(data, sort_keys=True)
    pose_id = hashlib.sha256(text.encode()).hexdigest()
    target = pose_path(pose_id)
    with open(f"{target}.tmp", "w", encoding="utf-8") as file:
        file.write(text)
    os.replace(f"{target}.tmp", target)
    return pose_id


@PromptServer.instance.routes.post("/qwen_batch/pose")
async def receive_pose(request):
    try:
        body = await request.json()
        # ポーズスタジオが保存に使うファイル名と同じ規則で組み立てる。
        name = re.sub(r"[^A-Za-z0-9_-]+", "_", f"{body['node_id']}_{body['token']}").strip("_")[:128]
        studio = nodes.NODE_CLASS_MAPPINGS["VNCCS_PoseStudio"]
        if not getattr(studio.generate, "uses_saved_pose", False):
            studio.generate = use_saved_pose(studio.generate)
        source = os.path.join(folder_paths.get_temp_directory(), f"vnccs_debug_{name}.json")
        deadline = time.monotonic() + POSE_TIMEOUT
        while not os.path.exists(source):
            if time.monotonic() > deadline:
                raise TimeoutError("ポーズスタジオから画像が届きませんでした")
            await asyncio.sleep(0.1)
        return web.json_response({"id": save_pose(source)})
    except Exception as error:
        return web.json_response({"error": str(error) or type(error).__name__}, status=500)


NODE_CLASS_MAPPINGS = {"QwenBatchInput": QwenBatchInput}
NODE_DISPLAY_NAME_MAPPINGS = {"QwenBatchInput": "一括生成の入力"}
WEB_DIRECTORY = "./web"
