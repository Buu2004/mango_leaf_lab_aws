ARG BASELINE_IMAGE
FROM ${BASELINE_IMAGE}
COPY native_handler.py ${LAMBDA_TASK_ROOT}/backend/worker/native_handler.py
CMD ["backend.worker.native_handler.handler"]
