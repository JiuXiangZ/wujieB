"""模型网关体检探针（2026-11-25）

用途：搞清「开关开」那局为什么每次都 HTTP 502 —— 是网络、代理、密钥，还是网关本身。
只做只读探测：先 GET /models（不计费），再发一次 max_tokens=1 的极小请求确认链路。

用法（在容器里跑，宿主直接跑也行）：
  python probes/probe_gateway.py
密钥从环境变量读：DS_API_KEY（本机）或 UESTC_MODEL_API_KEY（框架注入）。
"""
import json
import os
import socket
import sys
import urllib.error
import urllib.request


def mask(value):
    if not value:
        return "(空)"
    return f"{value[:6]}…{value[-4:]}（长度 {len(value)}）" if len(value) > 12 else "(短值)"


def probe_env():
    print("== 环境 ==")
    for name in ("UESTC_MODEL_NAME", "UESTC_MODEL_API_URL", "EVALUATION_API_URL",
                 "EVALUATION_API_TOKEN", "HTTP_PROXY", "HTTPS_PROXY", "http_proxy",
                 "https_proxy", "NO_PROXY"):
        value = os.environ.get(name)
        if name.endswith("TOKEN") or name.endswith("KEY"):
            print(f"  {name} = {mask(value)}")
        else:
            print(f"  {name} = {value!r}")


def dns_and_port(host, port=443):
    try:
        addrs = sorted({info[4][0] for info in socket.getaddrinfo(host, port)})
        print(f"  DNS {host} → {addrs}")
        sock = socket.create_connection((host, port), timeout=8)
        sock.close()
        print(f"  TCP {host}:{port} → OK")
        return True
    except Exception as exc:                     # noqa: BLE001 - 探针就是要吞异常
        print(f"  {host}:{port} → 失败 {type(exc).__name__}: {exc}")
        return False


def http_call(label, method, url, key, payload=None):
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    data = json.dumps(payload).encode() if payload else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read(4000).decode("utf-8", "replace")
            print(f"  {label}: HTTP {resp.status}  {body[:200]!r}")
            return resp.status, body
    except urllib.error.HTTPError as err:
        body = err.read(4000).decode("utf-8", "replace")
        print(f"  {label}: HTTP {err.code}  {body[:300]!r}")
        return err.code, body
    except Exception as exc:                     # noqa: BLE001
        print(f"  {label}: 失败 {type(exc).__name__}: {exc}")
        return None, ""


def main():
    probe_env()
    key = (os.environ.get("UESTC_MODEL_API_KEY") or os.environ.get("DS_API_KEY") or "").strip()
    print(f"== 密钥 == {mask(key)}")
    if not key:
        print("没有密钥，只做网络探测")
    model = os.environ.get("UESTC_MODEL_NAME") or "deepseek-chat"

    targets = [
        ("DeepSeek", "https://api.deepseek.com/models", "https://api.deepseek.com/v1/chat/completions"),
        ("UESTC", "https://api.uestcai.top/v1/models", "https://api.uestcai.top/v1/chat/completions"),
    ]
    for label, models_url, chat_url in targets:
        print(f"== {label} ==")
        host = models_url.split("/")[2]
        dns_and_port(host)
        if key:
            http_call(f"{label} GET /models", "GET", models_url, key)
            http_call(f"{label} POST chat(max_tokens=1)", "POST", chat_url, key, {
                "model": model,
                "messages": [{"role": "user", "content": "ping"}],
                "max_tokens": 1, "stream": False,
            })
    print("== 结束 ==")
    return 0


if __name__ == "__main__":
    sys.exit(main())
