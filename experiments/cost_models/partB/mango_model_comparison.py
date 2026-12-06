# %% [markdown]
# # Mango Leaf Lab — Part B: AI model comparison (evaluation only, no training)
#
# **Goal.** Compare five already-trained 8-class mango-leaf classifiers on the trade-off between
# **model size, prediction performance, computational resources and cloud deployment cost**.
#
# | Model | Role | Source (Kaggle notebook) | File |
# |---|---|---|---|
# | EfficientNetB0 | **Baseline** (deployed on AWS Lambda) | abdallahwagih/mango-diseases-classification-efficientnetb0 | `efficientnetb0-Mango Diseases-weights.h5` (weights only) |
# | MobileNetV2 | smaller | diaakotb/mango-leaf-diseases-classification | `mobilenet_model.keras` |
# | ResNet50 | larger CNN | diaakotb/mango-leaf-diseases-classification | `resnet_model.keras` |
# | EfficientNetB5 | larger EfficientNet | diaakotb/mango-leaf-diseases-classification | `efficientNet_model.keras` |
# | EfficientNetB7 | largest (professor: "try a bigger model") | salihkorkmaz/salih-korkmaz-99-acc-s-n-fland-rma | `my_model_weights.h5` (weights only) |
#
# **How to run on Kaggle**
# 1. *Add Input*: dataset **aryashah2k/mango-leaf-disease-dataset**; notebook output **diaakotb/mango-leaf-diseases-classification**;
#    notebook output **salihkorkmaz/salih-korkmaz-99-acc-s-n-fland-rma**; your private dataset containing the baseline
#    `efficientnetb0-Mango Diseases-weights.h5`. (Or upload all five model files as one private dataset.)
# 2. *Settings*: Accelerator **GPU T4** is optional (speeds up the accuracy pass only; all latency/memory benchmarks are forced to CPU).
#    Internet is **not** needed.
# 3. *Run All*. Results are written to `/kaggle/working/model_comparison/` and zipped as `model_comparison_results.zip`.
#
# Every number produced here is labelled **Kaggle-measured**, **AWS-measured** (copied from Member 2's Lambda experiment) or
# **Estimated** (derived from both). They are never mixed in the same column.

# %% [markdown]
# ## 0. Configuration

# %%
import os, sys, json, time, glob, re, gc, hashlib, platform, subprocess, shutil, textwrap, zipfile, traceback
from pathlib import Path

# ---- user-tunable settings ---------------------------------------------------------------
OUT = Path(os.environ.get("MANGO_OUT", "/kaggle/working/model_comparison"))
DATA_DIR = os.environ.get("MANGO_DATA_DIR", "")            # auto-detected when empty
MODEL_SEARCH_DIRS = [p for p in os.environ.get("MANGO_MODEL_DIRS", "/kaggle/input").split(os.pathsep) if p]
BENCH_THREADS = int(os.environ.get("MANGO_BENCH_THREADS", "1"))   # 1 = same as the deployed Lambda worker (OMP/TF threads = 1)
BENCH_WARMUP = int(os.environ.get("MANGO_BENCH_WARMUP", "10"))
BENCH_RUNS = int(os.environ.get("MANGO_BENCH_RUNS", "50"))         # timed runs per repetition
BENCH_REPS = int(os.environ.get("MANGO_BENCH_REPS", "3"))          # repetitions (fresh process each)
BENCH_IMAGES = int(os.environ.get("MANGO_BENCH_IMAGES", "20"))     # distinct real images cycled through
BOOTSTRAP = int(os.environ.get("MANGO_BOOTSTRAP", "1000"))
EMB_BATCH = 64
PRED_BATCH = 32
SEED = 42
SIM_THRESHOLDS = [0.80, 0.85, 0.90, 0.95]                    # sensitivity analysis for near-duplicate linking
DHASH_MAX_HAMMING = 4                                         # of 64 bits, any of 8 dihedral orientations (lowered automatically if groups explode)
MUTUAL_K = 10                                                 # embedding links only between mutual top-k neighbours (prevents chaining)
MAX_GROUP = 20                                                # a leaf + its zoom/rotation copies; larger groups mean the threshold is too loose

CLASS_NAMES = ["Anthracnose", "Bacterial Canker", "Cutting Weevil", "Die Back",
               "Gall Midge", "Healthy", "Powdery Mildew", "Sooty Mould"]   # alphabetical = flow_from_dataframe order

# ---- AWS-measured inputs (Member 2, branch experiment/performance, results/memory_summary.csv) ----
# EfficientNetB0 baseline on Lambda (container image, x86_64, ap-southeast-2), 16 images per setting.
AWS_MEASURED = {
    # memory_mb: warm p50 handler ms, cold platform init ms, cold handler ms, model-load estimate ms, peak memory MB
    3008: dict(warm_p50_ms=226.6, cold_init_ms=4649.7, cold_handler_ms=4643.7, model_load_est_ms=4417.1, peak_mb=872),
    2048: dict(warm_p50_ms=233.2, cold_init_ms=4763.4, cold_handler_ms=4276.8, model_load_est_ms=4043.6, peak_mb=869),
    1536: dict(warm_p50_ms=242.4, cold_init_ms=4113.2, cold_handler_ms=5380.5, model_load_est_ms=5138.1, peak_mb=869),
    1024: dict(warm_p50_ms=270.5, cold_init_ms=4313.8, cold_handler_ms=7041.2, model_load_est_ms=6770.7, peak_mb=871),
    512:  dict(warm_p50_ms=521.3, cold_init_ms=4605.0, cold_handler_ms=17645.5, model_load_est_ms=17124.2, peak_mb=509),
}
AWS_REF_MEMORY_MB = 1024            # Member 2's recommended setting, used as the reference for estimates
COLD_SHARE = 1 / 8                  # Member 2's fixed mix: 1 cold start in 8 requests
LAMBDA_GB_S_USD = 0.0000166667      # ap-southeast-2 x86 list price, AWS Price List API 2026-12-05
LAMBDA_REQ_USD = 0.0000002
EC2_MONTHLY_USD = {"t3.medium (4 GiB)": 0.0528 * 730, "t3.large (8 GiB)": 0.1056 * 730, "t3.xlarge (16 GiB)": 0.2112 * 730}

# ---- published results of the source notebooks (used to verify the split reconstruction) ----
PUBLISHED = {
    "EfficientNetB0": dict(notebook="abdallahwagih", n_test=320, test_acc=1.0),
    "MobileNetV2":    dict(notebook="diaakotb", n_test=500, test_acc=0.926),
    "ResNet50":       dict(notebook="diaakotb", n_test=500, test_acc=0.986),
    "EfficientNetB5": dict(notebook="diaakotb", n_test=500, test_acc=0.974),
    "EfficientNetB7": dict(notebook="salihkorkmaz", n_test=600, test_acc=0.9717,
                           note="published value was measured on AUGMENTED test images (rotation, shift, zoom, flips, brightness 0.4-0.6); not reproducible"),
}
# Rows printed in diaakotb's notebook output (index -> label); they pin down the folder order and the split permutation.
DIAAKOTB_FINGERPRINT = {
    "df":    {0: "Powdery Mildew", 4: "Powdery Mildew", 3995: "Die Back", 3999: "Die Back"},
    "train": [(2370, "Sooty Mould"), (1065, "Anthracnose"), (334, "Powdery Mildew"), (899, "Cutting Weevil"), (3907, "Die Back"),
              (2984, "Gall Midge"), (2756, "Gall Midge"), (3436, "Healthy"), (1884, "Bacterial Canker"), (512, "Cutting Weevil")],
    "test":  [(3312, "Healthy"), (24, "Powdery Mildew"), (2167, "Sooty Mould"), (1233, "Anthracnose"), (2607, "Gall Midge"),
              (3807, "Die Back"), (3878, "Die Back"), (3633, "Die Back"), (1792, "Bacterial Canker"), (338, "Powdery Mildew")],
    "val":   [(2814, "Gall Midge"), (3103, "Healthy"), (503, "Cutting Weevil"), (3333, "Healthy"), (1043, "Anthracnose"),
              (1054, "Anthracnose"), (2831, "Gall Midge"), (2743, "Gall Midge"), (1189, "Anthracnose"), (3526, "Die Back")],
}

for sub in ["", "figures", "fp32_models", "logs", "audit"]:
    (OUT / sub).mkdir(parents=True, exist_ok=True)
STATUS = {}          # model -> "ok" / error text; failures never stop the run
def log(*a):
    msg = " ".join(str(x) for x in a)
    print(msg, flush=True)
    with open(OUT / "logs" / "run_log.txt", "a") as f:
        f.write(time.strftime("%H:%M:%S ") + msg + "\n")

# %% [markdown]
# ## 1. Environment (recorded for reproducibility)

# %%
import numpy as np, pandas as pd
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image
import tensorflow as tf
import keras
from sklearn.model_selection import train_test_split
from sklearn.metrics import accuracy_score, f1_score, precision_recall_fscore_support, confusion_matrix

def cpu_model():
    try:
        for line in open("/proc/cpuinfo"):
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return platform.processor() or "unknown"

def total_ram_gb():
    try:
        for line in open("/proc/meminfo"):
            if line.startswith("MemTotal"):
                return round(int(line.split()[1]) / 1024 / 1024, 1)
    except Exception:
        return None

ENV = dict(
    run_utc=time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    python=sys.version.split()[0], tensorflow=tf.__version__, keras=keras.__version__,
    numpy=np.__version__, cpu=cpu_model(), logical_cpus=os.cpu_count(), ram_gb=total_ram_gb(),
    gpus=[d.name for d in tf.config.list_physical_devices("GPU")],
    bench_threads=BENCH_THREADS, bench_warmup=BENCH_WARMUP, bench_runs=BENCH_RUNS, bench_reps=BENCH_REPS,
    bench_batch_size=1, bench_device="CPU (CUDA_VISIBLE_DEVICES=-1, separate process per measurement)",
)
json.dump(ENV, open(OUT / "environment.json", "w"), indent=2)
log(json.dumps(ENV, indent=2))

# %% [markdown]
# ## 2. Locate the dataset and the five model files

# %%
def find_data_dir():
    if DATA_DIR:
        return DATA_DIR
    cands = []
    for root in MODEL_SEARCH_DIRS:
        for dirpath, dirnames, _ in os.walk(root):
            if set(CLASS_NAMES).issubset(set(dirnames)):
                cands.append(dirpath)
    if not cands:
        raise FileNotFoundError("MangoLeafBD not found: add the dataset aryashah2k/mango-leaf-disease-dataset as Input")
    # prefer the path the source notebooks used
    cands.sort(key=lambda p: (not p.rstrip("/").endswith("mango-leaf-disease-dataset"), len(p)))
    return cands[0]

def find_file(patterns):
    hits = []
    for root in MODEL_SEARCH_DIRS:
        for pat in patterns:
            hits += glob.glob(os.path.join(root, "**", pat), recursive=True)
    hits = sorted(set(hits), key=len)
    return hits[0] if hits else None

DATA_DIR = find_data_dir()
MODEL_FILES = {
    "MobileNetV2":    find_file(["mobilenet_model.keras"]),
    "EfficientNetB0": find_file(["efficientnetb0-Mango Diseases-weights.h5", "efficientnetb0*weights*.h5", "*efficientnetb0*.h5"]),
    "ResNet50":       find_file(["resnet_model.keras"]),
    "EfficientNetB5": find_file(["efficientNet_model.keras"]),
    "EfficientNetB7": find_file(["my_model_weights.h5"]),
}
MODEL_ORDER = ["MobileNetV2", "EfficientNetB0", "ResNet50", "EfficientNetB5", "EfficientNetB7"]   # small -> large
BASELINE = "EfficientNetB0"
log("DATA_DIR =", DATA_DIR)
for k, v in MODEL_FILES.items():
    log(f"{k:15s} -> {v}")
    if v is None:
        STATUS[k] = "model file not found"

# %% [markdown]
# ## 3. Model definitions, loaders and inspection
#
# * `.keras` files (diaakotb) contain architecture + weights and load directly.
# * The two `.h5` files contain **weights only** (Keras 2 format). Their architectures are rebuilt exactly as in the source
#   notebooks / the repository (`ml/model.py`) and weights are assigned **by layer and variable name**, with a check that every
#   variable was found and has the right shape (Keras 3 orders EfficientNet variables differently from Keras 2, so positional
#   loading fails for B7).
# * All five models were trained with `ImageDataGenerator(preprocessing_function=identity)` and `flow_from_dataframe`, i.e.
#   **input = RGB float32 in [0, 255], 224×224, nearest-neighbour resize, no scaling** (EfficientNet models normalise
#   internally; MobileNetV2/ResNet50 heads were trained on the same un-normalised input with frozen ImageNet backbones).
#   This matches `backend/worker/inference.py` (`load_img(target_size=(224,224))` + `img_to_array`). We replicate it exactly.
# * Class index mapping: `flow_from_dataframe` sorts class names alphabetically, giving the same order as `ml/model.py`.

# %%
import h5py
L = keras.layers

LEGACY_HEADS = {   # architecture of the weights-only models, from the source notebooks
    "EfficientNetB0": dict(arch="EfficientNetB0", units=256, dropout=0.45),
    "EfficientNetB7": dict(arch="EfficientNetB7", units=128, dropout=0.45),
}

def build_effnet_head(arch, units, dropout):
    base = getattr(keras.applications, arch)(include_top=False, weights=None, input_shape=(224, 224, 3), pooling="max")
    m = keras.Sequential([base,
                          L.BatchNormalization(axis=-1, momentum=0.99, epsilon=0.001),
                          L.Dense(units, activation="relu"),
                          L.Dropout(dropout),
                          L.Dense(8, activation="softmax")], name=arch.lower() + "_mango")
    m.build((None, 224, 224, 3))
    return m

def load_legacy_h5_by_name(model, path):
    """Assign Keras-2 HDF5 weights by layer/variable name. Raises if any variable is missing or mis-shaped."""
    n_set = n_total = 0
    with h5py.File(path, "r") as f:
        base = model.layers[0]
        g = f[base.name] if base.name in f else f[re.sub(r"_\d+$", "", base.name)]
        for layer in base.layers:
            for w in layer.weights:
                n_total += 1
                vname = w.name.split("/")[-1]
                lname = layer.name if layer.name in g else re.sub(r"_\d+$", "", layer.name)
                key = f"{vname}:0"
                if lname in g and key not in g[lname] and vname == "kernel" and "depthwise_kernel:0" in g[lname]:
                    key = "depthwise_kernel:0"
                if lname not in g or key not in g[lname]:
                    raise KeyError(f"missing weight {layer.name}/{key}")
                arr = np.array(g[lname][key])
                if arr.shape != tuple(w.shape):
                    raise ValueError(f"shape mismatch {layer.name}/{key}: file {arr.shape} vs model {tuple(w.shape)}")
                w.assign(arr); n_set += 1
        names = [n.decode() if isinstance(n, bytes) else n for n in f.attrs["layer_names"]]
        head_groups = [n for n in names if n != g.name.strip("/") and len(f[n].keys())]
        head_groups = [n for n in head_groups if n in f and n in f[n]]
        head_layers = [l for l in model.layers[1:] if l.weights]
        if len(head_groups) != len(head_layers):
            raise ValueError(f"head mismatch: file {head_groups} vs model {[l.name for l in head_layers]}")
        for layer, gname in zip(head_layers, head_groups):
            for w in layer.weights:
                n_total += 1
                arr = np.array(f[gname][gname][w.name.split("/")[-1] + ":0"])
                if arr.shape != tuple(w.shape):
                    raise ValueError(f"head shape mismatch {gname}/{w.name}: {arr.shape} vs {tuple(w.shape)}")
                w.assign(arr); n_set += 1
    if n_set != n_total:
        raise ValueError(f"only {n_set}/{n_total} variables assigned")
    return n_set, n_total

IMAGENET_STDDEV_RGB = [0.229, 0.224, 0.225]

def build_diaakotb(name):
    """Architectures exactly as in diaakotb's notebook (backbones built without downloading weights)."""
    if name == "MobileNetV2":
        base = keras.applications.MobileNetV2(include_top=False, weights=None, input_shape=(224, 224, 3), pooling="max")
        head = [L.Dropout(0.4), L.Dense(128, activation="relu"), L.Dense(128, activation="relu"), L.Dropout(0.4), L.Dense(8, activation="softmax")]
    elif name == "ResNet50":
        base = keras.applications.ResNet50(include_top=False, weights=None, input_shape=(224, 224, 3))
        head = [L.GlobalAveragePooling2D(), L.Dense(256, activation="relu"), L.Dropout(0.2), L.Dense(8, activation="softmax")]
    elif name == "EfficientNetB5":
        base = keras.applications.EfficientNetB5(include_top=False, weights=None, input_shape=(224, 224, 3), pooling="max")
        head = [L.Dropout(0.2), L.BatchNormalization(), L.Dense(256, activation="relu"), L.Dropout(0.2),
                L.Dense(256, activation="relu"), L.Dropout(0.2), L.Dense(8, activation="softmax")]
    else:
        raise ValueError(name)
    m = keras.Sequential([base] + head, name=name.lower() + "_mango")
    m.build((None, 224, 224, 3))
    return m

def finalize_normalization(model):
    """Keras 3 Normalization layers only use assigned mean/variance after finalize_state()."""
    for l in model.layers[0].layers:
        if l.__class__.__name__ == "Normalization":
            l.finalize_state()

def fold_imagenet_rescaling(model):
    """keras.applications EfficientNet built with weights='imagenet' (Keras >= 2.10) adds Rescaling(1/sqrt(stddev)) after
    Normalization. Building with weights=None omits that stateless layer; folding it into the variance is exactly equivalent."""
    norm = [l for l in model.layers[0].layers if l.__class__.__name__ == "Normalization"][0]
    var = [w for w in norm.weights if w.name.split("/")[-1].startswith("variance")][0]
    var.assign(np.array(var.numpy()) * np.array(IMAGENET_STDDEV_RGB, "float32").reshape(tuple(var.shape)))
    norm.finalize_state()

def load_keras_weights_file(model, keras_path):
    import tempfile
    with zipfile.ZipFile(keras_path) as z, tempfile.TemporaryDirectory() as d:
        z.extract("model.weights.h5", d)
        model.load_weights(os.path.join(d, "model.weights.h5"))
    return model

# Which Keras version trained the weights-only models decides whether the extra ImageNet rescaling existed:
#   EfficientNetB0: TF/Keras 2.9.1 (pip-installed in abdallahwagih's notebook) -> no extra rescaling
#   EfficientNetB7: Keras 2.13.1 (stored in the .h5 attributes) with weights="imagenet" -> extra rescaling present
FOLD_RESCALING = {"EfficientNetB0": False, "EfficientNetB7": True}

def load_original(name, fold=None):
    """Load a model from its ORIGINAL file. Returns (model, info)."""
    keras.backend.clear_session(); gc.collect()
    path = MODEL_FILES[name]
    if path is None:
        raise FileNotFoundError(f"{name}: file not found")
    if path.endswith(".keras"):
        try:
            m = keras.models.load_model(path, compile=False)
            info = dict(load_method=f"keras.models.load_model (.keras saved by Keras 3.4.1, loaded by {keras.__version__})")
        except Exception as e:
            # Some Keras 3 versions cannot deserialize these Sequential configs; rebuild the identical architecture and
            # load the weights stored inside the .keras archive. Verified offline: outputs identical to load_model (<1e-6).
            keras.backend.clear_session()
            m = load_keras_weights_file(build_diaakotb(name), path)
            if name == "EfficientNetB5":
                fold_imagenet_rescaling(m)
            info = dict(load_method=f"architecture rebuilt + weights from .keras archive (load_model failed: {type(e).__name__})")
    else:
        cfg = LEGACY_HEADS[name]
        m = build_effnet_head(**cfg)
        n_set, n_total = load_legacy_h5_by_name(m, path)
        finalize_normalization(m)
        do_fold = FOLD_RESCALING[name] if fold is None else fold
        if do_fold:
            fold_imagenet_rescaling(m)
        info = dict(load_method=f"architecture rebuilt from source notebook; {n_set}/{n_total} weights assigned by name"
                                + ("; ImageNet rescaling folded" if do_fold else ""))
    return m, info

def describe(model):
    base = model.layers[0] if hasattr(model.layers[0], "layers") else None
    head = [f"{l.__class__.__name__}({getattr(l, 'units', getattr(l, 'rate', ''))})" for l in model.layers[1:]]
    dtypes = sorted({w.dtype if isinstance(w.dtype, str) else w.dtype.name for w in model.weights})
    return dict(
        params_total=int(model.count_params()),
        params_trainable=int(sum(np.prod(w.shape) for w in model.trainable_weights)),
        backbone=base.name if base is not None else "",
        backbone_trainable_flag=bool(base.trainable) if base is not None else None,   # False = frozen in source notebook (.keras); rebuilt models default True
        n_layers_backbone=len(base.layers) if base is not None else None,
        head=" -> ".join(head),
        input_shape="(None, 224, 224, 3)",
        output_units=int(model.layers[-1].units),
        weight_dtypes=",".join(dtypes),
        backbone_internal_normalisation=any(l.__class__.__name__ in ("Rescaling", "Normalization") for l in (base.layers if base else [])),
    )

PREPROCESSING = {
    "MobileNetV2":    "RGB 224x224 nearest resize, float32 0-255, no scaling (as trained; ImageNet backbone frozen)",
    "ResNet50":       "RGB 224x224 nearest resize, float32 0-255, no caffe mean subtraction (as trained; backbone frozen)",
    "EfficientNetB0": "RGB 224x224 nearest resize, float32 0-255 (EfficientNet rescales/normalises internally)",
    "EfficientNetB5": "RGB 224x224 nearest resize, float32 0-255 (EfficientNet rescales/normalises internally; native size 456 not used)",
    "EfficientNetB7": "RGB 224x224 nearest resize, float32 0-255 (internal normalisation; native size 600 not used). "
                      "NOTE: trained with brightness_range=[0.4,0.6] augmentation, so training images were always darkened",
}

def file_size_mb(p):
    return round(os.path.getsize(p) / 1024 / 1024, 2) if p and os.path.exists(p) else None

def sha256(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()

inspection = []
for name in MODEL_ORDER:
    row = dict(model=name, role="baseline" if name == BASELINE else "candidate", source_notebook=PUBLISHED[name]["notebook"],
               original_file=os.path.basename(MODEL_FILES[name]) if MODEL_FILES[name] else None,
               original_file_mb=file_size_mb(MODEL_FILES[name]),
               original_sha256=sha256(MODEL_FILES[name]) if MODEL_FILES[name] else None,
               preprocessing=PREPROCESSING[name], class_index_mapping=json.dumps({c: i for i, c in enumerate(CLASS_NAMES)}))
    try:
        m, info = load_original(name)
        row.update(info); row.update(describe(m))
        # unified FP32 deployment format: Keras v3 .keras, float32 weights
        fp32 = OUT / "fp32_models" / f"{name}.keras"
        m.save(fp32)
        row["fp32_keras_file_mb"] = file_size_mb(str(fp32))
        row["fp32_weights_mb_theoretical"] = round(row["params_total"] * 4 / 1024 / 1024, 2)
        # sanity: output is a probability distribution over 8 classes
        p = m(np.zeros((1, 224, 224, 3), "float32"), training=False).numpy()
        row["softmax_sum_check"] = round(float(p.sum()), 4)
        STATUS.setdefault(name, "ok")
        del m
    except Exception as e:
        STATUS[name] = f"load failed: {type(e).__name__}: {e}"
        log(f"!! {name} could not be loaded; the other models continue.\n{traceback.format_exc()}")
    row["status"] = STATUS.get(name)
    inspection.append(row)
    keras.backend.clear_session(); gc.collect()

inspection_df = pd.DataFrame(inspection)
inspection_df.to_csv(OUT / "model_inspection.csv", index=False)
inspection_df[["model", "status", "params_total", "original_file_mb", "fp32_keras_file_mb", "head", "weight_dtypes"]]

# %% [markdown]
# ## 4. Dataset index exactly as the source notebooks built it
#
# All three source notebooks build the file list with `os.listdir` over class folders (no sorting) and then call
# `train_test_split`. The folder order of the original storage is known from their printed outputs and is forced here;
# the order of files inside each folder is not printed, so two candidates (current `listdir`, `sorted`) are tried and kept
# only if they reproduce the published test accuracies. We also record a manifest (MD5, size, resolution) of all images.

# %%
# Folder order of the ORIGINAL Kaggle storage, recovered from the index->label rows printed by all three source notebooks.
# Kaggle's current storage lists folders alphabetically, which changes every random split, so we force the original order.
ORIGINAL_FOLDER_ORDER = ["Powdery Mildew", "Cutting Weevil", "Anthracnose", "Bacterial Canker",
                         "Sooty Mould", "Gall Midge", "Healthy", "Die Back"]

def build_df(order="listdir"):
    paths, labels = [], []
    folds = [f for f in ORIGINAL_FOLDER_ORDER if os.path.isdir(os.path.join(DATA_DIR, f))]
    folds += [f for f in os.listdir(DATA_DIR) if f not in folds]
    for fold in folds:
        fp = os.path.join(DATA_DIR, fold)
        if not os.path.isdir(fp):
            continue
        files = os.listdir(fp)
        if order == "sorted":
            files = sorted(files)
        for fn in files:
            paths.append(os.path.join(fp, fn)); labels.append(fold)
    return pd.DataFrame({"filepaths": paths, "labels": labels})

df = build_df("listdir")
log(f"{len(df)} images, folder order: {list(dict.fromkeys(df.labels))}")

def md5(p):
    return hashlib.md5(open(p, "rb").read()).hexdigest()

manifest = df.copy()
manifest["md5"] = [md5(p) for p in manifest.filepaths]
manifest["bytes"] = [os.path.getsize(p) for p in manifest.filepaths]
sizes = [Image.open(p).size for p in manifest.filepaths]
manifest["width"] = [s[0] for s in sizes]; manifest["height"] = [s[1] for s in sizes]
manifest["file"] = [os.path.relpath(p, DATA_DIR) for p in manifest.filepaths]
manifest[["file", "labels", "md5", "bytes", "width", "height"]].to_csv(OUT / "dataset_manifest.csv", index=False)
manifest.groupby("labels").size()

# %% [markdown]
# ## 5. Reconstruct each source notebook's train / validation / test split and verify it
#
# * **abdallahwagih (EfficientNetB0)**: 80 % train, then 60/40 of the rest → valid / test (seed 123, not stratified).
# * **diaakotb (MobileNetV2, ResNet50, EfficientNetB5)**: 75 % train, rest 50/50 → test / valid (seed 7, stratified).
# * **salihkorkmaz (EfficientNetB7)**: 70 % train, rest 50/50 → valid / test (seed 123, not stratified).
#
# Verification: (1) the index→label rows printed in diaakotb's notebook output must match; (2) re-evaluating the models on the
# reconstructed test sets must reproduce the published test accuracies (section 8). If both `listdir` and `sorted` orderings are
# possible we keep the one that reproduces the published numbers.

# %%
def splits_for(df_):
    out = {}
    tr, dummy = train_test_split(df_, train_size=0.8, shuffle=True, random_state=123)
    va, te = train_test_split(dummy, train_size=0.6, shuffle=True, random_state=123)
    out["abdallahwagih"] = dict(train=set(tr.index), val=set(va.index), test=list(te.index))
    tr, te = train_test_split(df_, train_size=0.75, shuffle=True, random_state=7, stratify=df_["labels"])
    te, va = train_test_split(te, train_size=0.5, shuffle=True, random_state=7, stratify=te["labels"])
    out["diaakotb"] = dict(train=set(tr.index), val=set(va.index), test=list(te.index))
    tr, dummy = train_test_split(df_, train_size=0.7, shuffle=True, random_state=123)
    va, te = train_test_split(dummy, train_size=0.5, shuffle=True, random_state=123)
    out["salihkorkmaz"] = dict(train=set(tr.index), val=set(va.index), test=list(te.index))
    return out

def fingerprint_check(df_):
    if len(df_) != 4000:
        return False, f"dataset has {len(df_)} images, expected 4000"
    sp = splits_for(df_)["diaakotb"]
    ok = all(df_.labels[i] == lab for i, lab in DIAAKOTB_FINGERPRINT["df"].items())
    for part in ("train", "test", "val"):
        ids = sp[part] if part != "test" else set(sp[part])
        ok &= all(i in ids and df_.labels[i] == lab for i, lab in DIAAKOTB_FINGERPRINT[part])
    return ok, "index/label rows match diaakotb's published output" if ok else "fingerprint rows do NOT match"

ORDERINGS = {}
for order in ("listdir", "sorted"):
    d = build_df(order)
    ok, msg = fingerprint_check(d)
    ORDERINGS[order] = dict(df=d, fingerprint_ok=ok, fingerprint_msg=msg)
    log(f"ordering={order}: {msg}")

# Paths are the identity of an image; indices are only valid within one ordering.
def split_paths(order):
    d = ORDERINGS[order]["df"]; sp = splits_for(d)
    return {nb: {k: (set(d.filepaths[list(v)]) if k != "test" else list(d.filepaths[v])) for k, v in parts.items()}
            for nb, parts in sp.items()}

SPLITS = {o: split_paths(o) for o in ORDERINGS}
NOTEBOOK_OF = {m: PUBLISHED[m]["notebook"] for m in MODEL_ORDER}

# %% [markdown]
# ## 6. Data-leakage audit: near-duplicate groups (not file names)
#
# MangoLeafBD contains ~1,800 distinct leaves; the remaining images are **zoomed or rotated copies**. A random image-level split
# therefore puts copies of the same leaf in both train and test. File names cannot detect this, so we group images by content:
#
# 1. **Exact duplicates**: identical MD5.
# 2. **Perceptual hash**: 64-bit difference hash (dHash) computed for all 8 dihedral orientations (rotations by 90° and mirror);
#    two images are linked if any orientation pair is within `DHASH_MAX_HAMMING` bits.
# 3. **Deep embedding similarity**: the frozen ImageNet MobileNetV2 backbone (identical to `keras.applications.MobileNetV2`
#    ImageNet weights because it was frozen during training, so it carries no knowledge of this dataset's labels) produces a
#    1,280-d descriptor averaged over 10 views (8 rotations/mirrors of the centre crop + 2 zoomed crops) (robust to rotation and zoom). Two images of the
#    **same class** are linked if their cosine similarity ≥ threshold **and** each is among the other's 10 nearest neighbours
#    (mutual k-NN, which prevents chaining). The threshold is chosen from the data (valley of the nearest-neighbour similarity
#    distribution, Otsu) and automatically raised if any group grows beyond 20 images (implausible for one leaf); a sensitivity
#    table reports every result for 0.80–0.95.
#
# Links are merged with union-find into **leaf groups**. An image is *clean* for a model only if **no image of its group** was in
# that model's training or validation set. A contact sheet of borderline pairs is saved for visual checking.

# %%
def dihedral(img):
    out = []
    for k in range(4):
        r = np.rot90(img, k)
        out += [r, r[:, ::-1]]
    return out

def dhash_bits(gray):
    small = np.asarray(Image.fromarray(gray).resize((9, 8), Image.BILINEAR), dtype=np.int16)
    return (small[:, 1:] > small[:, :-1]).flatten()

paths_all = list(df.filepaths)
idx_of = {p: i for i, p in enumerate(paths_all)}
labels_all = np.array(df.labels)

# 6.1 exact duplicates
md5_all = manifest.set_index("filepaths").loc[paths_all, "md5"].values

# 6.2 dihedral dHash
dh = np.zeros((len(paths_all), 8, 64), bool)
for i, p in enumerate(paths_all):
    g = np.asarray(Image.open(p).convert("L"))
    for j, v in enumerate(dihedral(g)):
        dh[i, j] = dhash_bits(np.ascontiguousarray(v))
packed = np.packbits(dh, axis=-1)                       # (N, 8 orientations, 8 bytes)
POP = np.array([bin(i).count("1") for i in range(256)], np.uint8)
dh_pairs = {}
for j in range(8):
    for start in range(0, len(paths_all), 500):           # chunked to bound memory
        a_ = packed[start:start + 500, 0, :]
        ham = POP[np.bitwise_xor(a_[:, None, :], packed[None, :, j, :])].sum(-1)
        a, b = np.where(ham <= DHASH_MAX_HAMMING)
        for x, y in zip(a + start, b):
            if x != y and labels_all[x] == labels_all[y]:
                key = (int(min(x, y)), int(max(x, y)))
                dh_pairs[key] = min(dh_pairs.get(key, 99), int(ham[x - start, y]))
log(f"dHash links: {len(dh_pairs)}")

# 6.3 embeddings from the frozen ImageNet MobileNetV2 backbone
def load_rgb(p, size=224):
    return np.asarray(Image.open(p).convert("RGB").resize((size, size), Image.NEAREST), dtype=np.float32)

emb = None
try:
    keras.backend.clear_session()
    mnv2, _ = load_original("MobileNetV2")
    backbone = mnv2.layers[0]
    def views(p):
        im = Image.open(p).convert("RGB")
        w, h = im.size; s = min(w, h)
        crops = [im.crop(((w - s) // 2, (h - s) // 2, (w + s) // 2, (h + s) // 2)),
                 im.crop(((w - int(s * .7)) // 2, (h - int(s * .7)) // 2, (w + int(s * .7)) // 2, (h + int(s * .7)) // 2))]
        full = np.asarray(crops[0].resize((224, 224), Image.BILINEAR), dtype=np.float32)
        zoom = np.asarray(crops[1].resize((224, 224), Image.BILINEAR), dtype=np.float32)
        vs = dihedral(full) + [zoom, np.rot90(zoom)]          # 10 views: rotation/mirror and zoom robust
        return np.stack([np.ascontiguousarray(v) for v in vs])
    feats = []
    for i in range(0, len(paths_all), 8):
        batch = np.concatenate([views(p) for p in paths_all[i:i + 8]])
        f = backbone(keras.applications.mobilenet_v2.preprocess_input(batch), training=False).numpy()
        f = f.reshape(-1, 10, f.shape[-1]).mean(1)
        feats.append(f)
    emb = np.concatenate(feats)
    emb /= np.linalg.norm(emb, axis=1, keepdims=True) + 1e-12
    np.save(OUT / "audit" / "embeddings.npy", emb)
    del mnv2, backbone
except Exception as e:
    log(f"!! embedding step failed ({e}); leakage audit falls back to MD5 + dHash only")

same_class = labels_all[:, None] == labels_all[None, :]
if emb is not None:
    S = emb @ emb.T
    np.fill_diagonal(S, -1)
    nn_sim_same = np.where(same_class, S, -1).max(1)
    nn_sim_other = np.where(~same_class, S, -1).max(1)
    # Otsu threshold on the nearest-neighbour similarity distribution, clipped to a sane range
    hist, edges = np.histogram(nn_sim_same, bins=100, range=(0, 1))
    centers = (edges[:-1] + edges[1:]) / 2
    best, thr_otsu = -1, 0.9
    for t in range(1, 100):
        w0, w1 = hist[:t].sum(), hist[t:].sum()
        if w0 == 0 or w1 == 0:
            continue
        m0 = (hist[:t] * centers[:t]).sum() / w0; m1 = (hist[t:] * centers[t:]).sum() / w1
        var = w0 * w1 * (m0 - m1) ** 2
        if var > best:
            best, thr_otsu = var, edges[t]
    SIM_THR = float(np.clip(thr_otsu, 0.80, 0.97))
    # mutual k-nearest-neighbour mask (within class)
    Sc = np.where(same_class, S, -1)
    topk = np.argsort(-Sc, axis=1)[:, :MUTUAL_K]
    knn = np.zeros_like(same_class)
    knn[np.repeat(np.arange(len(S)), MUTUAL_K), topk.ravel()] = True
    MUTUAL = knn & knn.T
    del Sc
else:
    S = None; SIM_THR = None; MUTUAL = None
log(f"embedding similarity threshold (Otsu, clipped) = {SIM_THR}")

DH_MAX = DHASH_MAX_HAMMING
def union_find_groups(threshold, dh_max=None):
    dh_max = DH_MAX if dh_max is None else dh_max
    parent = list(range(len(paths_all)))
    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x
    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra
    by_md5 = {}
    for i, h in enumerate(md5_all):
        by_md5.setdefault(h, []).append(i)
    n_md5 = 0
    for ids in by_md5.values():
        for j in ids[1:]:
            union(ids[0], j); n_md5 += 1
    n_dh = 0
    for (a, b), h in dh_pairs.items():
        if h <= dh_max:
            union(a, b); n_dh += 1
    n_emb = 0
    if S is not None and threshold is not None:
        a, b = np.where(np.triu(S >= threshold, 1) & same_class & MUTUAL)
        for x, y in zip(a, b):
            union(int(x), int(y))
        n_emb = len(a)
    return np.array([find(i) for i in range(len(paths_all))]), dict(md5_links=n_md5, dhash_links=n_dh, dhash_max_hamming=dh_max, embedding_links=n_emb)

GROUP, LINKS = union_find_groups(SIM_THR)
# guard: a leaf plus its zoom/rotation copies cannot form a group of hundreds of images. Tighten dHash first, then the
# embedding threshold, until no implausibly large group remains.
while pd.Series(GROUP).value_counts().max() > MAX_GROUP:
    if DH_MAX > 0:
        DH_MAX -= 1
    elif SIM_THR is not None and SIM_THR < 0.995:
        SIM_THR = round(SIM_THR + 0.005, 3)
    else:
        break
    GROUP, LINKS = union_find_groups(SIM_THR)
gsize = pd.Series(GROUP).value_counts()
log(f"{len(gsize)} leaf groups (expected ~1,800 distinct leaves); group size: max {gsize.max()}, mean {gsize.mean():.2f}; links {LINKS}")

# contact sheet of borderline pairs (for visual verification of the threshold)
if S is not None:
    tri = np.triu(same_class, 1)
    a, b = np.where(tri & (np.abs(S - SIM_THR) < 0.03))
    pick = np.random.RandomState(SEED).permutation(len(a))[:12]
    if len(pick):
        fig, axes = plt.subplots(len(pick), 2, figsize=(4, 2 * len(pick)))
        axes = np.atleast_2d(axes)
        for r, k in enumerate(pick):
            for c, ii in enumerate((a[k], b[k])):
                axes[r, c].imshow(Image.open(paths_all[ii]).convert("RGB")); axes[r, c].axis("off")
            axes[r, 0].set_title(f"sim={S[a[k], b[k]]:.3f} {'LINK' if S[a[k], b[k]] >= SIM_THR else 'no link'}", fontsize=7, loc="left")
        fig.tight_layout(); fig.savefig(OUT / "audit" / "borderline_pairs.png", dpi=110); plt.close(fig)

# %% [markdown]
# ## 7. Evaluation sets
#
# | Set | Definition | Comparable across models? |
# |---|---|---|
# | `own_test` | the model's own published test split (as in its notebook) | no (different images per notebook) |
# | `own_test_clean` | `own_test` minus images whose leaf group touches the model's own train/val | no |
# | `diaakotb_clean` | diaakotb test images clean for diaakotb (same images for MobileNetV2, ResNet50, EfficientNetB5) | yes, for those 3 |
# | `common_clean_4` | images clean for **all** four notebooks' models except B7 | yes, 4 models |
# | `common_clean_5` | images clean for **all five** models | yes, 5 models (often very small) |

# %%
def chosen_ordering():
    return "listdir" if ORDERINGS["listdir"]["fingerprint_ok"] or not ORDERINGS["sorted"]["fingerprint_ok"] else "sorted"

def build_sets(order, group):
    sp = SPLITS[order]
    seen_groups = {nb: {group[idx_of[p]] for p in (sp[nb]["train"] | sp[nb]["val"])} for nb in sp}
    def clean_for(nb, p):
        return group[idx_of[p]] not in seen_groups[nb]
    sets = {}
    for m in MODEL_ORDER:
        nb = NOTEBOOK_OF[m]
        sets[(m, "own_test")] = list(sp[nb]["test"])
        sets[(m, "own_test_clean")] = [p for p in sp[nb]["test"] if clean_for(nb, p)]
    dia = [p for p in sp["diaakotb"]["test"] if clean_for("diaakotb", p)]
    for m in ("MobileNetV2", "ResNet50", "EfficientNetB5"):
        sets[(m, "diaakotb_clean")] = dia
    c4 = [p for p in paths_all if clean_for("abdallahwagih", p) and clean_for("diaakotb", p)]
    c5 = [p for p in c4 if clean_for("salihkorkmaz", p)]
    for m in MODEL_ORDER:
        if m != "EfficientNetB7":
            sets[(m, "common_clean_4")] = c4
        sets[(m, "common_clean_5")] = c5
    return sets

ORDER = chosen_ordering()
SETS = build_sets(ORDER, GROUP)
set_sizes = pd.DataFrame([dict(model=m, eval_set=s, n_images=len(v), per_class_min=int(pd.Series([labels_all[idx_of[p]] for p in v]).value_counts().reindex(CLASS_NAMES).fillna(0).min()) if v else 0)
                          for (m, s), v in SETS.items()])
set_sizes.to_csv(OUT / "evaluation_set_sizes.csv", index=False)

# leakage sensitivity: how many own-test images are leaked at each threshold
sens = []
for thr in ([None] + sorted(set(SIM_THRESHOLDS + ([SIM_THR] if SIM_THR else [])))):
    g, links = union_find_groups(thr)
    s_ = build_sets(ORDER, g)
    row = dict(embedding_threshold=thr if thr is not None else "off (MD5+dHash only)", n_groups=len(set(g)), **links)
    for m in ("EfficientNetB0", "MobileNetV2", "EfficientNetB7"):
        nb = NOTEBOOK_OF[m]
        row[f"{nb}_test_leaked_pct"] = round(100 * (1 - len(s_[(m, 'own_test_clean')]) / max(1, len(s_[(m, 'own_test')]))), 1)
    row["common_clean_4"] = len(s_[("EfficientNetB0", "common_clean_4")]); row["common_clean_5"] = len(s_[("EfficientNetB0", "common_clean_5")])
    sens.append(row)
leak_sensitivity = pd.DataFrame(sens)
leak_sensitivity.to_csv(OUT / "leakage_sensitivity.csv", index=False)
leak_sensitivity

# %% [markdown]
# ## 8. Predictions and quality metrics (Kaggle-measured)
#
# Each model predicts once on the union of all evaluation images (both orderings, so the split check can use either).
# Metrics: accuracy, macro F1, per-class precision/recall/F1, confusion matrix, 95 % bootstrap confidence intervals.

# %%
needed = sorted({p for v in SETS.values() for p in v} | {p for o in SPLITS for nb in SPLITS[o] for p in SPLITS[o][nb]["test"]})
log(f"images to predict per model: {len(needed)}")
X_cache = {}
def batch_arrays(paths):
    return np.stack([load_rgb(p) for p in paths])

PRED = {}
for name in MODEL_ORDER:
    if STATUS.get(name) != "ok":
        continue
    try:
        m = keras.models.load_model(OUT / "fp32_models" / f"{name}.keras", compile=False)
        probs = []
        for i in range(0, len(needed), PRED_BATCH):
            probs.append(m.predict(batch_arrays(needed[i:i + PRED_BATCH]), verbose=0))
        PRED[name] = dict(zip(needed, np.concatenate(probs)))
        if name == "EfficientNetB7":   # diagnostic: same weights without the ImageNet rescaling fold
            try:
                keras.backend.clear_session()
                mv, _ = load_original("EfficientNetB7", fold=False)
                probs_v = [mv.predict(batch_arrays(needed[i:i + PRED_BATCH]), verbose=0) for i in range(0, len(needed), PRED_BATCH)]
                PRED["EfficientNetB7 (diagnostic: no ImageNet rescaling)"] = dict(zip(needed, np.concatenate(probs_v)))
                del mv
            except Exception as e:
                log(f"!! B7 diagnostic variant failed: {e}")
        if name == "EfficientNetB0":   # diagnostic: the exact loader used by the deployed Lambda worker (ml/model.py)
            try:
                keras.backend.clear_session()
                md = build_effnet_head(**LEGACY_HEADS["EfficientNetB0"]); md.load_weights(MODEL_FILES["EfficientNetB0"])
                probs_v = [md.predict(batch_arrays(needed[i:i + PRED_BATCH]), verbose=0) for i in range(0, len(needed), PRED_BATCH)]
                PRED["EfficientNetB0 (diagnostic: Lambda loader as deployed)"] = dict(zip(needed, np.concatenate(probs_v)))
                del md
            except Exception as e:
                log(f"!! B0 deployed-loader diagnostic failed: {e}")
        if name == "EfficientNetB7":   # sensitivity: inputs darkened as in its training distribution
            probs = []
            for i in range(0, len(needed), PRED_BATCH):
                probs.append(m.predict(batch_arrays(needed[i:i + PRED_BATCH]) * 0.5, verbose=0))
            PRED["EfficientNetB7 (input x0.5 brightness)"] = dict(zip(needed, np.concatenate(probs)))
        del m
    except Exception as e:
        STATUS[name] = f"prediction failed: {e}"
        log(f"!! {name} prediction failed; continuing.\n{traceback.format_exc()}")
    keras.backend.clear_session(); gc.collect()

y_of = {p: CLASS_NAMES.index(labels_all[idx_of[p]]) for p in needed}

# 8.1 split verification by reproducing the published test accuracy
verify = []
for name in MODEL_ORDER:
    if name not in PRED:
        continue
    for order in SPLITS:
        te = SPLITS[order][NOTEBOOK_OF[name]]["test"]
        acc = float(np.mean([np.argmax(PRED[name][p]) == y_of[p] for p in te]))
        pub = PUBLISHED[name]
        verify.append(dict(model=name, ordering=order, fingerprint_ok=ORDERINGS[order]["fingerprint_ok"],
                           n_test=len(te), reproduced_acc=round(acc, 4), published_acc=pub["test_acc"],
                           correct=int(round(acc * len(te))), published_correct=int(round(pub["test_acc"] * pub["n_test"])),
                           match=abs(acc - pub["test_acc"]) <= 0.004 and len(te) == pub["n_test"], note=pub.get("note", "")))
verify_df = pd.DataFrame(verify)
verify_df.to_csv(OUT / "split_verification.csv", index=False)
# keep the ordering that reproduces the diaakotb numbers (most discriminative)
score = verify_df[verify_df.model.isin(["MobileNetV2", "ResNet50", "EfficientNetB5"])].groupby("ordering")["match"].sum() if len(verify_df) else pd.Series(dtype=float)
if len(score) and score.max() > score.get(ORDER, 0):
    ORDER = score.idxmax(); SETS = build_sets(ORDER, GROUP)
SPLIT_VERIFIED = bool(len(score) and score.get(ORDER, 0) == 3)
log(f"using ordering={ORDER}; split verified={SPLIT_VERIFIED}")
verify_df

# %%
rng = np.random.RandomState(SEED)
def metrics(name, paths):
    if not paths:
        return None
    y = np.array([y_of[p] for p in paths]); pr = np.array([np.argmax(PRED[name][p]) for p in paths])
    acc = accuracy_score(y, pr); f1 = f1_score(y, pr, average="macro", labels=range(8), zero_division=0)
    bs_acc, bs_f1 = [], []
    for _ in range(BOOTSTRAP):
        k = rng.randint(0, len(y), len(y))
        bs_acc.append(accuracy_score(y[k], pr[k])); bs_f1.append(f1_score(y[k], pr[k], average="macro", labels=range(8), zero_division=0))
    P, R, F, Sup = precision_recall_fscore_support(y, pr, labels=range(8), zero_division=0)
    return dict(n=len(y), accuracy=acc, acc_ci_low=np.percentile(bs_acc, 2.5), acc_ci_high=np.percentile(bs_acc, 97.5),
                macro_f1=f1, f1_ci_low=np.percentile(bs_f1, 2.5), f1_ci_high=np.percentile(bs_f1, 97.5),
                per_class={CLASS_NAMES[i]: dict(precision=P[i], recall=R[i], f1=F[i], support=int(Sup[i])) for i in range(8)},
                cm=confusion_matrix(y, pr, labels=range(8)))

QUAL, PERCLASS, CMS = [], [], {}
for (name, sname), paths in SETS.items():
    variants = [name] + [v for v in PRED if v.startswith(name + " (")]
    for variant in variants:
        if variant not in PRED:
            continue
        r = metrics(variant, paths)
        if r is None:
            continue
        QUAL.append(dict(model=variant, eval_set=sname, n_images=r["n"], accuracy=round(r["accuracy"], 4),
                         accuracy_ci95=f"{r['acc_ci_low']:.3f}-{r['acc_ci_high']:.3f}", macro_f1=round(r["macro_f1"], 4),
                         macro_f1_ci95=f"{r['f1_ci_low']:.3f}-{r['f1_ci_high']:.3f}",
                         indicative_only=r["n"] < 80, source="Kaggle-measured"))
        for c, d in r["per_class"].items():
            PERCLASS.append(dict(model=variant, eval_set=sname, cls=c, **{k: round(float(v), 4) for k, v in d.items()}))
        CMS[(variant, sname)] = r["cm"]
quality_df = pd.DataFrame(QUAL)
quality_df.to_csv(OUT / "model_quality.csv", index=False)
pd.DataFrame(PERCLASS).to_csv(OUT / "per_class_metrics.csv", index=False)
cm_rows = [dict(model=m, eval_set=s, true=CLASS_NAMES[i], **{CLASS_NAMES[j]: int(cm[i, j]) for j in range(8)}) for (m, s), cm in CMS.items() for i in range(8)]
pd.DataFrame(cm_rows).to_csv(OUT / "confusion_matrices.csv", index=False)
quality_df.pivot_table(index="model", columns="eval_set", values="accuracy")

# %% [markdown]
# ## 9. CPU benchmark (Kaggle-measured): latency, peak memory, loading time
#
# Each measurement runs in a **fresh Python process** with the GPU hidden and TensorFlow/OpenMP limited to `BENCH_THREADS`
# threads (default 1, identical to the deployed Lambda worker image). The process:
# 1. imports TensorFlow (RSS recorded), 2. loads the unified FP32 `.keras` model (**model loading time**),
# 3. runs the first inference (graph build), 4. `BENCH_WARMUP` warm-up runs, 5. `BENCH_RUNS` timed batch-size-1 runs on
# `BENCH_IMAGES` distinct real test images, both as a compiled `tf.function` forward pass (**forward latency**) and as
# `model.predict(x)` (the call the Lambda worker uses), 6. reports **peak RSS** (`VmHWM`, the process's high-water resident memory).
# This is repeated `BENCH_REPS` times; P50/P95 are computed over all timed runs.

# %%
BENCH_SCRIPT = OUT / "logs" / "bench_worker.py"
BENCH_SCRIPT.write_text(textwrap.dedent(r'''
    import os, sys, json, time, resource
    threads = int(sys.argv[3])
    os.environ["CUDA_VISIBLE_DEVICES"] = "-1"
    os.environ["OMP_NUM_THREADS"] = str(threads)
    os.environ["TF_NUM_INTRAOP_THREADS"] = str(threads)
    os.environ["TF_NUM_INTEROP_THREADS"] = str(threads)
    os.environ["TF_CPP_MIN_LOG_LEVEL"] = "2"
    def status_mb(key):
        for line in open("/proc/self/status"):
            if line.startswith(key):
                return int(line.split()[1]) / 1024
        return float("nan")
    def rss_mb():
        return status_mb("VmRSS")
    t0 = time.perf_counter()
    import numpy as np, tensorflow as tf, keras
    tf.config.threading.set_intra_op_parallelism_threads(threads)
    tf.config.threading.set_inter_op_parallelism_threads(threads)
    t_import = time.perf_counter() - t0; rss_import = rss_mb()
    model_path, images_npy, _, warmup, runs = sys.argv[1], sys.argv[2], sys.argv[3], int(sys.argv[4]), int(sys.argv[5])
    t1 = time.perf_counter()
    model = keras.models.load_model(model_path, compile=False)
    t_load = time.perf_counter() - t1; rss_loaded = rss_mb()
    X = np.load(images_npy)
    fwd_fn = tf.function(lambda x: model(x, training=False), input_signature=[tf.TensorSpec([1, 224, 224, 3], tf.float32)])
    t2 = time.perf_counter(); fwd_fn(tf.constant(X[:1])).numpy(); t_first = time.perf_counter() - t2
    t3 = time.perf_counter(); model.predict(X[:1], verbose=0); t_first_predict = time.perf_counter() - t3
    for i in range(warmup):
        fwd_fn(tf.constant(X[i % len(X)][None])).numpy(); model.predict(X[i % len(X)][None], verbose=0)
    fwd, pred = [], []
    for i in range(runs):
        x = X[i % len(X)][None]
        xt = tf.constant(x)
        s = time.perf_counter(); fwd_fn(xt).numpy(); fwd.append((time.perf_counter() - s) * 1000)
        s = time.perf_counter(); model.predict(x, verbose=0); pred.append((time.perf_counter() - s) * 1000)
    peak = status_mb("VmHWM")   # high-water RSS of this process
    print("BENCH_JSON=" + json.dumps(dict(import_s=t_import, load_s=t_load, first_call_s=t_first, first_predict_s=t_first_predict,
          rss_after_import_mb=rss_import, rss_after_load_mb=rss_loaded, peak_rss_mb=peak, fwd_ms=fwd, predict_ms=pred)))
'''))

bench_imgs = OUT / "logs" / "bench_images.npy"
bench_paths = SETS[("MobileNetV2", "own_test")][:BENCH_IMAGES] if ("MobileNetV2", "own_test") in SETS else paths_all[:BENCH_IMAGES]
np.save(bench_imgs, batch_arrays(bench_paths))

BENCH_RAW, BENCH = [], []
for name in MODEL_ORDER:
    fp32 = OUT / "fp32_models" / f"{name}.keras"
    if not fp32.exists():
        continue
    reps = []
    for rep in range(BENCH_REPS):
        try:
            r = subprocess.run([sys.executable, str(BENCH_SCRIPT), str(fp32), str(bench_imgs), str(BENCH_THREADS),
                                str(BENCH_WARMUP), str(BENCH_RUNS)], capture_output=True, text=True, timeout=3600)
            line = [l for l in r.stdout.splitlines() if l.startswith("BENCH_JSON=")]
            if not line:
                raise RuntimeError(r.stderr[-1500:])
            d = json.loads(line[0][len("BENCH_JSON="):]); d["rep"] = rep; reps.append(d)
            for k, v in enumerate(d["fwd_ms"]):
                BENCH_RAW.append(dict(model=name, rep=rep, run=k, forward_ms=v, predict_ms=d["predict_ms"][k]))
        except Exception as e:
            log(f"!! benchmark {name} rep {rep} failed: {e}")
    if not reps:
        STATUS[name] = STATUS.get(name, "ok") + "; benchmark failed"
        continue
    fwd = np.concatenate([r["fwd_ms"] for r in reps]); prd = np.concatenate([r["predict_ms"] for r in reps])
    BENCH.append(dict(model=name, threads=BENCH_THREADS, batch_size=1, timed_runs=len(fwd),
                      forward_p50_ms=round(float(np.percentile(fwd, 50)), 2), forward_p95_ms=round(float(np.percentile(fwd, 95)), 2),
                      forward_mean_ms=round(float(fwd.mean()), 2),
                      forward_p50_rep_spread_ms=round(float(np.ptp([np.percentile(r["fwd_ms"], 50) for r in reps])), 2),
                      predict_p50_ms=round(float(np.percentile(prd, 50)), 2), predict_p95_ms=round(float(np.percentile(prd, 95)), 2),
                      throughput_img_per_s=round(1000 / float(np.percentile(fwd, 50)), 2),
                      model_load_s=round(float(np.median([r["load_s"] for r in reps])), 3),
                      first_inference_s=round(float(np.median([r["first_call_s"] for r in reps])), 3),
                      tf_import_s=round(float(np.median([r["import_s"] for r in reps])), 3),
                      rss_after_import_mb=round(float(np.median([r["rss_after_import_mb"] for r in reps])), 1),
                      rss_after_load_mb=round(float(np.median([r["rss_after_load_mb"] for r in reps])), 1),
                      peak_rss_mb=round(float(np.max([r["peak_rss_mb"] for r in reps])), 1),
                      model_memory_mb=round(float(np.max([r["peak_rss_mb"] for r in reps]) - np.median([r["rss_after_import_mb"] for r in reps])), 1),
                      source="Kaggle-measured"))
    log(f"benchmark {name}: {BENCH[-1]}")
bench_df = pd.DataFrame(BENCH)
bench_df.to_csv(OUT / "cpu_benchmark.csv", index=False)
pd.DataFrame(BENCH_RAW).to_csv(OUT / "cpu_benchmark_raw.csv", index=False)
bench_df

# %% [markdown]
# ## 10. AWS-measured data and Estimated deployment cost
#
# **AWS-measured** (Member 2): the EfficientNetB0 baseline on Lambda. **Estimated**: the other models, derived from the
# AWS-measured baseline plus Kaggle-measured differences between models. Lambda gives one full vCPU at 1,769 MB and a
# proportional share below; the worker is single-threaded.
#
# * memory: Lambda peak ≈ AWS B0 peak (871 MB) − B0 model memory + model memory (TensorFlow runtime overhead is shared);
#   setting = max(1,024 MB, peak × 1.15 headroom) rounded up to 64 MB
# * CPU factor f(mem) = max(1, 1769 / mem)  (how much slower than one full core)
# * warm duration ≈ I/O overhead + Kaggle `predict` p50 × f(mem), where I/O overhead = AWS B0 warm p50 − B0 `predict` p50 × f(1024)
#   (S3 download and DynamoDB writes do not depend on the model)
# * cold start ≈ AWS platform init + AWS B0 model-load estimate × (model load + first inference ratio vs B0) × f(mem)/f(1024) + warm
# * GB-s per 1,000 = mem/1024 × (7/8 × warm + 1/8 × cold); cost = GB-s × 0.0000166667 + 1,000 × 0.0000002 USD
# * EC2 (always on): smallest of t3.medium / large / xlarge with RAM ≥ 2 × (TensorFlow + model memory); monthly price at 730 h
#
# These are estimates; only the baseline's numbers are measured on AWS.

# %%
aws_rows = [dict(memory_mb=k, **v, source="AWS-measured (Member 2, EfficientNetB0)") for k, v in AWS_MEASURED.items()]
aws_df = pd.DataFrame(aws_rows)
aws_df.to_csv(OUT / "aws_measured_baseline.csv", index=False)

cost_rows = []
if len(bench_df) and BASELINE in set(bench_df.model):
    b0 = bench_df.set_index("model").loc[BASELINE]
    ref = AWS_MEASURED[AWS_REF_MEMORY_MB]
    f = lambda mem: max(1.0, 1769.0 / mem)
    io_overhead = max(0.0, ref["warm_p50_ms"] - b0.predict_p50_ms * f(AWS_REF_MEMORY_MB))
    for _, r in bench_df.iterrows():
        peak = ref["peak_mb"] - b0.model_memory_mb + r.model_memory_mb
        mem = int(min(10240, max(AWS_REF_MEMORY_MB, int(np.ceil(peak * 1.15 / 64.0) * 64))))
        warm = io_overhead + r.predict_p50_ms * f(mem)
        ratio_load = (r.model_load_s + r.first_inference_s) / (b0.model_load_s + b0.first_inference_s)
        cold = ref["cold_init_ms"] + ref["model_load_est_ms"] * ratio_load * f(mem) / f(AWS_REF_MEMORY_MB) + warm
        gbs = mem / 1024 * ((1 - COLD_SHARE) * warm + COLD_SHARE * cold) / 1000 * 1000
        need_gib = 2 * (r.peak_rss_mb) / 1024
        ec2 = next((k for k, v in EC2_MONTHLY_USD.items() if float(re.search(r"(\d+) GiB", k).group(1)) >= need_gib), list(EC2_MONTHLY_USD)[-1])
        cost_rows.append(dict(model=r.model, est_lambda_peak_mb=round(peak), est_lambda_memory_mb=mem, est_warm_ms=round(warm, 1), est_cold_ms=round(cold, 0),
                              est_gb_s_per_1000=round(gbs, 1), est_cost_per_1000_usd=round(gbs * LAMBDA_GB_S_USD + 1000 * LAMBDA_REQ_USD, 4),
                              est_free_tier_predictions_per_month=int(400000 / (gbs / 1000)),
                              est_ec2_instance=ec2, est_ec2_monthly_usd=round(EC2_MONTHLY_USD[ec2], 2),
                              est_break_even_vs_ec2_per_month=int(EC2_MONTHLY_USD[ec2] / (gbs * LAMBDA_GB_S_USD / 1000 + LAMBDA_REQ_USD)),
                              io_overhead_ms=round(io_overhead, 1),
                              cost_source="Estimated" if r.model != BASELINE else "Estimated (reproduces the AWS-measured 0.0279 USD by construction)"))
cost_df = pd.DataFrame(cost_rows)
cost_df.to_csv(OUT / "estimated_deployment_cost.csv", index=False)
cost_df

# %% [markdown]
# ## 11. Final comparison table and Pareto analysis

# %%
def pick_quality(model, set_name):
    q = quality_df[(quality_df.model == model) & (quality_df.eval_set == set_name)]
    return q.iloc[0] if len(q) else None

final = []
for name in MODEL_ORDER:
    ins = inspection_df.set_index("model").loc[name]
    row = dict(model=name, role=ins.role, status=STATUS.get(name), params_m=round(ins.params_total / 1e6, 2) if pd.notna(ins.get("params_total")) else None,
               original_file_mb=ins.original_file_mb, fp32_file_mb=ins.get("fp32_keras_file_mb"))
    for s in ("own_test", "own_test_clean", "common_clean_4", "common_clean_5"):
        q = pick_quality(name, s)
        row[f"acc_{s}"] = q.accuracy if q is not None else None
        row[f"f1_{s}"] = q.macro_f1 if q is not None else None
        row[f"n_{s}"] = q.n_images if q is not None else None
    if len(bench_df) and name in set(bench_df.model):
        b = bench_df.set_index("model").loc[name]
        row.update(forward_p50_ms=b.forward_p50_ms, forward_p95_ms=b.forward_p95_ms, predict_p50_ms=b.predict_p50_ms,
                   peak_rss_mb=b.peak_rss_mb, model_memory_mb=b.model_memory_mb, model_load_s=b.model_load_s)
    if len(cost_df) and name in set(cost_df.model):
        c = cost_df.set_index("model").loc[name]
        row.update(est_cost_per_1000_usd=c.est_cost_per_1000_usd, est_lambda_memory_mb=c.est_lambda_memory_mb)
    final.append(row)
final_df = pd.DataFrame(final)

# primary quality metric for the trade-off: macro F1 on the largest leak-free set shared by the most models
PRIMARY = "common_clean_4" if final_df["n_common_clean_4"].fillna(0).max() >= 80 else "own_test_clean"
final_df["primary_quality_set"] = PRIMARY
final_df["primary_macro_f1"] = final_df[f"f1_{PRIMARY}"]
final_df["published_test_acc"] = final_df.model.map(lambda m: PUBLISHED[m]["test_acc"])
final_df["split_verified"] = SPLIT_VERIFIED
def pareto(df_, cols_max, cols_min):
    keep = []
    for i, r in df_.iterrows():
        dominated = False
        for j, o in df_.iterrows():
            if i == j or any(pd.isna(o[c]) or pd.isna(r[c]) for c in cols_max + cols_min):
                continue
            if all(o[c] >= r[c] for c in cols_max) and all(o[c] <= r[c] for c in cols_min) and \
               (any(o[c] > r[c] for c in cols_max) or any(o[c] < r[c] for c in cols_min)):
                dominated = True; break
        keep.append(not dominated)
    return keep
ok_rows = final_df.dropna(subset=["primary_macro_f1", "forward_p50_ms", "est_cost_per_1000_usd"]) if "est_cost_per_1000_usd" in final_df else final_df.iloc[0:0]
final_df["pareto_optimal"] = False
if len(ok_rows):
    final_df.loc[ok_rows.index, "pareto_optimal"] = pareto(ok_rows, ["primary_macro_f1"], ["forward_p50_ms", "est_cost_per_1000_usd", "model_memory_mb"])
final_df.to_csv(OUT / "model_comparison.csv", index=False)
final_df

# %% [markdown]
# ## 12. Figures (every figure states whether its inputs are measured or estimated)

# %%
C = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac"]
COLOR = dict(zip(MODEL_ORDER, C))
plt.rcParams.update({"axes.spines.top": False, "axes.spines.right": False, "axes.grid": True, "grid.color": "#e5e5e5", "font.size": 10})
def foot(fig, s):
    fig.text(0.01, 0.01, s, fontsize=7.5, color="#666666", ha="left", va="bottom")

def scatter(xcol, ycol, xlabel, ylabel, title, fname, note, logx=False):
    d = final_df.dropna(subset=[xcol, ycol])
    if not len(d):
        return
    fig, ax = plt.subplots(figsize=(7, 4.6))
    for _, r in d.iterrows():
        ax.scatter(r[xcol], r[ycol], s=60 + 6 * (r.params_m or 1), color=COLOR[r.model], edgecolor="white", linewidth=2, zorder=3)
        ax.annotate(f"{r.model}{' (baseline)' if r.model == BASELINE else ''}", (r[xcol], r[ycol]), xytext=(6, 4), textcoords="offset points", fontsize=8.5)
    if logx: ax.set_xscale("log")
    ax.set_xlabel(xlabel); ax.set_ylabel(ylabel); ax.set_title(title, fontweight="bold", fontsize=11)
    fig.subplots_adjust(bottom=0.22); foot(fig, note + " Marker area ~ parameters.")
    fig.savefig(OUT / "figures" / fname, dpi=160); plt.close(fig)

qlab = f"Macro F1 ({PRIMARY}, leak-free)"
scatter("forward_p50_ms", "primary_macro_f1", "CPU forward latency p50, ms (batch 1, %d thread)" % BENCH_THREADS, qlab,
        "Prediction quality vs inference latency", "accuracy_vs_latency.png",
        "Measured on Kaggle: quality on leak-free images; latency on CPU.", logx=True)
scatter("est_cost_per_1000_usd", "primary_macro_f1", "Estimated Lambda cost per 1,000 predictions, USD", qlab,
        "Prediction quality vs estimated cloud cost", "accuracy_vs_cost.png",
        "Mixed: quality Kaggle-measured; cost ESTIMATED from the AWS-measured baseline\nand Kaggle-measured model differences (1 cold start in 8).", logx=True)
scatter("fp32_file_mb", "peak_rss_mb", "Model file size, FP32 .keras (MB)", "Peak process memory, MB (incl. TensorFlow)",
        "Model size vs peak memory", "size_vs_memory.png", "Measured on Kaggle CPU, fresh process per run.")

# own test vs leak-free accuracy
d = quality_df[quality_df.model.isin(MODEL_ORDER) & quality_df.eval_set.isin(["own_test", "own_test_clean", PRIMARY])]
if len(d):
    fig, ax = plt.subplots(figsize=(8, 4.4))
    sets_ = ["own_test", "own_test_clean", PRIMARY] if PRIMARY != "own_test_clean" else ["own_test", "own_test_clean"]
    w = 0.8 / len(sets_)
    for k, s in enumerate(sets_):
        vals = [d[(d.model == m) & (d.eval_set == s)].accuracy.max() if len(d[(d.model == m) & (d.eval_set == s)]) else np.nan for m in MODEL_ORDER]
        ax.bar(np.arange(len(MODEL_ORDER)) + (k - (len(sets_) - 1) / 2) * w, vals, width=w * 0.92, color=C[k], label=s)
    ax.set_xticks(range(len(MODEL_ORDER)), MODEL_ORDER, fontsize=8.5); ax.set_ylim(min(0.5, float(np.nanmin(d.accuracy)) - 0.05), 1.02); ax.set_ylabel("Accuracy")
    ax.set_title("Published-style accuracy vs leak-free accuracy", fontweight="bold", fontsize=11); ax.legend(frameon=False, fontsize=8)
    fig.subplots_adjust(bottom=0.2); foot(fig, "Measured on Kaggle. own_test = notebook's split; clean = no near-duplicate in that model's train/val.")
    fig.savefig(OUT / "figures" / "leakage_effect.png", dpi=160); plt.close(fig)

# latency distribution
if BENCH_RAW:
    raw = pd.DataFrame(BENCH_RAW)
    fig, ax = plt.subplots(figsize=(8, 4.2))
    ms = [m for m in MODEL_ORDER if m in set(raw.model)]
    try:
        ax.boxplot([raw[raw.model == m].forward_ms for m in ms], tick_labels=ms, showfliers=False)
    except TypeError:
        ax.boxplot([raw[raw.model == m].forward_ms for m in ms], labels=ms, showfliers=False)
    ax.set_yscale("log"); ax.set_ylabel("Forward latency, ms (log)"); ax.set_title("CPU latency distribution, batch size 1", fontweight="bold", fontsize=11)
    fig.subplots_adjust(bottom=0.2); foot(fig, f"Measured on Kaggle CPU ({ENV['cpu']}), {BENCH_THREADS} thread, {BENCH_REPS}x{BENCH_RUNS} timed runs after {BENCH_WARMUP} warm-up.")
    fig.savefig(OUT / "figures" / "latency_distribution.png", dpi=160); plt.close(fig)

# confusion matrices on the primary set
cms = [(m, CMS.get((m, PRIMARY))) for m in MODEL_ORDER if (m, PRIMARY) in CMS]
if cms:
    fig, axes = plt.subplots(1, len(cms), figsize=(3.3 * len(cms), 3.6))
    axes = np.atleast_1d(axes)
    short = ["Anth", "BactC", "CutW", "DieB", "GallM", "Hlth", "PowM", "Sooty"]
    for ax, (m, cm) in zip(axes, cms):
        ax.imshow(cm, cmap="Blues"); ax.set_title(m, fontsize=9); ax.grid(False)
        ax.set_xticks(range(8), short, rotation=90, fontsize=6); ax.set_yticks(range(8), short, fontsize=6)
        for i in range(8):
            for j in range(8):
                if cm[i, j]:
                    ax.text(j, i, cm[i, j], ha="center", va="center", fontsize=6, color="white" if cm[i, j] > cm.max() / 2 else "black")
    fig.suptitle(f"Confusion matrices ({PRIMARY}); rows = true, columns = predicted", fontsize=10)
    fig.tight_layout(); fig.savefig(OUT / "figures" / "confusion_matrices.png", dpi=160); plt.close(fig)

# leakage audit histogram
if S is not None:
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.hist(nn_sim_same, bins=60, color=C[0], alpha=0.85, label="nearest same-class image")
    ax.hist(nn_sim_other, bins=60, color=C[1], alpha=0.6, label="nearest other-class image")
    ax.axvline(SIM_THR, color="#191919", lw=1); ax.text(SIM_THR, ax.get_ylim()[1] * 0.9, f" threshold {SIM_THR:.3f}", fontsize=8)
    ax.set_xlabel("Cosine similarity (ImageNet MobileNetV2 descriptor, 10 views)"); ax.set_ylabel("Images")
    ax.set_title("Near-duplicate audit: nearest-neighbour similarity", fontweight="bold", fontsize=11); ax.legend(frameon=False, fontsize=8)
    fig.subplots_adjust(bottom=0.2); foot(fig, "Measured on Kaggle. Images above the threshold are linked into one leaf group.")
    fig.savefig(OUT / "figures" / "leakage_audit.png", dpi=160); plt.close(fig)

# %% [markdown]
# ## 13. Automatic summary for the presentation

# %%
def fmt(v, nd=3):
    return "n/a" if v is None or (isinstance(v, float) and np.isnan(v)) else (f"{v:.{nd}f}" if isinstance(v, float) else str(v))

lines = [f"# Model comparison summary (auto-generated {ENV['run_utc']})", "",
         f"Environment: {ENV['cpu']}, {ENV['logical_cpus']} logical CPUs, {ENV['ram_gb']} GB RAM, TensorFlow {ENV['tensorflow']}, Keras {ENV['keras']}. "
         f"Benchmarks: CPU only, {BENCH_THREADS} thread, batch size 1, {BENCH_WARMUP} warm-up, {BENCH_REPS}x{BENCH_RUNS} timed runs.", "",
         "## Model status", ""]
lines += [f"- {m}: {STATUS.get(m)}" for m in MODEL_ORDER]
lines += ["", "## Split reconstruction and data leakage", "",
          f"- Split ordering used: `{ORDER}`; verified against published notebook results: **{SPLIT_VERIFIED}** (see split_verification.csv).",
          f"- Near-duplicate audit: {len(set(GROUP))} leaf groups among {len(paths_all)} images (MD5 {LINKS['md5_links']}, dHash {LINKS['dhash_links']}, embedding {LINKS['embedding_links']} links; threshold {fmt(SIM_THR)}).",
          f"- Primary leak-free comparison set: `{PRIMARY}`."]
_vm = verify_df[verify_df.ordering == ORDER].set_index("model") if len(verify_df) else pd.DataFrame()
for m in MODEL_ORDER:
    if m in _vm.index:
        v = _vm.loc[m]
        lines.append(f"- {m}: reproduced {fmt(v.reproduced_acc)} on n={v.n_test} vs published {fmt(v.published_acc)} on n={PUBLISHED[m]['n_test']} -> {'MATCH' if v.match else 'no match'}.")
if not SPLIT_VERIFIED:
    lines += ["- **WARNING: the original train/test split could not be reproduced** (the file order of the original Kaggle storage is not available on this mount). "
              "`own_test` may therefore contain images the model was trained on, so the accuracy / macro F1 below are UNVERIFIED (likely optimistic). "
              "For the presentation quote the published test accuracy (authors' own split) for quality, and use our numbers only to illustrate leakage. "
              "Size, latency, memory, loading time and Estimated cost do not depend on the split and remain valid."]
for m in MODEL_ORDER:
    a, c = pick_quality(m, "own_test"), pick_quality(m, "own_test_clean")
    if a is not None and c is not None:
        lines.append(f"- {m}: own test accuracy {fmt(a.accuracy)} (n={a.n_images}) vs leak-free {fmt(c.accuracy)} (n={c.n_images}).")
lines += ["", "## Comparison table (Kaggle-measured unless marked Estimated)", "",
          "| Model | Params (M) | FP32 file (MB) | Published acc (authors) | Macro F1 (" + PRIMARY + ")" + ("" if SPLIT_VERIFIED else " UNVERIFIED") + " | Acc (" + PRIMARY + ") | Forward p50 / p95 (ms) | Peak RSS (MB) | Load (s) | **Estimated** USD / 1,000 (Lambda) | Pareto |",
          "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
for _, r in final_df.iterrows():
    lines.append(f"| {r.model}{' (baseline)' if r.model == BASELINE else ''} | {fmt(r.params_m, 2)} | {fmt(r.fp32_file_mb, 1)} | {fmt(PUBLISHED[r.model]['test_acc'])}{'*' if PUBLISHED[r.model].get('note') else ''} | {fmt(r.primary_macro_f1)} | {fmt(r.get(f'acc_{PRIMARY}'))} | "
                 f"{fmt(r.get('forward_p50_ms'), 1)} / {fmt(r.get('forward_p95_ms'), 1)} | {fmt(r.get('peak_rss_mb'), 0)} | {fmt(r.get('model_load_s'), 2)} | "
                 f"{fmt(r.get('est_cost_per_1000_usd'), 4)} | {'yes' if r.pareto_optimal else ''} |")
lines += ["", "\\* EfficientNetB7's published accuracy was measured on augmented (darkened) test images.", "AWS-measured reference (EfficientNetB0 on Lambda, Member 2): 1,024 MB warm p50 270.5 ms, cold 11.4 s, 0.0279 USD per 1,000 predictions (1 cold in 8).", ""]
ok = final_df.dropna(subset=["primary_macro_f1"])
if len(ok):
    best = ok.sort_values(["primary_macro_f1", "forward_p50_ms"], ascending=[False, True]).iloc[0]
    lines += ["## Key findings", "",
              f"- Highest leak-free macro F1{'' if SPLIT_VERIFIED else ' (UNVERIFIED split)'}: **{best.model}** ({fmt(best.primary_macro_f1)}).",
              f"- Pareto-optimal (quality vs latency, estimated cost, memory): {', '.join(final_df[final_df.pareto_optimal].model) or 'n/a'}."]
    if "forward_p50_ms" in ok and ok.forward_p50_ms.notna().any():
        fast = ok.sort_values("forward_p50_ms").iloc[0]
        lines.append(f"- Fastest on CPU: **{fast.model}** ({fmt(fast.forward_p50_ms, 1)} ms p50).")
    b = final_df.set_index("model").loc[BASELINE] if BASELINE in set(final_df.model) else None
    if b is not None and pd.notna(b.get("forward_p50_ms")):
        for _, r in ok.iterrows():
            if r.model != BASELINE and pd.notna(r.get("forward_p50_ms")):
                lines.append(f"- {r.model} vs baseline: macro F1 {r.primary_macro_f1 - b.primary_macro_f1:+.3f}, latency x{r.forward_p50_ms / b.forward_p50_ms:.2f}, "
                             f"memory x{r.model_memory_mb / b.model_memory_mb:.2f}, estimated cost x{(r.est_cost_per_1000_usd or np.nan) / (b.est_cost_per_1000_usd or np.nan):.2f}.")
lines += ["", "## Limitations", "",
          "- Models come from different notebooks with different splits, epochs and heads; they are evaluated, not retrained.",
          "- Leak-free sets are small; see the 95 % bootstrap intervals in model_quality.csv. Sets with n < 80 are indicative only.",
          "- Near-duplicate grouping depends on a similarity threshold; leakage_sensitivity.csv shows the effect of 0.80-0.95.",
          "- EfficientNetB7 was trained on darkened images (brightness 0.4-0.6); its clean-input accuracy is the deployment-relevant number.",
          "- Kaggle CPU differs from Lambda CPU; Lambda latency and cost for non-baseline models are Estimated by ratio scaling.",
          "- EfficientNetB5/B7 run at 224x224 (as trained), below their native resolutions."]
(OUT / "summary.md").write_text("\n".join(lines))
print("\n".join(lines))

# %%
try:   # show the figures inline when running as a notebook
    from IPython.display import Image as IPImage, display
    for fig_path in sorted((OUT / "figures").glob("*.png")):
        print(fig_path.name); display(IPImage(filename=str(fig_path)))
except Exception:
    pass

# %%
zip_path = Path(str(OUT) + "_results.zip")
with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
    for p in OUT.rglob("*"):
        if p.is_file() and "fp32_models" not in p.parts and p.suffix != ".npy":
            z.write(p, p.relative_to(OUT.parent))
log(f"results zipped to {zip_path} ({zip_path.stat().st_size / 1e6:.1f} MB); FP32 models kept in {OUT / 'fp32_models'}")
