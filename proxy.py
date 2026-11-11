"""
最小 HTTP(S) 代理，支持 CONNECT 隧道和普通 HTTP 转发。
宿主机运行后监听 0.0.0.0:8899，容器内设 HTTPS_PROXY=http://host.docker.internal:8899
"""
import socket
import threading
import urllib.parse
import sys

LISTEN_HOST = "0.0.0.0"
LISTEN_PORT = 8899
BUFSIZE = 8192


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
        try: src.shutdown(socket.SHUT_RD)
        except: pass
        try: dst.shutdown(socket.SHUT_WR)
        except: pass


def connect_target(host, port):
    remote = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    remote.settimeout(10)
    remote.connect((host, port))
    remote.settimeout(None)
    return remote


def parse_hostport(target):
    """健壮解析 host:port，忽略 path/query/fragment。"""
    # 先去掉 path 部分（第一个 / 之后的全部）
    target = target.split("/", 1)[0]
    target = target.split("?", 1)[0]
    # 处理 IPv6 [::1]:port 格式
    if target.startswith("["):
        rbracket = target.find("]")
        host = target[1:rbracket]
        port_part = target[rbracket+1:]  # 可能是 :port 或空
        port = int(port_part.lstrip(":")) if port_part.lstrip(":") else 80
    else:
        if ":" in target:
            host, port = target.rsplit(":", 1)
            port = int(port)
        else:
            host, port = target, 80
    return host, port


def handle(client):
    try:
        request = b""
        while b"\r\n\r\n" not in request:
            chunk = client.recv(4096)
            if not chunk:
                client.close()
                return
            request += chunk

        lines = request.decode("latin-1").split("\r\n")
        method_line = lines[0]
        parts = method_line.split(" ")
        if len(parts) < 3:
            client.sendall(b"HTTP/1.1 400 Bad Request\r\n\r\n")
            client.close()
            return
        method, target, _ = parts

        print(f"[proxy] {method} {target[:80]}", flush=True)

        # 处理 CONNECT（HTTPS 隧道）
        if method == "CONNECT":
            host, port = parse_hostport(target)
            print(f"[proxy] CONNECT → {host}:{port}", flush=True)
            remote = connect_target(host, port)
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            t1 = threading.Thread(target=pipe, args=(client, remote), daemon=True)
            t2 = threading.Thread(target=pipe, args=(remote, client), daemon=True)
            t1.start(); t2.start()
            t1.join(); t2.join()
            return

        # 处理普通 HTTP（完整 URL 转发）
        # 从完整 URL 里提取 host
        url = target
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query

        print(f"[proxy] HTTP {method} → {host}:{port}{path[:50]}", flush=True)

        remote = connect_target(host, port)

        # 重建请求（去掉绝对 URL，用相对路径）
        new_lines = [f"{method} {path} HTTP/1.1"]
        for h in lines[1:]:
            if not h:
                continue
            # 替换 Host 头
            if h.lower().startswith("host:"):
                new_lines.append(f"Host: {host}")
            else:
                new_lines.append(h)
        new_request = "\r\n".join(new_lines) + "\r\n\r\n"

        # 转发给远端
        remote.sendall(new_request.encode("latin-1"))

        # 双向转发（远端响应 → 客户端）
        t1 = threading.Thread(target=pipe, args=(client, remote), daemon=True)
        t2 = threading.Thread(target=pipe, args=(remote, client), daemon=True)
        t1.start(); t2.start()
        t1.join(); t2.join()

    except Exception as e:
        import traceback
        print(f"[proxy] error: {e}", flush=True)
        traceback.print_exc()
    finally:
        try: client.close()
        except: pass


def main():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((LISTEN_HOST, LISTEN_PORT))
    srv.listen(64)
    print(f"[proxy] listening on {LISTEN_HOST}:{LISTEN_PORT}", flush=True)

    while True:
        client, addr = srv.accept()
        threading.Thread(target=handle, args=(client,), daemon=True).start()


if __name__ == "__main__":
    main()
