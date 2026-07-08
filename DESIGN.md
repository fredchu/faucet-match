# faucet-match — 產品目錄以圖搜圖比價實驗

> Calvin 學長諮詢案（2026-07-08）。目標：給一張標準品圖片，在多家水龍頭目錄 PDF
> 裡找出外型相似的產品＋對應價格，輸出相似度排名。約束：**零預算、全免費/開源、
> 最終要能在一般公司 PC 上跑**。

## 問題重述

- 各廠目錄 PDF：圖片與價格常分離（圖一頁、價格另一頁/另一表），join key = **型號代碼**
- Calvin 原本以為要「AI OCR 認細節」→ 實測兩份樣本目錄都是 InDesign 數位 PDF，
  文字直接抽取，不需 OCR（掃描檔目錄才需要，另議）
- 需求本質 = 建一個「產品圖庫＋價格」資料庫 + 一個以圖搜圖引擎

## 樣本資料（inbox/calvin-files/）

| 檔案 | 頁數 | 結構 |
|------|------|------|
| catalogue-UK.pdf | 43 | 圖＋型號同頁（T8012BNW 式代碼），**整本無價格**（價格表另檔，尚未取得）|
| `Methven_One_Book-v13-DP-LR-120 2026.pdf` | 115 | 圖＋型號＋價格同區塊（MTBCP 式代碼，Ex.VAT/Inc.VAT），p110+ 有 Code→價格索引 |

已驗證（PyMuPDF probe ＋ R2 review 實測）：
- 兩本內嵌圖片可帶座標抽出（UK 375 張、Methven 1012 張）
- 文字 word-level 座標可用，型號/價格與產品圖 y 帶重疊 → 空間鄰近關聯可行
- 型號 regex 每目錄不同 → per-catalogue config
- **兩本都有 spread 頁**：UK 全書 1207.56×824.882pt 橫式（頁面印「5 | 6」雙頁碼）；
  Methven 第 1、115 頁 481.89×674.646pt 單頁，**第 2-114 頁 963.78×674.646pt spread**
  → spread 偵測必須 catalogue-agnostic（逐頁以長寬比判定，非整本設定）

## 價格資料合約（v2 修訂：解決 UK 無價 BLOCKER）

- `price_ex_vat` / `price_inc_vat` / `currency` **一律 nullable**
- `price_source` 欄位三值：
  - `same_page`：價格與圖同頁抽得（Methven 主路徑）
  - `external_table`：由外部價格表 CSV join（`--price-table code,price_ex_vat[,price_inc_vat,currency]`；
    UK 目錄未來拿到價格檔時用，本輪實驗不提供也不阻塞）
  - `none`：無價格（UK 目錄本輪全部落此；合法狀態非錯誤）
- CLI/HTML 輸出：價格為 null 顯示 `—`
- e2e 價格斷言**只針對 Methven** 產品；UK 產品斷言 price 為 null 且 price_source="none"

## Pipeline 設計（三段）

### 1. ingest：PDF → 產品資料庫

**圖片取得策略（v2 修訂；v3 修 API 用法）**：不直接存 raw image stream
（XObject 可能是 mask／CMYK／被裁切／多切片疊合），改為：
1. `page.get_images(full=True)` 列出 xref，逐一 `page.get_image_rects(xref)`
   收集 bbox（PyMuPDF 1.28 實測 `get_image_rects` 必帶 name/xref 參數）；
   同一 xref 多次placement 各算一個 bbox，收集後對近似重複 rect 去重
2. **IoU/相鄰合併**：重疊或間距 <8pt 的 bbox 合併為一個視覺元素（IoU 閾值 0.15）
3. 對合併後 bbox 做 **page-region 渲染**（`page.get_pixmap(clip=bbox, dpi=200)`）
   → 所見即所得的 RGB PNG，天然解掉 CMYK/SMask/切片問題
4. 每張存 provenance：`source_pdf, page, bbox, crop_method="region_render"`

**雜訊過濾規則**：
- 尺寸：渲染前 bbox 短邊 <40pt 或面積 <2500pt² → 略過（icon/色卡）
- 重複性：同一 xref 或近似 bbox 尺寸+位置在 ≥4 頁出現 → 視為 logo/頁眉裝飾，略過
- 純色/近純色（渲染後像素標準差極低）→ 略過（色塊/底圖）

**Spread 處理（catalogue-agnostic，v3 修訂）**：**逐頁**判定——頁寬 > 頁高 × 1.3
視為 spread，以 x 中線切成左右兩個邏輯頁；型號關聯的搜尋範圍限制在同一邏輯頁內
（避免跨頁誤配）。UK 全書與 Methven 2-114 頁都命中；不做整本開關。

**圖↔型號關聯規則**：
- per-catalogue config（`catalogues/<id>.json`）：`code_regex`、`code_must_have_digit`、
  `price_patterns`、`search_radius_pt`、`prefer_direction`（below/right/any）
- 對每張產品圖，在同邏輯頁、距離 bbox 邊界 `search_radius_pt`（預設 120pt）內找
  所有 regex 命中的型號候選，取加權距離最近者（prefer_direction 方向加權 ×0.6）
  為 **primary code**
- **多 finish 產品卡（v3 修訂）**：primary code 確定後，掃描其鄰近（同區塊、
  y 距離 ≤3 行高）的其他型號候選行——若該行同時帶價格 pattern（即為 finish 價格行，
  如 MTBCP/MTBBK/MTBBB 三行），則**每行 (code, price, finish) 各自成一筆記錄，
  共用同一 image_id/image_path**。一圖多碼是合法常態，不算 ambiguous
- **信心與拒絕**：無候選 → 記入 `db/unmatched.jsonl`（不進 products）；
  兩個以上**不成價格行組**的候選加權距離差 <15% → `confidence:"ambiguous"`，
  仍收錄但標記；其餘 `confidence:"ok"`
- 同一型號允許多張圖（不同角度/場景）；價格頁/索引頁（regex 命中密度極高、
  無合格圖）自然不產生圖記錄，另由價格抽取路徑處理

**價格抽取（Methven `same_page` 路徑）**：在關聯到的型號 word 同行抓
`Ex.VAT £x Inc.VAT £y` pattern，finish 名稱取 code 與 Ex.VAT 之間的文字
（如 "Chrome"、"Matte Black"）。

**產出**：
- `db/products.jsonl`：每行一筆 image record，schema 見下
- `db/images/<catalogue_id>/<page>_<seq>.png`（檔名不含 code，避免一碼多圖互撞）
- `db/unmatched.jsonl`：無型號關聯的圖（供人工檢視 ingest 品質）

**products.jsonl schema**：
```json
{"image_id":"methven/p040_1","catalogue_id":"methven","source_pdf":"...",
 "page":40,"logical_page":"single|left|right","bbox":[x0,y0,x1,y1],
 "crop_method":"region_render","image_path":"db/images/methven/p040_1.png",
 "code":"MTBCP","code_bbox":[x0,y0,x1,y1],
 "name":"Motu Basin Mixer","finish":"Chrome",
 "price_ex_vat":173.58,"price_inc_vat":208.30,"currency":"GBP",
 "price_text_raw":"MTBCP Chrome Ex.VAT £173.58 Inc.VAT £208.30",
 "price_bbox":[x0,y0,x1,y1],
 "price_source":"same_page","confidence":"ok"}
```
（name/finish nullable；finish 從價格行文字帶出，僅 Methven 有；
`code_bbox`/`price_text_raw`/`price_bbox` 為抽取 provenance——價格合約 e2e
測試靠 `price_text_raw` 回溯比對 PDF 原文。price_source="none" 時
`price_text_raw`/`price_bbox` 為 null，但 **`code_bbox` 仍必填**——型號本來
就是從 PDF 抽的，無價格不影響型號可回溯性）

**記錄 vs 圖的識別合約（v4 修訂）**：
- `record_id` 新增欄位 = `<image_id>#<code>#<finish|->`，全表唯一
- **索引以「唯一 image」為列**（一個 image_id 一個向量，不論掛幾筆記錄）
- 檢索回傳以 image 為單位排名；每個命中 image **展開列出其所有
  (code, finish, price) 記錄**（terminal：同 image 記錄縮排並列；HTML：
  一張縮圖一個卡片，卡片內列全部 code/finish/price 行）
- Top-K 的 K 數的是 **image 數**，不是記錄數
- `--exclude-self` 排除的是 image_id

### 2. index：圖片 → 向量索引（研究定稿 2026-07-08）
- **主模型：DINOv2 ViT-B/14（`facebook/dinov2-base`，transformers 載入）**
  - 依據：CVPR2026W FGVC13（工業零件細粒度檢索）DINOv2/v3 >> SigLIP2/CLIP 系；
    Universal Image Retrieval ablation ViT-B ≈ ViT-L（52.4 mMP@5 打平）
  - DINOv3 更好但 HF gated（manual 審核＋自訂授權，實測 API 確認），
    DINOv2 ungated＋Apache-2.0 → 公司零門檻部署選 v2；embedder 做成可插拔
    （`embedder.py` 單一介面 `embed(pil_image)->np.ndarray`）
  - 特徵：CLS token ＋ patch tokens mean 兩者各自 L2-normalize 後 concat（1536 維），
    concat 後再整體 L2-normalize（FGVC13 結論：patch 空間特徵對細粒度幾何差異關鍵）
- **前處理（v2 修訂，index 與 query 完全一致，鎖死在 embedder.py）**：
  1. RGB 轉換（去 alpha 時以白底合成）
  2. **白底 pad 成正方形**（不 center-crop——細長水龍頭圖會被裁掉幾何資訊）
  3. resize 至 518×518（14 的倍數，DINOv2 原生解析度），bicubic
  4. ImageNet normalize（mean [0.485,0.456,0.406]、std [0.229,0.224,0.225]）
  5. 不用 AutoImageProcessor 預設（其 center-crop 行為不符）；手寫這五步
- **輪廓比對只當輔助 re-rank 訊號**：aspect ratio 相似度
  `exp(-|ar_q - ar_g|)` 以 0.15 權重併入（純 2D 輪廓在 3/4 視角 vs 側視圖下
  災難性失效；deep embedding 對視角穩健得多）
- 白底目錄圖**不需神經去背**；aspect ratio 從白底閾值化前景 bbox 算
- 索引：`db/index.npz`（float32 matrix + image_id list），numpy cosine，
  語料 <5k 張不用 FAISS/LanceDB

### 3. search：查詢圖 → Top-K 相似產品＋價格
- CLI：`search.py QUERY.jpg [--top 10] [--catalogue methven,uk]
  [--exclude-self] [--html out.html]`
  - `--catalogue`：只搜指定目錄（逗號分隔白名單；跨目錄驗證用，不另設 --exclude）
  - `--exclude-self`：查詢圖本身在庫內時排除完全相同 image_id（自檢索 sanity 之外的測試用）
- 輸出：terminal 表格（排名、目錄、型號、品名、價格或 `—`、相似度%）＋
  自包含 HTML 結果頁（查詢圖、匹配縮圖 base64 內嵌、同欄位）

## 驗收（e2e，v2 修訂為可執行判準）

執行環境：M1 Max MBP，強制 CPU-only（`--device cpu`）；計時記錄於 report。

1. **ingest 健檢**：Methven products 記錄 ≥300 筆且 ≥80% price_source="same_page"；
   UK 記錄 ≥150 筆且 100% price_source="none"；unmatched 比率 <30%
2. **自檢索 sanity（自動）**：隨機抽 20 張庫內圖查自身 → Top-1 = 自己且
   score ≥0.99，全數通過
3. **同族異圖檢索（自動，v3 修訂）**：多 finish 常共用同一張圖（同 image_id
   多筆記錄），拿共用圖測「finish 變體」無意義。改測：從 products 選 5 組
   「code 家族相同（共同前綴 ≥4 字元）且擁有 ≥2 個**不同 image_id**」的組
   （例：Motu 系列 basin mixer 正常照 vs 尺寸圖、或 UK 目錄同系列不同 finish
   各自的照片），以其中一張查詢、`--exclude-self` → Top-5 內含同族另一張圖
   ≥3/5 組通過（跨角度/跨變體檢索本來就比自檢索難，門檻設 3/5）
4. **跨目錄（半自動）**：固定 5 張 UK 產品圖查 `--catalogue methven` → 產出 HTML
   報告存 `eval/cross_catalogue.html`，主 session 人工判讀外型合理性並記錄結論
   （此項無硬性 pass/fail，是給 Calvin 的能力示範）
5. **價格合約（自動）**：Methven 抽樣 10 筆記錄價格與 PDF 原文一致（腳本比對
   pdftotext 抓的 Ex.VAT 值）；UK 全部 price=null
6. **效能（自動記錄，軟性門檻）**：index 全庫 CPU 吞吐 ≥0.5 img/s；單次查詢
   端到端（含模型載入後）<3s
7. 全程無網路 API 呼叫（除首次下載模型權重）

## 誠實預期（給 Calvin 的話術基礎，出自 FGVC13 實測）

- zero-shot 手機實拍→目錄：R@10 約 66%；刁鑽視角掉到 ~31%
- 目錄圖→目錄圖（乾淨對乾淨）：顯著更高，本實驗實測
- 已知失敗模式：同形不同 finish 可能過度聚類、鏡面反光干擾、線稿 vs 照片跨域
- 純輪廓比對 demo（96.1% 那種）換個拍攝角度就崩，不是可靠方案

## NON-GOALS（本輪不做）

- 網頁 UI / 多用戶服務 / 向量資料庫 / 模型微調
- UK 外部價格表實際 join（介面留好、無資料不測）
- 掃描版目錄 OCR 路徑
