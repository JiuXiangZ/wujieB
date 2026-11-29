import urllib.request

try:
    r = urllib.request.urlopen("https://api.deepseek.com", timeout=10)
    print("WSL egress OK", r.status)
except Exception as exc:
    print("WSL egress FAIL", type(exc).__name__, exc)
