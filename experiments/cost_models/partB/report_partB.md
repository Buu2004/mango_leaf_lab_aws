# Member 3 — Model Comparison (Part B)

Mango Leaf Lab · experiments/cost_models · run on Kaggle 2026-12-05 (notebook v2) · Region for cost: ap-southeast-2

## 1. Summary

We compared five pre-trained MangoLeafBD classifiers without retraining: **EfficientNetB0 (the deployed baseline)**, MobileNetV2, ResNet50, EfficientNetB5 and EfficientNetB7. The research question is the trade-off between model size, prediction performance, computational resources and cloud deployment cost.

- **Bigger is not better here.** EfficientNetB7 has 14.7x the parameters of the baseline, is 7.8x slower on CPU and has an **Estimated** Lambda cost 3.1x higher (0.0853 vs 0.0278 USD per 1,000 predictions), with no accuracy gain. EfficientNetB5 costs 2.1x more and scored lower.
- **The baseline sits on the efficient frontier.** EfficientNetB0, MobileNetV2 and ResNet50 are Pareto-optimal. MobileNetV2 is 21 % cheaper but 4 to 7 points less accurate. ResNet50 is about as accurate as B0 for 12 % more cost and 3x the latency.
- **Recommendation:** keep EfficientNetB0 on Lambda. Larger models are not justified at the current scale; if one were ever needed, EfficientNetB7 reaches the EC2 break-even at about 452k predictions per month, against 1.39 million for the baseline.
- **Data leakage:** the random splits used by all three source notebooks put the same leaf in train and test. At least 12 to 15 % of test images have a pixel-identical or near-identical twin in training, about 25 % at embedding similarity ≥ 0.98, and visual inspection suggests the true share is higher. Published accuracies of 97 to 100 % are therefore optimistic.
- **Likely production issue:** the worker's `ml/model.py` loads the baseline's `.h5` weights in a way that, under its pinned TensorFlow 2.22 (Keras 3), skips the input normalisation. In our test this drops accuracy from 0.984 to 0.866 (section 6).

Labels used throughout: **Kaggle-measured** (our notebook), **AWS-measured** (Member 2's Lambda experiment) and **Estimated** (cost derived from both).

## 2. Models and verification (requirement 1)

| Model | Source notebook | Params | Original file | FP32 `.keras` | Input / preprocessing | Load method on Kaggle (Keras 3.13.2) |
|---|---|---:|---:|---:|---|---|
| EfficientNetB0 (baseline) | abdallahwagih | 4.38 M | 17.0 MB `.h5` | 17.5 MB | 224x224 RGB, 0-255, normalisation inside model | architecture rebuilt, 320/320 weights by name |
| MobileNetV2 | diaakotb | 2.44 M | 11.2 MB `.keras` | 9.9 MB | 224x224 RGB, 0-255, no scaling (as trained) | rebuilt + weights from `.keras` archive |
| ResNet50 | diaakotb | 24.11 M | 96.6 MB `.keras` | 92.6 MB | 224x224 RGB, 0-255, no mean subtraction (as trained) | rebuilt + weights from `.keras` archive |
| EfficientNetB5 | diaakotb | 29.11 M | 117.5 MB `.keras` | 113.0 MB | 224x224 (native 456 not used) | rebuilt + weights from `.keras` archive |
| EfficientNetB7 | salihkorkmaz | 64.44 M | 246.7 MB `.h5` | 248.5 MB | 224x224 (native 600 not used); trained on darkened images | rebuilt, 1046/1046 weights by name, ImageNet rescaling folded |

- Class index mapping is alphabetical and identical for all five models (Anthracnose 0 … Sooty Mould 7). Every softmax sums to 1.0.
- Kaggle's current Keras (3.13.2) cannot deserialise the `.keras` files saved with Keras 3.4.1, so the notebook rebuilds each architecture and loads the stored weights. We checked that the rebuilt models reproduce the original models' outputs (maximum difference below 1e-6).
- File hashes, layer counts and heads are in `kaggle_results/model_inspection.csv`.

## 3. Prediction performance (requirements 2 and 3)

| Model | Published test accuracy (authors) | Our re-evaluation: accuracy (95 % CI) | Macro F1 | n |
|---|---:|---:|---:|---:|
| MobileNetV2 | 0.926 | 0.948 (0.928-0.968) | 0.948 | 500 |
| **EfficientNetB0** | 1.000 | 0.984 (0.969-0.997) | 0.983 | 320 |
| ResNet50 | 0.986 | 0.998 (0.994-1.000) | 0.998 | 500 |
| EfficientNetB5 | 0.974 | 0.934 (0.912-0.954) | 0.932 | 500 |
| EfficientNetB7 | 0.972* | 0.982 (0.968-0.992) | 0.981 | 600 |

\* measured by the author on augmented (darkened, rotated) test images.

How to read this table:

- We rebuilt each notebook's split rule (same ratios, seed and stratification; the class labels at the row positions printed in the diaakotb notebook match), but Kaggle now stores the files within each folder in a different order, so the exact test images could not be recovered (`split_verification.csv`, match = False). Our test sets therefore contain images that the models were trained on. The re-evaluation is an **unverified, optimistic** check; for quality claims quote the published column.
- Both columns agree on the ranking that matters: EfficientNetB0, ResNet50 and EfficientNetB7 are all around 97 to 100 %, MobileNetV2 is lowest, and neither large EfficientNet beats the baseline.
- EfficientNetB5 scored lower than published even though our sample likely contains some of its training images. We could not explain this gap, so its quality is the least certain.
- Per-class precision, recall and F1 are in `per_class_metrics.csv`; confusion matrices in `confusion_matrices.csv` and `kaggle_results/figures/confusion_matrices.png`.

## 4. Data leakage in MangoLeafBD (requirement 2)

The audit does not use file names. It links images by MD5 hash, perceptual hash (dHash, all 8 rotations/flips) and an ImageNet embedding (10 augmented views, mutual nearest neighbours), then groups linked images into "leaf groups".

| Link criterion | B0 notebook test | MobileNetV2/ResNet50/B5 test | B7 test |
|---|---:|---:|---:|
| Pixel-identical or near-identical (MD5 + dHash) | 13 % | 15 % | 12 % |
| Embedding similarity ≥ 0.98 | 27 % | 26 % | 24 % |
| Embedding similarity ≥ 0.95 | 87 % | 85 % | 88 % |

Share of each notebook's test images that have a near-duplicate in its training set (Kaggle-measured, `leakage_sensitivity.csv`, figure B4).

- The notebook chose 0.98 automatically so that no group exceeded 20 images (largest group 7). The borderline pairs it rejected, at 0.95 to 0.98 (`audit/borderline_pairs.png`), mostly look like the same leaf rotated or cropped, so 24 to 27 % is a lower bound and the true share is probably much higher.
- Consequence: random splits of MangoLeafBD measure partly memorisation. Only 22 to 36 images are free of near-duplicates for every model at once, too few for a fair head-to-head ranking. A fully fair comparison would require retraining all models on a leaf-grouped split, which was out of scope (no retraining).

## 5. Computational resources (requirements 3 and 4)

Kaggle-measured on Intel Xeon 2.20 GHz, CPU only, 1 thread (as in the Lambda worker), batch size 1, 10 warm-up runs, then 3 repetitions x 50 timed runs, each repetition in a fresh process.

| Model | Forward p50 / p95 (ms) | `predict()` p50 (ms) | Peak RSS (MB) | Model memory (MB) | Load time (s) | First inference (s) |
|---|---:|---:|---:|---:|---:|---:|
| MobileNetV2 | 27.4 / 29.0 | 108 | 924 | 105 | 1.5 | 1.2 |
| **EfficientNetB0** | 46.4 / 48.0 | 127 | 966 | 148 | 2.1 | 2.1 |
| ResNet50 | 144.4 / 147.9 | 225 | 1,096 | 278 | 2.1 | 1.9 |
| EfficientNetB5 | 195.7 / 203.2 | 286 | 1,179 | 361 | 5.6 | 5.4 |
| EfficientNetB7 | 361.5 / 372.8 | 446 | 1,494 | 674 | 9.0 | 7.9 |

- Latency grows much faster than memory. The TensorFlow runtime alone uses about 820 MB, so even B7 adds only about 530 MB to the process.
- Repetition spread of p50 was 0.2 to 4.8 ms, so the benchmark is stable.

## 6. Finding to verify: baseline weights in the deployed worker

`ml/model.py` builds the EfficientNetB0 architecture and calls `load_weights()` on the `.h5` file, and `backend/worker/requirements.txt` pins `tensorflow-cpu==2.22.0rc1`, which runs Keras 3. In Keras 3 that call stores the Normalization layer's ImageNet mean and variance, but the layer keeps using mean 0 and variance 1 unless `finalize_state()` is called.

- Running the repository's own `ml/model.py` under TensorFlow 2.22.0rc1 confirms it: the layer uses mean `[0, 0, 0]` instead of `[0.485, 0.456, 0.406]`, and predicted probabilities change by up to 0.15 (`../scripts/check_worker_normalization.py`).
- Effect on accuracy, reproduced on Kaggle:

| Loader | Accuracy (n=320) | Macro F1 |
|---|---:|---:|
| Correct (normalisation applied) | 0.984 | 0.983 |
| As in `ml/model.py` under Keras 3 | **0.866** | 0.837 |

**Action for Minh:** confirm in the deployed image (the script above runs in it), then add one line after `model.load_weights(...)` in `ml/model.py` that calls `finalize_state()` on the backbone's Normalization layer. This changes accuracy only; latency and every cost figure stay the same.

## 7. Estimated cloud deployment cost (requirement 5)

**AWS-measured reference** (Member 2, EfficientNetB0 on Lambda, 1,024 MB): warm p50 270.5 ms, cold start 11.4 s, **0.0279 USD per 1,000 predictions** with 1 cold start in 8.

**Estimated** for each model: Lambda memory = peak RSS + 15 % (minimum 1,024 MB); warm time = Member 2's measured I/O overhead + Kaggle `predict()` time scaled by the Lambda CPU share; cold time scaled by load time. List price, free tier not applied.

| Model | Lambda memory | Est. warm / cold | **Estimated** USD per 1,000 | vs baseline | Free-tier predictions / month | Break-even vs EC2 t3.medium |
|---|---:|---:|---:|---:|---:|---:|
| MobileNetV2 | 1,024 MB | 238 ms / 8.8 s | 0.0221 | x0.79 | 305k | 1.75 M / month |
| **EfficientNetB0** | 1,024 MB | 271 ms / 11.4 s | 0.0278 | x1.00 | 242k | 1.39 M / month |
| ResNet50 | 1,152 MB | 397 ms / 10.3 s | 0.0310 | x1.12 | 217k | 1.25 M / month |
| EfficientNetB5 | 1,280 MB | 445 ms / 18.8 s | 0.0573 | x2.06 | 117k | 673k / month |
| EfficientNetB7 | 1,664 MB | 525 ms / 21.5 s | 0.0853 | x3.07 | 78k | 452k / month |

- The estimate reproduces Member 2's AWS-measured baseline (0.0278 vs 0.0279 USD), which supports the method.
- At the course scale (up to 100k predictions per month) every model costs under 9 USD per month and the baseline stays inside the Lambda free tier.
- Cold starts get much worse with size: 21.5 s for B7 against 11.4 s for B0.
- EC2 t3.medium (38.54 USD per month, 4 GiB) fits every model, so a larger model makes always-on EC2 worthwhile about 3x sooner. This links to Part A: serverless wins for low and spiky traffic, and the crossover point depends on model size.

## 8. Trade-off and recommendation

| | Model size | Prediction performance | Computational resources | Cloud cost (Estimated) |
|---|---|---|---|---|
| MobileNetV2 | smallest | lowest (0.93-0.95) | fastest | cheapest |
| **EfficientNetB0** | small | top tier (0.98-1.00) | fast | baseline |
| ResNet50 | 5x | top tier (0.99-1.00) | 3x slower | +12 % |
| EfficientNetB5 | 6x | lower than baseline | 4x slower | +106 % |
| EfficientNetB7 | 14x | same as baseline | 8x slower, 21 s cold start | +207 % |

Keep EfficientNetB0. It is on the Pareto frontier, already deployed and measured on AWS, and no candidate offers a meaningful accuracy gain for its extra cost. MobileNetV2 is the option if cost or latency ever matters more than 4 to 7 points of accuracy.

## 9. Limitations

- Models come from different notebooks with different splits, heads and training lengths; they are evaluated, not retrained.
- Our test sets could not be matched to the authors' splits (section 3), and leakage means no model has a truly clean test score.
- Kaggle's CPU is not Lambda's CPU. Latency and cost for non-baseline models are Estimated by scaling from the AWS-measured baseline.
- EfficientNetB5 and B7 run at 224x224, the size they were trained at, below their native resolution.
- EfficientNetB7 was trained only on darkened images. On the clean set it scored 0.976; with inputs darkened to 50 % it scored 0.989.

## 10. Reproduction and files

- Notebook: `mango_model_comparison.ipynb` (Kaggle, no internet, about 60 minutes on CPU). Steps in `kaggle_run_guide.md`.
- Raw outputs: `kaggle_results/` (all CSVs, `summary.md`, notebook figures, audit image, run log).
- Presentation figures: `python -I scripts/make_figures_partB.py <partB dir>` writes `figures/b1`–`b4`.
  - B1 accuracy vs Estimated cost · B2 computational resources · B3 monthly cost vs EC2 · B4 data leakage.
