import argparse
import json
import os
import random
import re
import time
from collections import defaultdict

import fitz
import numpy as np

PRICE_RE = re.compile(r"Ex\.VAT\s*£(?P<ex_vat>[0-9,]+(?:\.[0-9]{2})?)")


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
    same = sum(r["price_source"] == "same_page" for r in methven) / len(methven) if methven else 0.0
    none = sum(r["price_source"] == "none" for r in uk) / len(uk) if uk else 0.0
    checks.append(("1 Methven records", "PASS" if len(methven) >= 300 else "FAIL", f"{len(methven)} records, same_page={same:.1%}"))
    checks.append(("1 Methven prices", "PASS" if same >= 0.8 else "FAIL", f"same_page={same:.1%}"))
    checks.append(("1 UK records", "PASS" if len(uk) >= 150 else "FAIL", f"{len(uk)} records, none={none:.1%}"))
    checks.append(("1 UK prices", "PASS" if none == 1.0 and uk else "FAIL", f"none={none:.1%}"))
    total_images = len({r["image_id"] for r in rows}) + len(unmatched)
    ratio = len(unmatched) / total_images if total_images else 1
    checks.append(("1 unmatched", "PASS" if ratio < 0.30 else "FAIL", f"{ratio:.1%}"))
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
    ok = not failures and len(sample) > 0
    return [("2 self retrieval", "PASS" if ok else "FAIL", f"{len(sample) - len(failures)}/{len(sample)} pass")]


def same_family(rows, idx):
    ids = idx["image_ids"].astype(str)
    pos = {image_id: i for i, image_id in enumerate(ids)}
    vecs = idx["vectors"]
    fam = defaultdict(set)
    for r in rows:
        p = prefix(r["code"])
        if len(p) >= 4 and r["image_id"] in pos:
            fam[p].add(r["image_id"])
    groups = [sorted(fam[name]) for name in sorted(fam) if len(fam[name]) >= 2][:5]
    passed = 0
    for g in groups:
        q = pos[g[0]]
        scores = vecs @ vecs[q]
        order = [ids[i] for i in np.argsort(-scores) if i != q][:5]
        if any(x in set(g[1:]) for x in order):
            passed += 1
    status = "PASS" if len(groups) >= 5 and passed >= 3 else "WARN"
    detail = f"{passed}/{len(groups)} pass"
    if len(groups) < 5:
        detail += f", only {len(groups)} qualifying groups"
    return [("3 same family", status, detail)]


def price_contract(rows):
    checks = []
    methven_all = [r for r in rows if r["catalogue_id"] == "methven" and r["price_source"] == "same_page"]
    methven = methven_all[:10]
    failures = []
    docs = {}
    for r in methven:
        doc = docs.setdefault(r["source_pdf"], fitz.open(r["source_pdf"]))
        page = doc[r["page"] - 1]
        page_text = norm(page.get_text("text"))
        if norm(r["price_text_raw"]) not in page_text:
            failures.append(f"text:{r['record_id']}")
        clip = fitz.Rect(r["price_bbox"]) + (-2, -2, 2, 2) if r.get("price_bbox") else page.rect
        region_text = norm(page.get_text("text", clip=clip))
        # ±2pt clip 會夾到鄰行（行距 ~8pt），數值比對必須錨定在本筆 code 之後
        anchor = region_text.find(r["code"])
        m = PRICE_RE.search(region_text, anchor + len(r["code"]) if anchor >= 0 else 0)
        if not m:
            failures.append(f"parse:{r['record_id']}")
        elif abs(float(m.group("ex_vat").replace(",", "")) - r["price_ex_vat"]) > 0.01:
            failures.append(f"value:{r['record_id']}")
    if len(methven_all) < 10:
        checks.append(("5 Methven price text", "FAIL", f"{len(methven_all)} same_page records, need 10"))
    else:
        checks.append(("5 Methven price text", "PASS" if not failures else "FAIL", f"{len(methven) - len(failures)}/{len(methven)} pass"))
    uk_bad = [
        r["record_id"] for r in rows
        if r["catalogue_id"] == "uk"
        and (
            r["price_ex_vat"] is not None
            or r["price_inc_vat"] is not None
            or r["currency"] is not None
            or r["price_source"] != "none"
        )
    ]
    checks.append(("5 UK null price", "PASS" if not uk_bad else "FAIL", f"{len(uk_bad)} bad"))
    return checks


def timing(idx, query_image=None, device="cpu"):
    n = len(idx["image_ids"])
    seconds = float(idx["build_seconds"][0]) if "build_seconds" in idx else 0.0
    ips = n / seconds if seconds else 0.0
    status = "PASS" if ips >= 0.5 else "WARN"
    detail = f"index={ips:.2f} img/s target=0.50"
    if query_image:
        from PIL import Image

        from embedder import DinoV2Embedder
        from index import foreground_ar

        embedder = DinoV2Embedder(device=device)
        q_img = Image.open(query_image)
        start = time.time()
        q_vec = embedder.embed(q_img)
        q_ar = foreground_ar(query_image)
        cosine = idx["vectors"] @ q_vec
        scores = 0.85 * cosine + 0.15 * np.exp(-np.abs(idx["aspect_ratios"].astype(np.float32) - q_ar))
        _ = np.argsort(-scores)
        qsec = time.time() - start
        detail += f", query={qsec:.3f}s target=3.000"
        if qsec > 3:
            status = "WARN"
    return [("6 timing", status, detail)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="db")
    ap.add_argument("--index", default="db/index.npz")
    ap.add_argument("--query-image")
    ap.add_argument("--device", default="cpu")
    args = ap.parse_args()
    rows = load_jsonl(os.path.join(args.db, "products.jsonl"))
    unmatched = load_jsonl(os.path.join(args.db, "unmatched.jsonl"))
    idx = np.load(args.index, allow_pickle=True)
    checks = []
    checks += ingest_health(rows, unmatched)
    checks += self_retrieval(idx)
    checks += same_family(rows, idx)
    checks += price_contract(rows)
    checks += timing(idx, args.query_image, args.device)
    print("check                  status  detail")
    hard_fail = False
    for name, status, detail in checks:
        print(f"{name:<22} {status:<6} {detail}")
        if name[0] in "125" and status == "FAIL":
            hard_fail = True
    raise SystemExit(1 if hard_fail else 0)


if __name__ == "__main__":
    main()
