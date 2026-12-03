import urllib.request, ssl, re

ctx = ssl._create_unverified_context()


def get(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0'})
    r = urllib.request.urlopen(req, context=ctx, timeout=40)
    return r.read().decode('utf-8', 'replace')


for a in ['/assets/page-CNOAywDj.js', '/assets/page-Cw3NhFVU.js']:
    b = get('https://uestcai.top' + a)
    print('=====', a, len(b))
    seen = set()
    for s in re.findall(r'`([^`]*[\u4e00-\u9fff][^`]*)`', b):
        s = s.strip()
        if s and s not in seen and len(s) < 70:
            seen.add(s)
            print(' *', s)
