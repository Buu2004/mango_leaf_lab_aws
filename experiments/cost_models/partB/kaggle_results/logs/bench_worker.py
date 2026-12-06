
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
