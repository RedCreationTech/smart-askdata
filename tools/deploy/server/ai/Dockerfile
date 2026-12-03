# AI Plane 镜像。构建上下文: 部署目录下的 ai/ (src/ 是 services/ai 的源码)
# 基础镜像由 bin/regpull.py 预先载入 (老版本 Docker 拉不了新镜像); 依赖从清华 PyPI 镜像安装。
FROM python:3.11-slim-bullseye

ARG PIP_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
ENV PIP_INDEX_URL=${PIP_INDEX_URL} \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /srv
# 先装依赖 (只在 pyproject.toml 变化时重装), 再放代码
COPY src/pyproject.toml ./
RUN python -c "import tomllib; print('\n'.join(tomllib.load(open('pyproject.toml','rb'))['project']['dependencies']))" > /tmp/requirements.txt \
 && pip install --prefer-binary -r /tmp/requirements.txt
# 与镜像内 DuckDB 版本一起固化，避免首次跨源请求在线下载扩展导致超时或离线不可用。
RUN python -c "import duckdb; c=duckdb.connect(); [c.execute('INSTALL ' + e) for e in ('postgres_scanner', 'mysql_scanner')]; [c.execute('LOAD ' + e) for e in ('postgres_scanner', 'mysql_scanner')]"
COPY src/askdata ./askdata
RUN pip install --no-deps .

EXPOSE 8100
CMD ["uvicorn", "askdata.app:app", "--host", "0.0.0.0", "--port", "8100"]
