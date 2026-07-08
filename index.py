import argparse
import json
import os
import time

import numpy as np
from PIL import Image

from embedder import DinoV2Embedder


def foreground_ar(path):
    arr = np.asarray(Image.open(path).convert("L"))
    mask = arr < 245
    ys, xs = np.where(mask)
    if len(xs) == 0:
        return Image.open(path).width / max(1, Image.open(path).height)
    return float((xs.max() - xs.min() + 1) / max(1, ys.max() - ys.min() + 1))


def load_products(path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def build_index(db, out, device="cpu"):
    rows = load_products(os.path.join(db, "products.jsonl"))
    images = {}
    for row in rows:
        images.setdefault(row["image_id"], row)
    embedder = DinoV2Embedder(device=device)
    vectors, ids, paths, cats, aspects = [], [], [], [], []
    start = time.time()
    for image_id, row in sorted(images.items()):
        img = Image.open(row["image_path"])
        vectors.append(embedder.embed(img))
        ids.append(image_id)
        paths.append(row["image_path"])
        cats.append(row["catalogue_id"])
        aspects.append(foreground_ar(row["image_path"]))
    seconds = time.time() - start
    np.savez(
        out,
        vectors=np.vstack(vectors).astype(np.float32),
        image_ids=np.array(ids),
        image_paths=np.array(paths),
        catalogue_ids=np.array(cats),
        aspect_ratios=np.array(aspects, dtype=np.float32),
        build_seconds=np.array([seconds], dtype=np.float32),
    )
    ips = len(ids) / seconds if seconds else 0.0
    print(f"OK indexed {len(ids)} images in {seconds:.1f}s ({ips:.2f} img/s) -> {out}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="db")
    ap.add_argument("--out", default="db/index.npz")
    ap.add_argument("--device", default="cpu")
    args = ap.parse_args()
    build_index(args.db, args.out, args.device)


if __name__ == "__main__":
    main()
