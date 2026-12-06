# Model comparison summary (auto-generated 2026-12-05T19:21:26Z)

Environment: Intel(R) Xeon(R) CPU @ 2.20GHz, 4 logical CPUs, 31.3 GB RAM, TensorFlow 2.21.0, Keras 3.13.2. Benchmarks: CPU only, 1 thread, batch size 1, 10 warm-up, 3x50 timed runs.

## Model status

- MobileNetV2: ok
- EfficientNetB0: ok
- ResNet50: ok
- EfficientNetB5: ok
- EfficientNetB7: ok

## Split reconstruction and data leakage

- Split ordering used: `listdir`; verified against published notebook results: **False** (see split_verification.csv).
- Near-duplicate audit: 3412 leaf groups among 4000 images (MD5 21, dHash 312, embedding 641 links; threshold 0.980).
- Primary leak-free comparison set: `own_test_clean`.
- MobileNetV2: reproduced 0.948 on n=500 vs published 0.926 on n=500 -> no match.
- EfficientNetB0: reproduced 0.984 on n=320 vs published 1.000 on n=320 -> no match.
- ResNet50: reproduced 0.998 on n=500 vs published 0.986 on n=500 -> no match.
- EfficientNetB5: reproduced 0.934 on n=500 vs published 0.974 on n=500 -> no match.
- EfficientNetB7: reproduced 0.982 on n=600 vs published 0.972 on n=600 -> no match.
- **WARNING: the original train/test split could not be reproduced** (the file order of the original Kaggle storage is not available on this mount). `own_test` may therefore contain images the model was trained on, so the accuracy / macro F1 below are UNVERIFIED (likely optimistic). For the presentation quote the published test accuracy (authors' own split) for quality, and use our numbers only to illustrate leakage. Size, latency, memory, loading time and Estimated cost do not depend on the split and remain valid.
- MobileNetV2: own test accuracy 0.948 (n=500) vs leak-free 0.943 (n=369).
- EfficientNetB0: own test accuracy 0.984 (n=320) vs leak-free 0.979 (n=234).
- ResNet50: own test accuracy 0.998 (n=500) vs leak-free 0.997 (n=369).
- EfficientNetB5: own test accuracy 0.934 (n=500) vs leak-free 0.913 (n=369).
- EfficientNetB7: own test accuracy 0.982 (n=600) vs leak-free 0.976 (n=454).

## Comparison table (Kaggle-measured unless marked Estimated)

| Model | Params (M) | FP32 file (MB) | Published acc (authors) | Macro F1 (own_test_clean) UNVERIFIED | Acc (own_test_clean) | Forward p50 / p95 (ms) | Peak RSS (MB) | Load (s) | **Estimated** USD / 1,000 (Lambda) | Pareto |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|
| MobileNetV2 | 2.44 | 9.9 | 0.926 | 0.947 | 0.943 | 27.4 / 29.0 | 924 | 1.54 | 0.0221 | yes |
| EfficientNetB0 (baseline) | 4.38 | 17.5 | 1.000 | 0.977 | 0.979 | 46.4 / 48.0 | 966 | 2.11 | 0.0278 | yes |
| ResNet50 | 24.11 | 92.6 | 0.986 | 0.998 | 0.997 | 144.4 / 147.9 | 1096 | 2.06 | 0.0310 | yes |
| EfficientNetB5 | 29.11 | 113.0 | 0.974 | 0.922 | 0.913 | 195.7 / 203.2 | 1179 | 5.61 | 0.0573 |  |
| EfficientNetB7 | 64.44 | 248.5 | 0.972* | 0.977 | 0.976 | 361.5 / 372.8 | 1494 | 9.02 | 0.0853 |  |

\* EfficientNetB7's published accuracy was measured on augmented (darkened) test images.
AWS-measured reference (EfficientNetB0 on Lambda, Member 2): 1,024 MB warm p50 270.5 ms, cold 11.4 s, 0.0279 USD per 1,000 predictions (1 cold in 8).

## Key findings

- Highest leak-free macro F1 (UNVERIFIED split): **ResNet50** (0.998).
- Pareto-optimal (quality vs latency, estimated cost, memory): MobileNetV2, EfficientNetB0, ResNet50.
- Fastest on CPU: **MobileNetV2** (27.4 ms p50).
- MobileNetV2 vs baseline: macro F1 -0.030, latency x0.59, memory x0.71, estimated cost x0.79.
- ResNet50 vs baseline: macro F1 +0.021, latency x3.11, memory x1.88, estimated cost x1.12.
- EfficientNetB5 vs baseline: macro F1 -0.055, latency x4.22, memory x2.45, estimated cost x2.06.
- EfficientNetB7 vs baseline: macro F1 +0.000, latency x7.80, memory x4.56, estimated cost x3.07.

## Limitations

- Models come from different notebooks with different splits, epochs and heads; they are evaluated, not retrained.
- Leak-free sets are small; see the 95 % bootstrap intervals in model_quality.csv. Sets with n < 80 are indicative only.
- Near-duplicate grouping depends on a similarity threshold; leakage_sensitivity.csv shows the effect of 0.80-0.95.
- EfficientNetB7 was trained on darkened images (brightness 0.4-0.6); its clean-input accuracy is the deployment-relevant number.
- Kaggle CPU differs from Lambda CPU; Lambda latency and cost for non-baseline models are Estimated by ratio scaling.
- EfficientNetB5/B7 run at 224x224 (as trained), below their native resolutions.