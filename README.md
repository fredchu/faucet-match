# faucet-match

Local visual product search over PDF catalogues. It extracts catalogue product images and nearby model codes/prices into JSONL, builds a local DINOv2 image index, then searches a query image against unique catalogue images and expands all `(code, finish, price)` records for each hit.

## Setup

Use the project Python environment with the dependencies in `requirements.txt`. The first index/search run downloads `facebook/dinov2-base`; ingest does not import torch or transformers.

## Ingest

```bash
/Users/fredchu/miniconda3/bin/python3 ingest.py \
  --pdf "/path/to/Methven_One_Book-v13-DP-LR-120 2026.pdf" \
  --catalogue catalogues/methven.json \
  --out db

/Users/fredchu/miniconda3/bin/python3 ingest.py \
  --pdf /path/to/catalogue-UK.pdf \
  --catalogue catalogues/uk.json \
  --out db
```

Fast page probes:

```bash
/Users/fredchu/miniconda3/bin/python3 ingest.py --pdf "/path/to/Methven.pdf" --catalogue catalogues/methven.json --pages 39-41 --out db-test
```

External price tables are optional:

```bash
/Users/fredchu/miniconda3/bin/python3 ingest.py --pdf /path/to/catalogue.pdf --catalogue catalogues/uk.json --price-table prices.csv --out db
```

CSV columns: `code,price_ex_vat[,price_inc_vat,currency]`.

## Index

```bash
/Users/fredchu/miniconda3/bin/python3 index.py --db db --out db/index.npz --device cpu
```

The index has one row per unique `image_id`, even when several code/finish records share that image.

## Search

```bash
/Users/fredchu/miniconda3/bin/python3 search.py query.jpg --db db --index db/index.npz --top 10 --html results.html
```

Useful filters:

```bash
/Users/fredchu/miniconda3/bin/python3 search.py query.jpg --catalogue methven --exclude-self
```

## Eval

```bash
/Users/fredchu/miniconda3/bin/python3 eval.py --db db --index db/index.npz
```

`eval.py` covers DESIGN.md acceptance items 1, 2, 3, 5, and 6. Item 3 is reported as a warning-style soft calibration gate; items 1, 2, and 5 fail with a non-zero exit.

## e2e 實測結果（2026-07-08，M1 Max CPU-only）

- 語料：Methven 546 筆記錄（100% 同頁價格）＋ UK 233 筆（無價目錄，price=null 合約）＝ 603 張唯一圖
- 索引：全庫 252.7s（2.39 img/s）；單次查詢端到端 0.42s
- 驗收：六項全 PASS（同族異圖檢索 4/5；自檢索 20/20；價格回溯 10/10）
- 跨目錄人工判讀：UK 查詢圖 → Methven Top-1 同構型產品（雙把手浴缸龍頭＋手持花灑 → 同款式；圓身面盆龍頭 → 幾乎同款），品質佳
- 擾動穩健性：目錄圖模擬手機拍攝（旋轉 7°＋漸層背景＋模糊＋JPEG 55）→ 正確產品仍在 Top-2
