#!/usr/bin/env python3
"""Map px border-radius values to brand tokens (idempotent).
Usage: consolidate_radius.py --dry-run | --apply
Run from anywhere; operates on tracked .html/.css files of the repo containing this script.
HTML files that do not load brand.css (directly or via assets/style.css) are skipped."""
import re, subprocess, sys, collections
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PILL_WORDS = re.compile(r'pill|chip|tag|badge|btn|button|toggle|filter|avatar|cta|label|status|beat|subnav', re.I)
DECL = re.compile(r'(border-radius\s*:\s*)([^;}"\']+)', re.I)
PX = re.compile(r'(?<![\w.-])(\d+(?:\.\d+)?)px\b')

def token(n, pill_ctx):
    if n <= 3: return None
    if n <= 8: return 'var(--b-radius-sm)'
    if n <= 18: return 'var(--b-radius)'
    if n >= 99: return 'var(--b-radius-pill)'
    return 'var(--b-radius-pill)' if pill_ctx else 'var(--b-radius)'

def context(text, pos):
    before = text[:pos]
    lt, gt = before.rfind('<'), before.rfind('>')
    if lt > gt:  # inside a tag: inline style
        return text[lt:pos]
    ob = before.rfind('{')
    cb = before.rfind('}')
    if ob > cb:
        start = max(cb, before.rfind(';', 0, ob) if False else cb)
        return before[start + 1:ob]
    return ''

def loads_brand(p, text):
    if p.suffix == '.css': return True
    return 'brand.css' in text or 'style.css' in text

def process(p, apply):
    text = p.read_text()
    if not loads_brand(p, text): return None
    counts = collections.Counter(); ndecl = 0
    def repl(m):
        nonlocal ndecl
        ctx = context(text, m.start())
        pill = bool(PILL_WORDS.search(ctx))
        changed = False
        def px(mm):
            nonlocal changed
            t = token(float(mm.group(1)), pill)
            if t is None: return mm.group(0)
            counts[f'{mm.group(0)} -> {t}'] += 1; changed = True
            return t
        val = PX.sub(px, m.group(2))
        if changed: ndecl += 1
        return m.group(1) + val
    new = DECL.sub(repl, text)
    if apply and new != text: p.write_text(new)
    return ndecl, counts

def main():
    if len(sys.argv) != 2 or sys.argv[1] not in ('--dry-run', '--apply'):
        sys.exit(__doc__)
    apply = sys.argv[1] == '--apply'
    files = subprocess.check_output(['git', 'ls-files', '*.html', '*.css'], cwd=ROOT, text=True).split()
    tf = td = 0; total = collections.Counter()
    for f in files:
        r = process(ROOT / f, apply)
        if r and r[0]:
            tf += 1; td += r[0]; total.update(r[1])
            print(f'{f}: {r[0]} declarations')
    for k, v in sorted(total.items()): print(f'  {v:3d}  {k}')
    print(f'TOTAL: {tf} files, {td} declarations ({"applied" if apply else "dry run"})')
main()
