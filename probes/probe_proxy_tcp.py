"""probe 容器能否连到 WSL 里跑的代理（8899）。不消耗模型额度。"""
import socket
import sys

HOSTS = sys.argv[1:] or ["172.28.95.253", "host.docker.internal", "gateway.docker.internal"]

for h in HOSTS:
    try:
        s = socket.create_connection((h, 8899), 3)
        s.close()
        print(f"{h}: OPEN")
    except Exception as exc:
        print(f"{h}: {type(exc).__name__} {exc}")
