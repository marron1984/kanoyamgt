# 鹿のや ダイレクトプライシング
# どのコンテナ対応ホスティング（Render / Railway / Fly.io / Cloud Run など）でも
# そのまま動くようにしてある。待ち受けポートは環境変数 PORT に従う。

FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PORT=8000

WORKDIR /app

# 依存だけ先に入れて、コード変更のたびに再インストールが走らないようにする
COPY pyproject.toml README.md ./
COPY src ./src
# editable で入れているのは意図的。config/ と data/ を
# リポジトリのレイアウトのまま参照させるため（config.py の _project_root() 参照）。
RUN pip install --no-cache-dir -e ".[postgres]"

COPY config ./config
COPY data ./data

# root で動かさない
RUN useradd --create-home --uid 10001 kanoya \
    && mkdir -p /app/exports \
    && chown -R kanoya:kanoya /app
USER kanoya

EXPOSE 8000

HEALTHCHECK --interval=60s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os,sys,urllib.request; url='http://127.0.0.1:'+os.environ.get('PORT','8000')+'/api/health'; sys.exit(0 if urllib.request.urlopen(url).getcode()==200 else 1)"

CMD ["sh", "-c", "uvicorn kanoyamgt.api.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
