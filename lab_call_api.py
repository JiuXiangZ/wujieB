from dotenv import load_dotenv
import os, requests

load_dotenv()                        # 自动读同目录的 .env
key = os.environ["DS_API_KEY"]       # 键名已确认

resp = requests.post(
    "https://api.deepseek.com/chat/completions",   # 地址/模型名按你申请时的文档填
    headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
    json={"model": "deepseek-chat",
          "messages": [{"role": "user", "content": "说一句你好"}]},
    timeout=60)

print(resp.status_code)
print(resp.text[:500])