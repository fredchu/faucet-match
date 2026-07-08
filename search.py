import argparse
import base64
import html
import json
import math
import os

import numpy as np
from PIL import Image

from embedder import DinoV2Embedder
from index import foreground_ar


def load_jsonl(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def money(row):
    if row.get("price_ex_vat") is None:
        return "—"
    cur = row.get("currency") or ""
    return f"{cur} {row['price_ex_vat']:.2f}"


def data_uri(path):
    with open(path, "rb") as f:
        return "data:image/png;base64," + base64.b64encode(f.read()).decode("ascii")


def search(query, db="db", index_path="db/index.npz", top=10, catalogue=None, exclude_self=False, exclude_ids=None, device="cpu"):
    rows = load_jsonl(os.path.join(db, "products.jsonl"))
    by_image = {}
    for row in rows:
        by_image.setdefault(row["image_id"], []).append(row)
    idx = np.load(index_path, allow_pickle=True)
    vecs = idx["vectors"]
    ids = idx["image_ids"].astype(str)
    paths = idx["image_paths"].astype(str)
    cats = idx["catalogue_ids"].astype(str)
    aspects = idx["aspect_ratios"].astype(np.float32)

    q_img = Image.open(query)
    q_vec = DinoV2Embedder(device=device).embed(q_img)
    cosine = vecs @ q_vec
    q_ar = foreground_ar(query)
    scores = 0.85 * cosine + 0.15 * np.exp(-np.abs(aspects - q_ar))

    wanted = set(catalogue.split(",")) if catalogue else None
    q_abs = os.path.abspath(query)
    excluded = set(exclude_ids or [])
    if exclude_self:
        excluded.update(str(ids[i]) for i, path in enumerate(paths) if q_abs == os.path.abspath(str(path)))
    order = np.argsort(-scores)
    hits = []
    for i in order:
        image_id = str(ids[i])
        recs = by_image.get(image_id, [])
        if wanted and (not recs or recs[0]["catalogue_id"] not in wanted):
            continue
        if image_id in excluded:
            continue
        hits.append({
            "rank": len(hits) + 1,
            "image_id": image_id,
            "image_path": str(paths[i]),
            "score": float(scores[i]),
            "cosine": float(cosine[i]),
            "records": recs,
        })
        if len(hits) >= top:
            break
    return hits


def print_table(hits):
    print("rank  score   image_id                 catalogue  code       finish          price")
    for h in hits:
        first = True
        for r in h["records"]:
            prefix = f"{h['rank']:<5} {h['score']*100:>5.1f}%  {h['image_id']:<24}" if first else " " * 39
            print(f"{prefix} {r['catalogue_id']:<9} {r['code']:<10} {(r.get('finish') or '-'):<15} {money(r)}")
            first = False


def write_html(path, query, hits):
    cards = []
    for h in hits:
        rows = "".join(
            f"<tr><td>{html.escape(r['code'])}</td><td>{html.escape(r.get('finish') or '-')}</td><td>{html.escape(money(r))}</td></tr>"
            for r in h["records"]
        )
        cards.append(f"""
<article>
  <img src="{data_uri(h['image_path'])}" alt="">
  <h2>#{h['rank']} {html.escape(h['image_id'])} ({h['score']*100:.1f}%)</h2>
  <table>{rows}</table>
</article>""")
    doc = f"""<!doctype html>
<meta charset="utf-8">
<title>faucet-match results</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,Segoe UI,sans-serif;margin:24px;color:#1b1b1b}}
.query{{max-width:260px;max-height:220px;object-fit:contain;border:1px solid #ddd}}
.grid{{display:grid;grid-template-columns:repeat(auto-fill,minmax(240px,1fr));gap:16px;margin-top:20px}}
article{{border:1px solid #ddd;border-radius:8px;padding:12px}}
article img{{width:100%;height:180px;object-fit:contain;background:white}}
h2{{font-size:14px;margin:8px 0}}td{{padding:3px 8px 3px 0;font-size:13px}}
</style>
<h1>Results</h1>
<img class="query" src="{data_uri(query)}" alt="">
<section class="grid">{''.join(cards)}</section>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query")
    ap.add_argument("--db", default="db")
    ap.add_argument("--index", default="db/index.npz")
    ap.add_argument("--top", type=int, default=10)
    ap.add_argument("--catalogue")
    ap.add_argument("--exclude-self", action="store_true")
    ap.add_argument("--exclude-id", action="append", default=[])
    ap.add_argument("--html")
    ap.add_argument("--device", default="cpu")
    args = ap.parse_args()
    hits = search(args.query, args.db, args.index, args.top, args.catalogue, args.exclude_self, args.exclude_id, args.device)
    print_table(hits)
    if args.html:
        write_html(args.html, args.query, hits)
        print(f"HTML {args.html}")


if __name__ == "__main__":
    main()
