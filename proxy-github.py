"""只为 git push 用的本地 HTTPS 代理。

背景：本机 hosts 把 github.com 指到 127.0.0.1（`C:\\Windows\\System32\\drivers\\etc\\hosts`
第 66 行），而改 hosts 需要管理员权限。这个代理在 CONNECT 阶段直接把
github.com 换成它的真实 IP，绕开 DNS，不动系统文件。

用法：
    python proxy-github.py            # 监听 127.0.0.1:8899
    $env:HTTPS_PROXY="http://127.0.0.1:8899"; git push

证书仍按客户端请求的 server_hostname=github.com 校验，所以 TLS 正常。
"""
import socket
import threading
import urllib.parse

LISTEN_HOST = "127.0.0.1"
LISTEN_PORT = 8899
BUFSIZE = 8192

# 真实 IP 由外部 DNS（223.5.5.5）解析得到，443 已实测开放
HOST_MAP = {
    "github.com": "20.205.243.166",
    "api.github.com": "20.205.243.166",
    "codeload.github.com": "20.205.243.166",
}


def pipe(src, dst):
    try:
        while True:
            data = src.recv(BUFSIZE)
            if not data:
                break
            dst.sendall(data)
    except Exception:
        pass
    finally:
        for s in (src, dst):
            try:
                s.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass


def connect_target(host, port):
    real = HOST_MAP.get(host, host)
    remote = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    remote.settimeout(15)
    remote.connect((real, port))
    remote.settimeout(None)
    return remote


def parse_hostport(target):
    target = target.split("/", 1)[0].split("?", 1)[0]
    if target.startswith("["):
        end = target.find("]")
        host = target[1:end]
        rest = target[end + 1:]
        port = int(rest.lstrip(":")) if rest.lstrip(":") else 443
    elif ":" in target:
        host, port = target.rsplit(":", 1)
        port = int(port)
    else:
        host, port = target, 443
    return host, port


def handle(client):
    try:
        request = b""
        while b"\r\n\r\n" not in request:
            chunk = client.recv(4096)
            if not chunk:
                return
            request += chunk

        lines = request.decode("latin-1").split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) < 3:
            client.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            return
        method, target, _ = parts

        if method == "CONNECT":
            host, port = parse_hostport(target)
            real = HOST_MAP.get(host, host)
            print(f"[gh-proxy] CONNECT {host}:{port} -> {real}", flush=True)
            remote = connect_target(host, port)
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            t1 = threading.Thread(target=pipe, args=(client, remote), daemon=True)
            t2 = threading.Thread(target=pipe, args=(remote, client), daemon=True)
            t1.start(); t2.start(); t1.join(); t2.join()
            return

        parsed = urllib.parse.urlparse(target)
        host = parsed.hostname
        port = parsed.port or 80
        path = (parsed.path or "/") + (("?" + parsed.query) if parsed.query else "")
        print(f"[gh-proxy] {method} {host}:{port}{path[:40]}", flush=True)
        remote = connect_target(host, port)
        head = [f"{method} {path} HTTP/1.1"]
        for h in lines[1:]:
            if not h:
                continue
            head.append(f"Host: {host}" if h.lower().startswith("host:") else h)
        remote.sendall(("\r\n".join(head) + "\r\n\r\n").encode("latin-1"))
        t1 = threading.Thread(target=pipe, args=(client, remote), daemon=True)
        t2 = threading.Thread(target=pipe, args=(remote, client), daemon=True)
        t1.start(); t2.start(); t1.join(); t2.join()
    except Exception as exc:
        print(f"[gh-proxy] error: {type(exc).__name__}: {exc}", flush=True)
    finally:
        try:
            client.close()
        except Exception:
            pass


def main():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((LISTEN_HOST, LISTEN_PORT))
    srv.listen(32)
    print(f"[gh-proxy] listening on {LISTEN_HOST}:{LISTEN_PORT} map={HOST_MAP}", flush=True)
    while True:
        c, _ = srv.accept()
        threading.Thread(target=handle, args=(c,), daemon=True).start()


if __name__ == "__main__":
    main()
