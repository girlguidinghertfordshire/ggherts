"""Audit which files under assets/ and wp-content/ are still referenced.

Read-only. Scans every text source in the repo (excluding _site and .git) for
references to asset paths, classifies each referring file as live or not
(published: false, _drafts, future-dated), and writes a CSV report.

Usage:  python scripts/audit_assets.py [output.csv]
"""
import csv
import datetime as dt
import os
import re
import sys
from collections import defaultdict
from urllib.parse import unquote

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ASSET_DIRS = ["assets", "wp-content"]
SKIP_DIRS = {".git", "_site", "node_modules", ".jekyll-cache", ".sass-cache", "vendor"}
TEXT_EXT = {".md", ".markdown", ".html", ".htm", ".yml", ".yaml", ".json", ".csv",
            ".js", ".css", ".scss", ".sass", ".txt", ".xml", ".svg", ".liquid"}
TEXT_NAMES = {"_redirects", "_headers"}

REF_RE = re.compile(
    r"(?:https?://([^/\s\"']+)/(?:[^\s\"'<>]*?/)?)?"
    r"((?<![\w-])(?:assets|wp-content)/[^\s\"'()<>\[\]{}|,;\\`]+)", re.I)
OWN_HOSTS = ("girlguidinghertfordshire.org.uk", "localhost", "127.0.0.1")
SKIP_REFERRERS = {"CLAUDE.md", ".github/copilot-instructions.md", "README.md"}
FM_RE = re.compile(r"\A---\s*\n(.*?)\n---", re.S)
TODAY = dt.date.today()


def rel(p):
    return os.path.relpath(p, ROOT).replace("\\", "/")


def norm(ref):
    ref = unquote(ref.split("?")[0].split("#")[0]).rstrip(".:")
    return ref.lower()


def is_live(path, text):
    """Return (live, reason) for a referring source file."""
    r = rel(path)
    if r.startswith("_drafts/"):
        return False, "draft"
    m = FM_RE.match(text)
    if not m:
        return True, ""
    fm = m.group(1)
    if re.search(r"^published:\s*false\b", fm, re.M):
        return False, "published:false"
    d = re.search(r"^date:\s*['\"]?(\d{4}-\d{2}-\d{2})", fm, re.M)
    if d:
        try:
            if dt.date.fromisoformat(d.group(1)) > TODAY:
                return False, "future-dated"
        except ValueError:
            pass
    return True, ""


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(ROOT, "asset-audit.csv")

    # 1. Inventory of asset files
    assets = {}
    for d in ASSET_DIRS:
        for dp, _, fns in os.walk(os.path.join(ROOT, d)):
            for fn in fns:
                p = os.path.join(dp, fn)
                assets[rel(p)] = os.path.getsize(p)

    # 2. Scan text sources
    refs = defaultdict(set)          # normalised path -> {(referrer, live, reason)}
    basenames_seen = defaultdict(set)  # lowercase basename -> referrers
    all_basenames = {os.path.basename(a).lower() for a in assets}
    for dp, dns, fns in os.walk(ROOT):
        dns[:] = [x for x in dns if x not in SKIP_DIRS]
        for fn in fns:
            ext = os.path.splitext(fn)[1].lower()
            if ext not in TEXT_EXT and fn not in TEXT_NAMES:
                continue
            p = os.path.join(dp, fn)
            try:
                with open(p, encoding="utf-8", errors="ignore") as f:
                    text = f.read()
            except OSError:
                continue
            live, reason = is_live(p, text)
            src = rel(p)
            if src in SKIP_REFERRERS:
                continue
            for m in REF_RE.finditer(text):
                host = (m.group(1) or "").lower()
                if host and not host.endswith(OWN_HOSTS):
                    continue  # another site's /assets/ path
                refs[norm(m.group(2))].add((src, live, reason))
            # basename fallback (relative refs like ../images/x.png)
            low = unquote(text).lower()
            for tok in re.findall(r"[\w.\-%]+\.[a-z0-9]{2,5}", low):
                if tok in all_basenames:
                    basenames_seen[tok].add(src)

    # 3. Classify
    rows, totals = [], defaultdict(lambda: [0, 0])
    for a, size in sorted(assets.items()):
        hits = refs.get(a.lower(), set())
        hits = {h for h in hits if h[0] != a}
        live_refs = sorted(h[0] for h in hits if h[1])
        dead_refs = sorted(f"{h[0]} ({h[2]})" for h in hits if not h[1])
        name_refs = sorted(basenames_seen.get(os.path.basename(a).lower(), set()) - {a})
        if live_refs:
            status = "used"
        elif dead_refs:
            status = "unpublished-only"
        elif name_refs:
            status = "name-match-only"   # check manually
        else:
            status = "unreferenced"
        totals[status][0] += 1
        totals[status][1] += size
        rows.append([status, a, size, "; ".join(live_refs[:5]),
                     "; ".join(dead_refs[:5]), "; ".join(name_refs[:5])])

    # 4. Broken references (point to files that don't exist)
    existing = {a.lower() for a in assets}
    broken = sorted((r, sorted(s)[0][0]) for r, s in refs.items()
                    if r not in existing and not r.endswith("/")
                    and os.path.splitext(r)[1])

    with open(out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["status", "path", "bytes", "live_referrers",
                    "unpublished_referrers", "basename_matches"])
        w.writerows(rows)

    print(f"Report: {out}\n")
    for s in ["used", "unpublished-only", "name-match-only", "unreferenced"]:
        n, b = totals[s]
        print(f"{s:18} {n:6} files {b/1048576:9.1f} MB")
    print(f"\nBroken references (target missing): {len(broken)}")
    for r, src in broken[:20]:
        print(f"  {r}  <- {src}")


if __name__ == "__main__":
    main()
