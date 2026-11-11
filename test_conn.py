import socket

ips = ['127.0.0.1', '172.17.0.1', '172.28.95.253']
for ip in ips:
    try:
        s = socket.socket()
        s.settimeout(2)
        s.connect((ip, 8899))
        print(f'{ip}:8899 OPEN')
        s.close()
    except Exception as e:
        print(f'{ip}:8899 FAIL -> {e}')

print('\n=== 当前机器 IP ===')
import subprocess
try:
    print(subprocess.check_output(['ip', 'addr', 'show'], timeout=3).decode('utf-8', errors='replace'))
except Exception as e:
    print(e)
