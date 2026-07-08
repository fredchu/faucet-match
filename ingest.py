import argparse
import csv
import hashlib
import json
import math
import os
import re
from collections import defaultdict

import fitz
import numpy as np
from PIL import Image


WS_RE = re.compile(r"\s+")


def norm_text(s):
    return WS_RE.sub(" ", s.replace("\u2002", " ").replace("\xa0", " ")).strip()


def rect_tuple(r):
    return [round(float(r.x0), 3), round(float(r.y0), 3), round(float(r.x1), 3), round(float(r.y1), 3)]


def union_rects(rects):
    r = fitz.Rect(rects[0])
    for other in rects[1:]:
        r |= fitz.Rect(other)
    return r


def iou(a, b):
    a, b = fitz.Rect(a), fitz.Rect(b)
    inter = a & b
    if inter.is_empty:
        return 0.0
    return inter.get_area() / max(1.0, (a | b).get_area())


def rect_gap(a, b):
    a, b = fitz.Rect(a), fitz.Rect(b)
    dx = max(a.x0 - b.x1, b.x0 - a.x1, 0)
    dy = max(a.y0 - b.y1, b.y0 - a.y1, 0)
    return math.hypot(dx, dy)


def merge_rects(rects):
    out = []
    for r in rects:
        cur = fitz.Rect(r)
        changed = True
        while changed:
            changed = False
            kept = []
            for old in out:
                overlaps = not (cur & old).is_empty
                if iou(cur, old) > 0.15 or (not overlaps and rect_gap(cur, old) < 8):
                    cur |= old
                    changed = True
                else:
                    kept.append(old)
            out = kept
        out.append(cur)
    return out


def parse_pages(spec, total):
    if not spec:
        return range(1, total + 1)
    if "-" in spec:
        a, b = spec.split("-", 1)
        return range(max(1, int(a)), min(total, int(b)) + 1)
    p = int(spec)
    return range(p, p + 1)


def logical_page(page, bbox):
    if page.rect.width <= page.rect.height * 1.3:
        return "single"
    mid = page.rect.width / 2
    cx = (bbox.x0 + bbox.x1) / 2
    return "left" if cx < mid else "right"


def same_logical(page, a, b):
    return logical_page(page, fitz.Rect(a)) == logical_page(page, fitz.Rect(b))


def build_lines(page):
    groups = defaultdict(list)
    for w in page.get_text("words"):
        groups[(w[5], w[6])].append(w)
    lines = []
    for (block, line), words in groups.items():
        words = sorted(words, key=lambda x: x[0])
        bbox = union_rects([w[:4] for w in words])
        text = norm_text(" ".join(w[4] for w in words))
        lines.append({"block": block, "line": line, "words": words, "bbox": bbox, "text": text})
    return sorted(lines, key=lambda x: (x["block"], x["line"], x["bbox"].y0, x["bbox"].x0))


def first_code(text, cfg):
    if not text:
        return None
    code = norm_text(text).split(" ", 1)[0].strip()
    if len(code) < cfg.get("min_code_len", 1):
        return None
    if cfg.get("code_must_have_digit") and not any(c.isdigit() for c in code):
        return None
    if code in set(cfg.get("blocklist", [])):
        return None
    return code if re.match(cfg["code_regex"], code) else None


def price_from_text(text, cfg):
    for pat in cfg.get("price_patterns", []):
        m = re.search(pat, text)
        if m:
            return {
                "price_ex_vat": float(m.group("ex_vat").replace(",", "")),
                "price_inc_vat": float(m.group("inc_vat").replace(",", "")) if m.groupdict().get("inc_vat") else None,
                "currency": "GBP",
            }
    return None


def page_code_rows(lines, cfg):
    rows = []
    by_block = defaultdict(list)
    for line in lines:
        by_block[line["block"]].append(line)

    for block_lines in by_block.values():
        block_lines.sort(key=lambda x: x["line"])
        for i, line in enumerate(block_lines):
            code = first_code(line["text"], cfg)
            if not code:
                continue
            finish = norm_text(line["text"][len(code):]).strip() or None
            price_line = None
            for nxt in block_lines[i + 1:i + 4]:
                if nxt["bbox"].y0 - line["bbox"].y0 > 24:
                    break
                if price_from_text(nxt["text"], cfg):
                    price_line = nxt
                    break
            price = price_from_text(price_line["text"], cfg) if price_line else None
            if cfg.get("code_requires_price") and not price:
                continue
            bbox = union_rects([line["bbox"], price_line["bbox"]]) if price_line else line["bbox"]
            raw = norm_text(line["text"] + (" " + price_line["text"] if price_line else ""))
            rows.append({
                "code": code,
                "finish": finish,
                "code_bbox": line["bbox"],
                "price_bbox": bbox if price else None,
                "price_text_raw": raw if price else None,
                "price": price,
                "block": line["block"],
                "line": line["line"],
                "bbox": bbox,
            })
    return rows


def load_price_table(path):
    if not path:
        return {}
    out = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            code = (row.get("code") or "").strip()
            if not code:
                continue
            out[code] = {
                "price_ex_vat": float(row["price_ex_vat"]) if row.get("price_ex_vat") else None,
                "price_inc_vat": float(row["price_inc_vat"]) if row.get("price_inc_vat") else None,
                "currency": row.get("currency") or "GBP",
            }
    return out


def distance_score(img, cand, prefer):
    img, cand = fitz.Rect(img), fitz.Rect(cand)
    d = rect_gap(img, cand)
    below = cand.y0 >= img.y1 - 5
    right = cand.x0 >= img.x1 - 5
    if prefer == "below" and below:
        d *= 0.6
    if prefer == "right" and right:
        d *= 0.6
    return d


def collect_image_rects(doc, pages):
    per_page = defaultdict(list)
    xref_pages = defaultdict(set)
    for pno in pages:
        page = doc[pno - 1]
        seen = set()
        for img in page.get_images(full=True):
            xref = img[0]
            for r in page.get_image_rects(xref):
                r = fitz.Rect(r)
                if min(r.width, r.height) < 40 or r.get_area() < 2500:
                    continue
                key = tuple(round(v, 1) for v in (r.x0, r.y0, r.x1, r.y1))
                if key in seen:
                    continue
                seen.add(key)
                per_page[pno].append((xref, r))
                xref_pages[xref].add(pno)
    return per_page, {xref for xref, ps in xref_pages.items() if len(ps) >= 4}


def image_is_plain(path):
    arr = np.asarray(Image.open(path).convert("RGB"))
    return float(arr.std()) < 3.0


def write_jsonl(path, rows):
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")


def read_jsonl(path):
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def keep_existing(row, cfg, pdf_path, page_set):
    return not (
        row.get("catalogue_id") == cfg["catalogue_id"]
        and row.get("source_pdf") == pdf_path
        and row.get("page") in page_set
    )


def make_record(base, code_row, price_table):
    price = code_row.get("price")
    source = "same_page" if price else "none"
    if code_row["code"] in price_table:
        price = price_table[code_row["code"]]
        source = "external_table"
    price = price or {}
    finish = code_row.get("finish")
    # ponytail: name extraction stays null until a catalogue has reliable title-line rules.
    row = dict(base)
    row.update({
        "record_id": f"{base['image_id']}#{code_row['code']}#{finish or '-'}",
        "code": code_row["code"],
        "code_bbox": rect_tuple(code_row["code_bbox"]),
        "name": None,
        "finish": finish,
        "price_ex_vat": price.get("price_ex_vat"),
        "price_inc_vat": price.get("price_inc_vat"),
        "currency": price.get("currency"),
        "price_text_raw": code_row.get("price_text_raw") if source == "same_page" else None,
        "price_bbox": rect_tuple(code_row["price_bbox"]) if code_row.get("price_bbox") and source == "same_page" else None,
        "price_source": source,
    })
    return row


def ingest(pdf_path, cfg_path, out_dir, pages_spec=None, price_table_path=None):
    with open(cfg_path, encoding="utf-8") as f:
        cfg = json.load(f)
    price_table = load_price_table(price_table_path)
    doc = fitz.open(pdf_path)
    pages = list(parse_pages(pages_spec, len(doc)))
    rects_by_page, repeated_xrefs = collect_image_rects(doc, pages)
    images_dir = os.path.join(out_dir, "images", cfg["catalogue_id"])
    os.makedirs(images_dir, exist_ok=True)

    products, unmatched = [], []
    for pno in pages:
        page = doc[pno - 1]
        lines = build_lines(page)
        code_rows = page_code_rows(lines, cfg)
        img_rects = merge_rects([r for xref, r in rects_by_page[pno] if xref not in repeated_xrefs])
        seq = 0
        for rect in img_rects:
            seq += 1
            image_id = f"{cfg['catalogue_id']}/p{pno:03d}_{seq}"
            rel_path = os.path.join(out_dir, "images", cfg["catalogue_id"], f"p{pno:03d}_{seq}.png")
            pix = page.get_pixmap(clip=rect, dpi=200, colorspace=fitz.csRGB, alpha=False)
            pix.save(rel_path)
            if image_is_plain(rel_path):
                os.remove(rel_path)
                continue
            candidates = [
                r for r in code_rows
                if same_logical(page, rect, r["bbox"]) and rect_gap(rect, r["bbox"]) <= cfg.get("search_radius_pt", 120)
            ]
            base = {
                "image_id": image_id,
                "catalogue_id": cfg["catalogue_id"],
                "source_pdf": pdf_path,
                "page": pno,
                "logical_page": logical_page(page, rect),
                "bbox": rect_tuple(rect),
                "crop_method": "region_render",
                "image_path": rel_path,
            }
            if not candidates:
                unmatched.append(base)
                continue
            scored = sorted(
                ((distance_score(rect, c["bbox"], cfg.get("prefer_direction", "any")), c) for c in candidates),
                key=lambda x: x[0],
            )
            primary = scored[0][1]
            group = [primary]
            if primary.get("price"):
                group = [
                    c for c in code_rows
                    if c["block"] == primary["block"]
                    and same_logical(page, rect, c["bbox"])
                    and abs(c["bbox"].y0 - primary["bbox"].y0) <= 36
                    and c.get("price")
                ]
            ambiguous = len(scored) > 1 and not primary.get("price") and scored[1][0] <= scored[0][0] * 1.15
            for c in group:
                row = make_record(base, c, price_table)
                row["confidence"] = "ambiguous" if ambiguous else "ok"
                products.append(row)

    seen = {}
    for row in products:
        rid = row["record_id"]
        if rid in seen:
            h = hashlib.sha1(json.dumps(row["bbox"]).encode()).hexdigest()[:6]
            row["record_id"] = f"{rid}#{h}"
        seen[row["record_id"]] = True
    os.makedirs(out_dir, exist_ok=True)
    products_path = os.path.join(out_dir, "products.jsonl")
    unmatched_path = os.path.join(out_dir, "unmatched.jsonl")
    page_set = set(pages)
    products = [r for r in read_jsonl(products_path) if keep_existing(r, cfg, pdf_path, page_set)] + products
    unmatched = [r for r in read_jsonl(unmatched_path) if keep_existing(r, cfg, pdf_path, page_set)] + unmatched
    write_jsonl(products_path, products)
    write_jsonl(unmatched_path, unmatched)
    print(f"OK {cfg['catalogue_id']} products={len(products)} unmatched={len(unmatched)} out={out_dir}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--catalogue", required=True)
    ap.add_argument("--out", default="db")
    ap.add_argument("--pages")
    ap.add_argument("--price-table")
    args = ap.parse_args()
    ingest(args.pdf, args.catalogue, args.out, args.pages, args.price_table)


if __name__ == "__main__":
    main()
