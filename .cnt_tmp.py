t = open('tests/unit/test_firewall.py').read().split('\n')
s = next(i for i, l in enumerate(t) if 'const checks = [' in l and i > 3800)
e = next(i for i in range(s, len(t)) if t[i].strip() == '];')
body = '\n'.join(t[s + 1:e])
items = []
d = 0
cur = ''
for ch in body:
    if ch in '([{':
        d += 1
    if ch in ')]}':
        d -= 1
    if ch == ',' and d == 0:
        items.append(cur.strip())
        cur = ''
    else:
        cur += ch
items.append(cur.strip())
for n in (39, 40, 102):
    print(n, items[n - 1][:80])
print(len(items))
