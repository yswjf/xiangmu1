# 制造业智能质检与质量报告系统 —— 后端镜像
# 构建：docker build -t mfg-qc-api backend/ --build-arg INSTALL_ML=1
ARG IMAGE_PREFIX=
FROM ${IMAGE_PREFIX}python:3.12-slim AS builder

ARG INSTALL_ML=1
ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PIP_DEFAULT_TIMEOUT=120

WORKDIR /build
COPY requirements.txt requirements-ml.txt ./

# 说明：psycopg[binary] 自带 libpq，无需编译工具链；torch 走 CPU 专用源
RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip -i ${PIP_INDEX_URL} \
    && /opt/venv/bin/pip install -i ${PIP_INDEX_URL} -r requirements.txt \
    && if [ "$INSTALL_ML" = "1" ]; then /opt/venv/bin/pip install -r requirements-ml.txt; fi

FROM ${IMAGE_PREFIX}python:3.12-slim AS runtime

ENV PYTHONPATH=/app \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    HF_ENDPOINT=https://hf-mirror.com \
    HF_HOME=/models \
    SENTENCE_TRANSFORMERS_HOME=/models/st \
    HF_HUB_DISABLE_TELEMETRY=1 \
    APP_ENV=production \
    DATA_DIR=/data \
    UPLOAD_DIR=/data/uploads \
    MODELS_DIR=/models

RUN useradd -m -u 10001 appuser \
    && mkdir -p /app /data/uploads /models \
    && chown -R appuser:appuser /app /data /models

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY --chown=appuser:appuser app /app/app
COPY --chown=appuser:appuser scripts /app/scripts
COPY --chown=appuser:appuser migrations /app/migrations
COPY --chown=appuser:appuser alembic.ini /app/alembic.ini
COPY --chown=appuser:appuser tests /app/tests
COPY --chown=appuser:appuser pytest.ini /app/pytest.ini

ENV PATH=/opt/venv/bin:$PATH

USER appuser
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=5 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=4).status == 200 else 1)"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
