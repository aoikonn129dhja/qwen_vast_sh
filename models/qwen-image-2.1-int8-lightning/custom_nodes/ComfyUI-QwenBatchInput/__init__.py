"""複数画像 x 複数プロンプトの入力ノード。

組み合わせの展開は web/batch_input.js が行い、1件ずつ別のジョブとしてキューに入れる。
このノードが実行時に受け取るのは、そのうちの1件だけ。
"""

import os
import re

import folder_paths
import node_helpers
import numpy as np
import torch
from PIL import Image, ImageOps


def output_name(image_name, prompt_name):
    """SaveImage の filename_prefix に渡せる「元の名前_プロンプト名」を返す。"""
    stem = os.path.splitext(image_name)[0]
    # % は SaveImage の置換記号、/ はサブフォルダとして解釈されるため置き換える。
    return re.sub(r'[<>:"/\\|?*%\x00-\x1f]', "_", f"{stem}_{prompt_name}").strip(" .")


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
        keys = ("image", "image_name", "prompt", "prompt_name")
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
        return (pixels, job["prompt"], output_name(job["image_name"], job["prompt_name"]))


NODE_CLASS_MAPPINGS = {"QwenBatchInput": QwenBatchInput}
NODE_DISPLAY_NAME_MAPPINGS = {"QwenBatchInput": "一括生成の入力"}
WEB_DIRECTORY = "./web"
