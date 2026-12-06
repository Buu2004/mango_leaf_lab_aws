# Part B: Running the Model Comparison Notebook on Kaggle

The notebook does not train any model and does not need internet access. A GPU T4 is recommended because it makes prediction and the leakage analysis much faster; the latency and memory benchmarks are always forced to run on the CPU with a single thread, so they are not affected by the GPU.

> **Version 2 (revised 2026-12-05)**: Kaggle's current Keras 3.13 cannot read the `.keras` files that diaakotb saved with Keras 3.4, so the notebook automatically switches to "rebuild the architecture + read the weights from the file". This was verified on Keras 3.13: the predictions match those of the original model. The ImageNet normalisation for EfficientNetB5/B7, the folder order and the leakage threshold were also corrected. Delete the old notebook and import this version again.

## Steps

1. Kaggle → Create → **New Notebook** → File → **Import Notebook** → upload `mango_model_comparison.ipynb`.
2. Under **Add Input** on the right, add these four inputs:
   - Dataset: `aryashah2k/mango-leaf-disease-dataset` (newer versions of Kaggle mount it under `/kaggle/input/datasets/...`; the notebook finds it automatically)
   - Notebook output: `diaakotb/mango-leaf-diseases-classification` (MobileNetV2, ResNet50, EfficientNetB5)
   - Notebook output: `salihkorkmaz/salih-korkmaz-99-acc-s-n-fland-rma` (EfficientNetB7)
   - Your own private dataset: upload `efficientnetb0-Mango Diseases-weights.h5` (the baseline model, the file provided by Minh; do not rename it)
   > You can also upload all five downloaded model files together as one private dataset; the notebook searches for the file names under `/kaggle/input` automatically.
3. Settings → Accelerator: **GPU T4 (recommended)**; Internet: not needed.
4. **Run All**.
5. When the run has finished, download `model_comparison_results.zip` from Output on the right and send it to me; I will turn it into the report and the slides.

## Check these three things first

- **Model status** in `summary.md`: whether all five models are `ok`. A failure of EfficientNetB7 does not affect the other four.
- `split_verification.csv`: whether the reconstructed test sets reproduce the accuracies published by the original authors (MobileNetV2 0.926, ResNet50 0.986, EfficientNetB5 0.974). `match = True` means that the split was reconstructed correctly; only then is the leakage analysis reliable.
  - If all values are `False`: Kaggle's current file order differs from the order the authors had at the time, so the original test sets cannot be recovered. This is not a notebook error, and `summary.md` adds a warning automatically. In the report, cite the authors' published accuracies (the Published acc column in the table) and label our own computed accuracies as UNVERIFIED, using them only to illustrate the leakage; size, latency, memory, load time and Estimated Cost are not affected.
- `audit/borderline_pairs.png`: image pairs near the threshold; check visually whether the pairs marked "LINK" show the same leaf. The largest leaf group in `summary.md` should contain at most 20 images (the 497 images in the first run were caused by a threshold that was too loose, which has been fixed).

## Output files

| File | Contents | Label |
|---|---|---|
| `model_inspection.csv` | Parameter count, architecture, preprocessing, class mapping, original file size, FP32 `.keras` size, SHA-256 | Kaggle-measured |
| `split_verification.csv` | Verification of the split reconstruction | Kaggle-measured |
| `leakage_sensitivity.csv` | Leakage proportion at different similarity thresholds | Kaggle-measured |
| `evaluation_set_sizes.csv` | Size of each evaluation set | |
| `model_quality.csv` | Accuracy, Macro F1, 95% confidence intervals | Kaggle-measured |
| `per_class_metrics.csv`, `confusion_matrices.csv` | Per-class P/R/F1, confusion matrices | Kaggle-measured |
| `cpu_benchmark.csv`, `cpu_benchmark_raw.csv` | Latency P50/P95, Peak RSS, load time | Kaggle-measured |
| `aws_measured_baseline.csv` | EfficientNetB0 data measured by Alex on Lambda | AWS-measured |
| `estimated_deployment_cost.csv` | Lambda cost per 1,000 predictions, recommended memory, EC2 break-even | **Estimated** |
| `model_comparison.csv` | Summary table + Pareto | Mixed; labelled in the column names |
| `figures/*.png` | 7 figures | Each figure notes measured / estimated below it |
| `summary.md` | Automatically generated summary | |
