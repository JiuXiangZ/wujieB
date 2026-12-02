"""
最小 HTTP(S) 代理，支持 CONNECT 隧道和普通 HTTP 转发。

2026-12-01 加固（[我] 批准"先治代理"）：
  ① 连不上目标 → **重试 3 次**（间隔 0.5s / 1.0s），不再一次超时就废掉整局；
  ② 还连不上 → 明确回 `502` 给客户端（原来是静默关连接，客户端只看到 URLError）；
  ③ 所有 socket 打开 TCP_NODELAY + SO_KEEPALIVE，减少长连接被中间设备掐断；
  ④ 连目标超时 10s → 15s；日志带时间戳，失败一条一行好数。
"""
import socket
import threading
import time
import urllib.parse

LISTEN_HOST = "0.0.0.0"
LISTEN_PORT = 8899
BUFSIZE = 8192
CONNECT_TIMEOUT = 15.0      # 单次连目标的超时（原来 10s）
CONNECT_TRIES = 3           # 连目标的重试次数


def _ts():
    return time.strftime("%H:%M:%S")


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
        # 一端结束就把两端都关掉，避免"半开连接"让客户端干等到超时
        try: src.shutdown(socket.SHUT_RDWR)
        except: pass
        try: dst.shutdown(socket.SHUT_RDWR)
        except: pass
        try: src.close()
        except: pass
        try: dst.close()
        except: pass


def connect_target(host, port, tries=CONNECT_TRIES):
    """连目标，失败重试；全失败才抛最后一个异常。"""
    last = None
    for i in range(max(1, int(tries))):
        remote = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            remote.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            remote.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
            remote.settimeout(CONNECT_TIMEOUT)
            remote.connect((host, port))
            remote.settimeout(None)
            return remote
        except Exception as exc:
            last = exc
            try: remote.close()
            except: pass
            print(f"[proxy] {_ts()} connect {host}:{port} 第 {i + 1}/{tries} 次失败: {exc}", flush=True)
            if i + 1 < tries:
                time.sleep(0.5 * (i + 1))
    raise last if last is not None else OSError("connect failed")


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
        try:
            client.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            client.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        except Exception:
            pass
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

        print(f"[proxy] {_ts()} {method} {target[:80]}", flush=True)

        # 处理 CONNECT（HTTPS 隧道）
        if method == "CONNECT":
            host, port = parse_hostport(target)
            try:
                remote = connect_target(host, port)
            except Exception as exc:
                print(f"[proxy] {_ts()} CONNECT 失败 {host}:{port}: {exc}", flush=True)
                try: client.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
                except Exception: pass
                try: client.close()
                except Exception: pass
                return
            client.sendall(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            t1 = threading.Thread(target=pipe, args=(client, remote), daemon=True)
            t2 = threading.Thread(target=pipe, args=(remote, client), daemon=True)
            t1.start(); t2.start()
            t1.join(); t2.join()
            return

        # 处理普通 HTTP（完整 URL 转发）
        url = target
        parsed = urllib.parse.urlparse(url)
        host = parsed.hostname
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
        path = parsed.path or "/"
        if parsed.query:
            path += "?" + parsed.query

        print(f"[proxy] {_ts()} HTTP {method} → {host}:{port}{path[:50]}", flush=True)

        try:
            remote = connect_target(host, port)
        except Exception as exc:
            print(f"[proxy] {_ts()} HTTP 连接失败 {host}:{port}: {exc}", flush=True)
            try: client.sendall(b"HTTP/1.1 502 Bad Gateway\r\n\r\n")
            except Exception: pass
            try: client.close()
            except Exception: pass
            return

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
        print(f"[proxy] {_ts()} error: {e}", flush=True)
    finally:
        try: client.close()
        except: pass


def main():
    srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    srv.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    srv.bind((LISTEN_HOST, LISTEN_PORT))
    srv.listen(64)
    print(f"[proxy] {_ts()} listening on {LISTEN_HOST}:{LISTEN_PORT}", flush=True)

    while True:
        client, addr = srv.accept()
        threading.Thread(target=handle, args=(client,), daemon=True).start()


if __name__ == "__main__":
    main()
