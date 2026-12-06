# Model artifacts (not committed)

The weight files are not stored in Git. Download them from the sources below; the notebook finds them under `/kaggle/input` by file name and records the SHA-256 it actually loaded in `partB/kaggle_results/model_inspection.csv`.

| Model | Role | File | Size (MB) | Params | SHA-256 | Source |
|---|---|---|---:|---:|---|---|
| MobileNetV2 | candidate | `mobilenet_model.keras` | 11.24 | 2,439,496 | `521a684241c138d0e40d2c1a561849d3d6fdf24dc7e0400eedc6ead224bf66ed` | Kaggle notebook output `diaakotb/mango-leaf-diseases-classification` |
| EfficientNetB0 | baseline | `efficientnetb0-Mango Diseases-weights.h5` | 16.99 | 4,384,683 | `ea8d791ca72d669903982f74147cc740b8d0b4f94bb59c3abd2c52f8d725b219` | Kaggle notebook abdallahwagih (EfficientNetB0 Mango Diseases); file supplied by the project team (`ml/model.py` WEIGHTS_PATH) |
| ResNet50 | candidate | `resnet_model.keras` | 96.62 | 24,114,312 | `1842802efd3e8b5e161e7094e8bdeedb92edc5203e18ee063349609f8a16936f` | Kaggle notebook output `diaakotb/mango-leaf-diseases-classification` |
| EfficientNetB5 | candidate | `efficientNet_model.keras` | 117.49 | 29,114,111 | `6f44d87460e95a253a6db92ba135bf404a87754b32f577f38f0a5155abd6f13b` | Kaggle notebook output `diaakotb/mango-leaf-diseases-classification` |
| EfficientNetB7 | candidate | `my_model_weights.h5` | 246.66 | 64,436,767 | `74e915ed382a4827d0989d84bbc119f05a7a8b31c28f707bd35dba0af3bc087c` | Kaggle notebook output `salihkorkmaz/salih-korkmaz-99-acc-s-n-fland-rma` |

Dataset: Kaggle `aryashah2k/mango-leaf-disease-dataset` (MangoLeafBD, 4,000 images, 8 classes). Per-image MD5 hashes are in `partB/kaggle_results/dataset_manifest.csv`.
