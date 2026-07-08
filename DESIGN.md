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
| catalogue-UK.pdf | 43 | 圖＋型號同頁（T8012BNW 式代碼），**整本無價格**（價格表另檔）|
| Methven_One_Book v13 | 115 | 圖＋型號＋價格同區塊（MTBCP 式代碼，Ex.VAT/Inc.VAT），p110+ 有 Code→價格索引 |

已驗證（PyMuPDF probe）：
- 兩本內嵌圖片可帶座標抽出（UK 375 張、Methven 1012 張）
- 文字 word-level 座標可用，型號/價格與產品圖 y 帶重疊 → 空間鄰近關聯可行
- 型號 regex 每目錄不同 → per-catalogue config

## Pipeline 設計（三段）

### 1. ingest：PDF → 產品資料庫
- PyMuPDF 抽圖（帶 rect）＋抽 words（帶座標）
- 過濾小圖（icon <60pt）、logo、色卡
- 型號代碼 regex（per-catalogue config）→ 依空間鄰近綁定圖↔代碼
- 價格：同區塊直接抓（Methven式）或另表 code→price join（UK式）
- 產出 `db/products.jsonl` + `db/images/<catalogue>/<code>.png`

### 2. index：圖片 → 向量索引（研究定稿 2026-07-08）
- **主模型：DINOv2 ViT-B/14（`facebook/dinov2-base`，transformers 載入）**
  - 依據：CVPR2026W FGVC13（工業零件細粒度檢索）DINOv2/v3 >> SigLIP2/CLIP 系；
    Universal Image Retrieval ablation ViT-B ≈ ViT-L（52.4 mMP@5 打平）
  - DINOv3 更好但 HF gated（manual 審核＋自訂授權，實測 API 確認），
    DINOv2 ungated＋Apache-2.0 → 公司零門檻部署選 v2；embedder 做成可插拔
  - 特徵：CLS token ＋ patch tokens mean 兩者 L2-normalize 後 concat
    （FGVC13 結論：patch 空間特徵對細粒度幾何差異關鍵；zero-shot 無訓練的近似做法）
- **輪廓比對只當輔助 re-rank 訊號**：aspect ratio 相似度（研究結論：純 2D 輪廓
  在 3/4 視角 vs 側視圖下災難性失效；deep embedding 對視角穩健得多）
- 白底目錄圖 **不需神經去背**（FGVC13 白底 gallery 無分割前處理仍高檢索率）；
  輪廓抽取用簡單閾值即可
- 索引：numpy cosine（語料 <5k 張），不用 FAISS/LanceDB

### 3. search：查詢圖 → Top-K 相似產品＋價格
- CLI：`search.py query.jpg --top 10` → terminal 表格 + 自包含 HTML 結果頁
  （查詢圖、匹配圖縮圖、相似度%、目錄名、型號、價格）

## 驗收（e2e）

- 自檢索 sanity：目錄內圖片查自身 → Top-1 必須是自己（相似度 ~1.0）
- 留一驗證：Methven 某產品的「另一 finish 變體圖」當查詢 → Top-5 應含同款
- 跨目錄：UK 目錄產品查 Methven → 找到外型最像的款＋價格（人工判讀合理性）
- Calvin 的截圖情境重演：外部標準品圖 → 排名表含型號/價格/相似度
- 全程無網路 API 呼叫（除首次下載模型權重）；CPU-only 計時（index + query）

## 誠實預期（給 Calvin 的話術基礎，出自 FGVC13 實測）

- zero-shot 手機實拍→目錄：R@10 約 66%；刁鑽視角掉到 ~31%
- 目錄圖→目錄圖（乾淨對乾淨）：顯著更高，本實驗實測
- 已知失敗模式：同形不同 finish 可能過度聚類、鏡面反光干擾、線稿 vs 照片跨域
- 純輪廓比對 demo（96.1% 那種）換個拍攝角度就崩，不是可靠方案
