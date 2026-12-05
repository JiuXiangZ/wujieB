import io, json, collections, sys

p = r"run\s6-out\world-5q8pzvlr\evidence\1\steps.jsonl"
f = io.open(p, encoding="utf-8", errors="replace")
first = f.readline()
rec = json.loads(first)
print("KEYS:", sorted(rec.keys()))
print("sample:", json.dumps(rec, ensure_ascii=False)[:900])
