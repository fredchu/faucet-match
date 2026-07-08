import argparse
import json
import os
import random
import re
import time
from collections import defaultdict

import fitz
import numpy as np


def load_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def norm(s):
    return re.sub(r"\s+", " ", (s or "").replace("\u2002", " ").replace("\xa0", " ")).strip()


def prefix(code):
    return re.sub(r"[^A-Z0-9]", "", code or "")[:4]


def ingest_health(rows, unmatched):
    by_cat = defaultdict(list)
    for r in rows:
        by_cat[r["catalogue_id"]].append(r)
    checks = []
    methven = by_cat.get("methven", [])
    uk = by_cat.get("uk", [])
    if methven:
        same = sum(r["price_source"] == "same_page" for r in methven) / len(methven)
        checks.append(("1 Methven records", len(methven) >= 300, f"{len(methven)} records, same_page={same:.1%}"))
        checks.append(("1 Methven prices", same >= 0.8, f"same_page={same:.1%}"))
    if uk:
        none = sum(r["price_source"] == "none" for r in uk) / len(uk)
        checks.append(("1 UK records", len(uk) >= 150, f"{len(uk)} records, none={none:.1%}"))
        checks.append(("1 UK prices", none == 1.0, f"none={none:.1%}"))
    total_images = len({r["image_id"] for r in rows}) + len(unmatched)
    ratio = len(unmatched) / total_images if total_images else 1
    checks.append(("1 unmatched", ratio < 0.30, f"{ratio:.1%}"))
    return checks


def self_retrieval(idx):
    ids = idx["image_ids"].astype(str)
    vecs = idx["vectors"]
    sample = list(range(len(ids)))
    random.Random(7).shuffle(sample)
    sample = sample[:min(20, len(sample))]
    failures = []
    for i in sample:
        scores = vecs @ vecs[i]
        best = int(np.argmax(scores))
        if best != i or scores[best] < 0.99:
            failures.append(f"{ids[i]} -> {ids[best]} {scores[best]:.3f}")
    return [("2 self retrieval", not failures and len(sample) > 0, f"{len(sample) - len(failures)}/{len(sample)} pass")]


def same_family(rows, idx):
    ids = idx["image_ids"].astype(str)
    pos = {image_id: i for i, image_id in enumerate(ids)}
    vecs = idx["vectors"]
    fam = defaultdict(set)
    for r in rows:
        p = prefix(r["code"])
        if len(p) >= 4 and r["image_id"] in pos:
            fam[p].add(r["image_id"])
    groups = [sorted(v) for v in fam.values() if len(v) >= 2][:5]
    passed = 0
    for g in groups:
        q = pos[g[0]]
        scores = vecs @ vecs[q]
        order = [ids[i] for i in np.argsort(-scores) if i != q][:5]
        if any(x in set(g[1:]) for x in order):
            passed += 1
    ok = passed >= 3 if len(groups) >= 5 else True
    return [("3 same family", ok, f"{passed}/{len(groups)} pass" + ("" if ok else " WARN"))]


def price_contract(rows):
    checks = []
    methven = [r for r in rows if r["catalogue_id"] == "methven" and r["price_source"] == "same_page"][:10]
    failures = []
    docs = {}
    for r in methven:
        doc = docs.setdefault(r["source_pdf"], fitz.open(r["source_pdf"]))
        page_text = norm(doc[r["page"] - 1].get_text("text"))
        if norm(r["price_text_raw"]) not in page_text:
            failures.append(r["record_id"])
    if methven:
        checks.append(("5 Methven price text", not failures, f"{len(methven) - len(failures)}/{len(methven)} pass"))
    uk_bad = [r["record_id"] for r in rows if r["catalogue_id"] == "uk" and (r["price_ex_vat"] is not None or r["price_source"] != "none")]
    checks.append(("5 UK null price", not uk_bad, f"{len(uk_bad)} bad"))
    return checks


def timing(idx):
    n = len(idx["image_ids"])
    seconds = float(idx["build_seconds"][0]) if "build_seconds" in idx else 0.0
    start = time.time()
    if n:
        _ = idx["vectors"] @ idx["vectors"][0]
    qsec = time.time() - start
    ips = n / seconds if seconds else 0.0
    return [("6 timing", True, f"index={ips:.2f} img/s query-matrix={qsec:.3f}s")]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="db")
    ap.add_argument("--index", default="db/index.npz")
    args = ap.parse_args()
    rows = load_jsonl(os.path.join(args.db, "products.jsonl"))
    unmatched = load_jsonl(os.path.join(args.db, "unmatched.jsonl"))
    idx = np.load(args.index, allow_pickle=True)
    checks = []
    checks += ingest_health(rows, unmatched)
    checks += self_retrieval(idx)
    checks += same_family(rows, idx)
    checks += price_contract(rows)
    checks += timing(idx)
    print("check                  status  detail")
    hard_fail = False
    for name, ok, detail in checks:
        print(f"{name:<22} {'PASS' if ok else 'FAIL':<6} {detail}")
        if name[0] in "125" and not ok:
            hard_fail = True
    raise SystemExit(1 if hard_fail else 0)


if __name__ == "__main__":
    main()
