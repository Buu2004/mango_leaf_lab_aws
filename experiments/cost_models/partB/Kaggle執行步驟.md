# Part B：在 Kaggle 執行模型比較 notebook

整個 notebook 不訓練任何模型，也不需要開網路。建議開 GPU T4，預測和 leakage 分析會快很多；延遲和記憶體的 benchmark 一律強制用 CPU、單執行緒，不受 GPU 影響。

> **第二版（2026-12-05 修正）**：Kaggle 現在的 Keras 3.13 讀不了 diaakotb 用 Keras 3.4 存的 `.keras`，notebook 會自動改成「重建架構＋從檔案裡讀權重」，已在 Keras 3.13 驗證預測結果和原模型一致。也修正了 EfficientNetB5/B7 的 ImageNet 正規化、資料夾順序和 leakage 門檻。請刪掉舊的 notebook，重新 Import 這一版。

## 步驟

1. Kaggle → Create → **New Notebook** → File → **Import Notebook** → 上傳 `mango_model_comparison.ipynb`。
2. 右側 **Add Input**，加入這四個：
   - Dataset：`aryashah2k/mango-leaf-disease-dataset`（新版 Kaggle 會掛在 `/kaggle/input/datasets/...`，notebook 會自己找到）
   - Notebook output：`diaakotb/mango-leaf-diseases-classification`（MobileNetV2、ResNet50、EfficientNetB5）
   - Notebook output：`salihkorkmaz/salih-korkmaz-99-acc-s-n-fland-rma`（EfficientNetB7）
   - 你自己的 private dataset：上傳 `efficientnetb0-Mango Diseases-weights.h5`（基準模型，Minh 給的那個檔案，檔名不要改）
   > 也可以把你下載好的五個模型檔一起上傳成一個 private dataset，notebook 會在 `/kaggle/input` 底下自動找檔名。
3. Settings → Accelerator：**GPU T4（建議）**；Internet：不需要。
4. **Run All**。
5. 跑完後到右側 Output，下載 `model_comparison_results.zip`，傳給我，我幫你寫成報告和簡報。

## 跑完先看這三個地方

- `summary.md` 的 **Model status**：五個模型是不是都 `ok`。EfficientNetB7 失敗不會影響其他四個。
- `split_verification.csv`：重建的測試集有沒有重現原作者公布的準確率（MobileNetV2 0.926、ResNet50 0.986、EfficientNetB5 0.974）。`match = True` 代表切分重建正確，leakage 分析才可信。
  - 如果全部是 `False`：代表 Kaggle 現在的檔案順序和作者當年不同，無法還原原本的測試集。這不是 notebook 錯誤，`summary.md` 會自動加上警告。報告時準確率引用作者公布的數字（表格裡的 Published acc 欄），我們自己算的準確率標成 UNVERIFIED，只拿來說明 leakage；大小、延遲、記憶體、載入時間和 Estimated Cost 不受影響。
- `audit/borderline_pairs.png`：門檻附近的圖片配對，肉眼確認「LINK」的是不是同一片葉子。`summary.md` 裡最大 leaf group 應該在 20 張以內（第一版跑出 497 張是門檻太鬆，已修正）。

## 輸出檔案

| 檔案 | 內容 | 標示 |
|---|---|---|
| `model_inspection.csv` | 參數量、架構、預處理、class 對應、原始檔案大小、FP32 `.keras` 大小、SHA-256 | Kaggle-measured |
| `split_verification.csv` | 切分重建驗證 | Kaggle-measured |
| `leakage_sensitivity.csv` | 不同相似度門檻下的 leakage 比例 | Kaggle-measured |
| `evaluation_set_sizes.csv` | 各評估集大小 | |
| `model_quality.csv` | Accuracy、Macro F1、95% 信賴區間 | Kaggle-measured |
| `per_class_metrics.csv`、`confusion_matrices.csv` | 每類 P/R/F1、混淆矩陣 | Kaggle-measured |
| `cpu_benchmark.csv`、`cpu_benchmark_raw.csv` | 延遲 P50/P95、Peak RSS、載入時間 | Kaggle-measured |
| `aws_measured_baseline.csv` | Alex 在 Lambda 實測的 EfficientNetB0 數據 | AWS-measured |
| `estimated_deployment_cost.csv` | 每千次 Lambda 成本、建議記憶體、EC2 break-even | **Estimated** |
| `model_comparison.csv` | 總表 + Pareto | 混合，欄位名標示 |
| `figures/*.png` | 7 張圖 | 每張圖下方註明 measured / estimated |
| `summary.md` | 自動產生的摘要 | |
