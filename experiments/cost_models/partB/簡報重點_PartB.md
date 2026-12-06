# Part B 簡報重點：模型大小、準確率、資源與雲端成本的取捨

圖檔都在 `partB/figures/`，完整英文報告在 `partB/report_partB.md`。數字標示：Kaggle-measured（我們在 Kaggle 量的）、AWS-measured（Alex 在 Lambda 實測）、Estimated（推算的成本）。

## 投影片 1：研究問題與方法

- 問題：模型越大，準確率有沒有變好？要多付多少運算資源和雲端成本？
- 比較五個別人已經訓練好的模型，不重新訓練：EfficientNetB0（目前系統用的 baseline）、MobileNetV2、ResNet50、EfficientNetB5、EfficientNetB7。
- 統一測量：Kaggle CPU、單執行緒（和 Lambda worker 一樣）、batch size 1、10 次 warm-up、3 × 50 次重複測量。
- 成本：用 Alex 在 AWS 實測的 B0 數據當基準，再依各模型在 Kaggle 量到的差異推算（Estimated）。推算出的 B0 成本 0.0278 USD/千次，和實測 0.0279 幾乎一樣，代表方法可信。

## 投影片 2：大模型更貴，但沒有更準（圖 b1）

- B7 參數量是 B0 的 14.7 倍，Estimated 成本是 3.1 倍（每千次 0.0853 vs 0.0278 USD），準確率沒有比較高。
- B5 成本 2.1 倍，準確率反而比較低。
- B0、MobileNetV2、ResNet50 在 Pareto frontier 上；B5、B7 不在。
- 講法：「在這個資料集上，加大模型只增加成本，沒有換到準確率。」

## 投影片 3：運算資源（圖 b2）

- 延遲：MobileNetV2 27 ms、B0 46 ms、ResNet50 144 ms、B5 196 ms、B7 362 ms（B7 慢 7.8 倍）。
- 記憶體：TensorFlow 本身就用掉約 820 MB，所以 B7 的整體記憶體只多 55%（1,494 vs 966 MB），Lambda 只需要從 1,024 MB 調到 1,664 MB。
- 載入時間：B7 9 秒，B0 2 秒，冷啟動估計從 11.4 秒變成 21.5 秒，使用者等得到。

## 投影片 4：雲端成本與 EC2 break-even（圖 b3）

- 每月 10 萬次預測：B0 約 2.8 USD、B7 約 8.5 USD；B0 每月約 24 萬次以內都在 Lambda 免費額度內，B7 只有 7.8 萬次。
- 和 EC2 t3.medium（每月 38.54 USD）的 break-even：B0 每月 139 萬次，B7 每月 45 萬次。
- 連結 Part A 和教授的回饋：大模型確實比較快達到「EC2 比較划算」的點，但在我們的流量下，Lambda 仍然最便宜。

## 投影片 5：Data leakage（圖 b4）

- MangoLeafBD 的 4,000 張圖是同一批葉子做旋轉、裁切等增強產生的。三個作者都用隨機切分。
- 我們不看檔名，用 MD5、感知雜湊和影像特徵比對：每個作者的測試集裡，至少 12–15% 的圖片在訓練集有幾乎一模一樣的雙胞胎；用特徵相似度 ≥ 0.98 算約 25%，肉眼看門檻附近的配對多半也是同一片葉子，實際比例更高。
- 結論：網路上 97–100% 的準確率有一部分是「背答案」，三個模型之間 1–2% 的差距不能當成真正的差異。

## 投影片 6：建議

- 繼續用 EfficientNetB0 部署在 Lambda：準確率在最高的那一群、速度快、成本最低之一，而且已經在 AWS 實測過。
- 如果未來更在意成本或速度：MobileNetV2 便宜 21%、快 1.7 倍，但準確率低 4–7 個百分點。
- B5、B7 不值得：成本 2–3 倍，沒有換到準確率。

## 可以補充的發現（給 Minh）

- repo 的 `ml/model.py` 用 `load_weights` 讀 `.h5`，worker 鎖定的 TensorFlow 2.22.0rc1 是 Keras 3，這種載入方式不會套用 normalization。我們用 repo 自己的程式在 TF 2.22 跑過確認：normalization 的 mean 是 0，不是 ImageNet 的值。模擬結果準確率從 0.984 掉到 0.866。
- 修正只需要在 `load_weights` 後面呼叫一次 `finalize_state()`，不影響延遲和成本。檢查用的程式：`scripts/check_worker_normalization.py`。

## 限制（被問到時回答）

- 模型來自不同作者，訓練方式、切分方式都不同；我們只評估，不重新訓練。
- Kaggle 現在的檔案順序和作者當年不同，無法還原作者的測試集，所以準確率以作者公布的數字為主，我們自己算的只是輔助檢查。
- Kaggle CPU 不等於 Lambda CPU，非 baseline 模型的 Lambda 延遲和成本都是 Estimated。
