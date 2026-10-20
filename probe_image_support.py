"""模型识图能力探测（打包版）—— 一次性验证「上游模型能不能收图」。

用途
    在官方平台 / 本地环境各跑一次，确认两件事：
      (1) 上游模型是否真的接收图片（用 token 差判定）；
      (2) 它能否从游戏截图里读出内容（用回答与画面比对）。

怎么用（两种环境，自动判断，优先官方网关）
    A. 官方网关：需要环境变量 UESTC_MODEL_API_URL + UESTC_MODEL_API_KEY
       （或 EVALUATION_API_TOKEN）+ UESTC_MODEL_NAME
    B. 本地直连：需要环境变量 DS_API_KEY（走 api.deepseek.com）
    命令：
        python probe_image_support.py [截图路径]
    默认截图：archive/frame_reset.png

成本
    每次运行 = 2 次调用（1 次纯文本对照 + 1 次带图）。

判定标准
    token 差 > 100 且回答与画面相符 → 能收图
    token 差 ≈ 0                    → 图被丢弃（纯文本模型）
    其他                            → 脚本会打印完整响应体，人工判断

—— 历史实测记录（2026-10-20，本地直连 api.deepseek.com）——
    纯文本 token: 15 | 带图 token: 215 | 差值: 200（= 256x160 小图的图像开销）
    带图回答: "蓝色、沙黄色、红色" —— 与画面相符（蓝天 / 沙丘 / 血条与物品图标）
    无图回答: "蓝色、白色"       —— 泛泛而谈，说明「答得像 Minecraft」本身不能当证据
    判定: 能收图（响应体里 model 字段为 deepseek-flash，与配置的 deepseek-chat 名称不一致）
"""

import base64
import json
import os
import sys
from pathlib import Path

import requests
from dotenv import load_dotenv

B = Path(__file__).resolve().parent
load_dotenv(B / ".env")

QUESTION = "画面里主要有哪些颜色？只回答三个词。"
TOKEN_DELTA_THRESHOLD = 100


def resolve_endpoint():
    """返回 (url, key, model_name, 标签)。优先官方网关，其次本地直连。"""
    url = os.environ.get("UESTC_MODEL_API_URL")
    key = os.environ.get("UESTC_MODEL_API_KEY") or os.environ.get("EVALUATION_API_TOKEN")
    if url and key:
        return url, key, os.environ.get("UESTC_MODEL_NAME") or "unknown", "官方网关"
    key = os.environ.get("DS_API_KEY")
    if key:
        return "https://api.deepseek.com/v1/chat/completions", key, \
               os.environ.get("UESTC_MODEL_NAME") or "deepseek-chat", "本地直连"
    print("ERROR: 没有找到可用的 API 凭据。")
    print("  官方网关：UESTC_MODEL_API_URL + UESTC_MODEL_API_KEY（或 EVALUATION_API_TOKEN）")
    print("  本地直连：DS_API_KEY")
    sys.exit(2)


def call(url, key, model, content):
    """发一次请求，返回 (状态码, 响应体文本)。"""
    payload = {"model": model,
               "messages": [{"role": "user", "content": content}],
               "max_tokens": 64,
               "stream": False}
    response = requests.post(url,
                             headers={"Authorization": f"Bearer {key}",
                                      "Content-Type": "application/json"},
                             json=payload, timeout=60)
    return response.status_code, response.text


def main():
    image_path = Path(sys.argv[1]) if len(sys.argv) > 1 else B / "archive/frame_reset.png"
    if not image_path.is_file():
        print(f"ERROR: 找不到截图 {image_path}")
        sys.exit(2)

    url, key, model, label = resolve_endpoint()
    image_b64 = base64.b64encode(image_path.read_bytes()).decode()
    print(f"端点: {label} | url: {url} | 配置模型名: {model}")
    print(f"截图: {image_path.name} ({image_path.stat().st_size} 字节)")
    print("")

    # 第 1 次：纯文本对照（基线）
    status_text, body_text = call(url, key, model, [{"type": "text", "text": QUESTION}])
    print(f"[1/2 纯文本对照] HTTP {status_text}")
    if status_text != 200:
        print(body_text[:800])
        sys.exit(1)
    data_text = json.loads(body_text)
    tokens_text = data_text["usage"]["total_tokens"]
    print(f"    token: {tokens_text}")

    # 第 2 次：带图（唯一变量就是这张图）
    content_image = [
        {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{image_b64}"}},
        {"type": "text", "text": QUESTION},
    ]
    status_image, body_image = call(url, key, model, content_image)
    print(f"[2/2 带图提问] HTTP {status_image}")
    if status_image != 200:
        print(body_image[:800])
        sys.exit(1)
    data_image = json.loads(body_image)
    tokens_image = data_image["usage"]["total_tokens"]
    answer = data_image["choices"][0]["message"]["content"].strip()
    served_model = data_image.get("model", "?")
    print(f"    token: {tokens_image}")
    print(f"    回答: {answer}")

    delta = tokens_image - tokens_text
    if delta > TOKEN_DELTA_THRESHOLD:
        verdict = "能收图"
    elif delta <= 5:
        verdict = "图被丢弃（纯文本模型）"
    else:
        verdict = "不确定，需人工比对回答与画面"

    print("")
    print("---------- 可粘贴记录 ----------")
    print(f"端点: {label}")
    print(f"响应体自报模型: {served_model}")
    print(f"纯文本 token: {tokens_text}")
    print(f"带图 token: {tokens_image}")
    print(f"差值: {delta}")
    print(f"带图回答: {answer}")
    print(f"判定: {verdict}")
    print("-------------------------------")


if __name__ == "__main__":
    main()
