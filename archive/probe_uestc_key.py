import json
import ssl
import urllib.request

ctx = ssl._create_unverified_context()
KEY = 'sk-f7cbbdb5eb4146571a62b7f182165bd4c378ca4db9c31cc2737496e307fac257'
BASE = 'https://api.uestcai.top'


def call(path, body=None):
    data = json.dumps(body).encode() if body else None
    req = urllib.request.Request(
        BASE + path, data=data,
        headers={'Authorization': 'Bearer ' + KEY, 'Content-Type': 'application/json'},
        method='POST' if body else 'GET')
    try:
        r = urllib.request.urlopen(req, context=ctx, timeout=60)
        return r.status, r.read().decode('utf-8', 'replace')
    except Exception as e:
        body = ''
        if hasattr(e, 'read'):
            body = e.read().decode('utf-8', 'replace')
        return getattr(e, 'code', 'ERR'), body or str(e)[:200]


st, b = call('/v1/models')
print('models', st, b[:800])

st, b = call('/v1/chat/completions', {
    'model': 'deepseek-flash',
    'messages': [{'role': 'user', 'content': '只回复两个字：收到'}],
    'max_tokens': 16,
})
print('chat', st, b[:800])
