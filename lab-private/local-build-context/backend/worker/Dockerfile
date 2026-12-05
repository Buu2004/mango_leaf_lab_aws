
FROM public.ecr.aws/lambda/python:3.14

ENV TF_CPP_MIN_LOG_LEVEL=2
ENV OMP_NUM_THREADS=1
ENV TF_NUM_INTEROP_THREADS=1
ENV TF_NUM_INTRAOP_THREADS=1

RUN dnf install -y libgomp && dnf clean all

COPY backend/worker/requirements.txt /tmp/requirements.txt

RUN python -m pip install --no-cache-dir -r /tmp/requirements.txt

COPY ml/model.py ${LAMBDA_TASK_ROOT}/ml/model.py
COPY backend/worker/inference.py ${LAMBDA_TASK_ROOT}/backend/worker/inference.py
COPY backend/worker/handler.py ${LAMBDA_TASK_ROOT}/backend/worker/handler.py

CMD ["backend.worker.handler.handler"]
