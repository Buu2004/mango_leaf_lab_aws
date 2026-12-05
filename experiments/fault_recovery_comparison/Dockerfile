ARG BASELINE_IMAGE
FROM ${BASELINE_IMAGE}
COPY native_handler.py ${LAMBDA_TASK_ROOT}/backend/worker/native_handler.py
COPY worker.py ${LAMBDA_TASK_ROOT}/backend/worker/comparison.py
CMD ["backend.worker.comparison.handler"]
