# faucet-match — 產品目錄以圖搜圖比價工具

> 給一張產品圖片，在多家供應商的 PDF 目錄裡找出**外型相似的產品＋對應價格**，
> 按相似度排名。零預算、全開源、單機離線可跑（不需要 GPU、不需要雲端 API）。
>
> 原始情境：水龍頭產業的目錄比價——各廠目錄的圖片與價格常不在同一頁
> （圖一頁、價格另一頁或另一份價格表），人工比對耗時。本工具把目錄拆成
> 「圖＋型號＋價格」資料庫，再用視覺 AI 模型做以圖搜圖。

[English summary below ⬇](#english)

## 運作原理（三步）

```
1. ingest（拆目錄）          2. index（建索引）           3. search（查詢）
PDF → 抽出每張產品圖          每張圖 → DINOv2 模型算出      查詢圖 → 算視覺指紋
    → 找圖旁最近的型號         「視覺指紋」向量               → 與全庫比對相似度
    → 抓型號旁的價格              存成 numpy 索引            → 排名輸出型號＋價格
    → 存成 JSONL 資料庫                                     （終端表格＋HTML 報告）
```

- **圖與價格分離的問題，靠「型號代碼」當橋樑**：圖片頁抽「圖＋最近型號」，
  價格同頁直接抓、另頁/另檔用型號 join（外部價格表支援 CSV 匯入）
- **數位 PDF 不需要 OCR**：排版軟體輸出的目錄，文字帶座標直接抽取，價格 100% 準
- 視覺比對主引擎：Meta **DINOv2 ViT-B/14**（Apache-2.0，商用免費，首次執行自動下載 ~330MB）
  ——工業零件細粒度檢索實測優於 CLIP 系模型（CVPR2026W FGVC13）
- 長寬比只當 15% 輔助訊號。**純「二值化輪廓比對」不可靠**：換個拍攝角度 2D 輪廓
  就完全不同，深度視覺特徵對視角變化穩健得多
- 為什麼不用免費雲端 AI：供應商目錄常含經銷價與未發布型號，上傳第三方有
  洩密風險；本工具全程資料不出門

## 安裝

```bash
pip install -r requirements.txt   # pymupdf, pillow, numpy, torch, transformers
```

## 使用

### 1. 拆目錄（每本目錄一個 config）

```bash
python3 ingest.py --pdf catalogue.pdf --catalogue catalogues/methven.json --out db
```

- config 定義該目錄的型號格式（regex）、價格格式、搜尋半徑等，見 `catalogues/*.json`
- 無價格的目錄（價格表另檔）照樣可拆，價格欄留空；之後用
  `--price-table prices.csv`（欄位 `code,price_ex_vat[,price_inc_vat,currency]`）join
- 快速測試單頁範圍：`--pages 39-41`

### 2. 建索引

```bash
python3 index.py --db db --out db/index.npz --device cpu
```

### 3. 查詢

```bash
python3 search.py 你的產品圖.jpg --top 10 --html results.html
python3 search.py query.jpg --catalogue methven --exclude-self   # 只搜特定目錄
```

### 4. 驗收自測

```bash
python3 eval.py --db db --index db/index.npz --query-image some.png
```

## 實測結果（兩本真實目錄，Apple M1 Max 純 CPU）

| 項目 | 結果 |
|------|------|
| Methven One Book（115 頁，圖價同頁） | 546 筆記錄，價格 100% 與 PDF 原文一致 |
| 另一本目錄（43 頁，整本無價格） | 233 筆「圖＋型號」記錄（null 價格合約） |
| 建索引（603 張唯一圖） | 4 分 13 秒（2.4 張/秒），一次性 |
| 單次查詢 | **0.4 秒** |
| 庫內自檢索 | 20/20 |
| 跨目錄找同款（人工判讀 5 組） | 構型全對（雙把手浴缸龍頭→同款式；圓身面盆龍頭→幾乎同款） |
| 模擬手機實拍（旋轉 7°＋雜背景＋模糊＋JPEG 55） | 正確產品仍在 Top-2 |

## 誠實的限制

1. **目錄圖對目錄圖最準**（乾淨白底棚拍）。一般手機隨手拍：學術實測 Top-10 命中約
   66%，刁鑽角度掉到三成（FGVC13 zero-shot 數據）
2. 同形狀不同表面處理（鉻 vs 霧黑）可能排序不穩——對「找同款式比價」影響不大
3. 每本新目錄需一次性設定 config（型號 regex、價格格式），版型特殊者需再調
4. 相似度 % 是排序分數不是機率，用法是看前 5-10 名再人工確認
5. 掃描版（非數位）目錄需另加 OCR，本版未含

## 專案文件

- `DESIGN.md`——完整設計（含 pipeline 規則、schema、驗收標準與研究依據）
- `REPORT-Calvin.md`——可行性報告（大白話版，含落地建議）

---

<a name="english"></a>
## English

**faucet-match** is a zero-budget, fully local visual product search tool for supplier PDF catalogues. Given a query product photo, it retrieves visually similar products **with their prices** from multiple catalogues, ranked by similarity.

- **Pipeline**: `ingest.py` extracts product images + nearby model codes + prices from digitally-authored PDFs (PyMuPDF, no OCR needed; prices on separate pages are joined via model code, external price lists via CSV); `index.py` embeds images with **DINOv2 ViT-B/14** (Apache-2.0, CPU-friendly); `search.py` ranks by cosine similarity (85%) + aspect-ratio signal (15%), outputs a terminal table and a self-contained HTML report.
- **Why DINOv2 over CLIP/SigLIP**: self-supervised vision features win on fine-grained, shape-dominant industrial retrieval (CVPR2026W FGVC13). Pure binarized-contour matching is unreliable across viewpoints.
- **Measured** (two real catalogues, M1 Max CPU-only): 779 records ingested with 100% price fidelity; 603 images indexed in 4m13s; 0.4s per query; cross-catalogue lookalike retrieval verified by human inspection; robust to simulated phone-photo perturbation (top-2).
- **Privacy**: everything runs offline — supplier catalogues never leave your machine.

```bash
pip install -r requirements.txt
python3 ingest.py --pdf catalogue.pdf --catalogue catalogues/methven.json --out db
python3 index.py --db db --out db/index.npz
python3 search.py query.jpg --top 10 --html results.html
```
