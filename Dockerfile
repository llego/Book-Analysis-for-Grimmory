FROM ghcr.io/astral-sh/uv:0.13.10 AS uv

FROM python:3.13-slim

ENV NLTK_DATA=/usr/local/share/nltk_data \
    PATH=/opt/venv/bin:$PATH

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN --mount=type=bind,from=uv,source=/uv,target=/bin/uv \
    --mount=type=cache,target=/root/.cache/uv \
    UV_PROJECT_ENVIRONMENT=/opt/venv UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    uv sync --frozen --no-dev --no-install-project

# Download linguistic resources before copying the source so code-only changes
# reuse this layer instead of fetching the corpora again.
RUN python -m nltk.downloader -d "$NLTK_DATA" \
      averaged_perceptron_tagger_eng wordnet punkt_tab

# Build the bundled definition seed from pinned public dictionaries. The raw
# dumps and builder script stay out of the final image; only the compressed seed
# and its metadata are shipped and imported into MariaDB at startup.
ARG SVWIKTIONARY_DATE=20261201
ARG FIWIKTIONARY_DATE=20261201
RUN --mount=type=bind,source=scripts/build_dictionaries.py,target=/tmp/build_dictionaries.py \
    python /tmp/build_dictionaries.py \
      --output /usr/local/share/dictionary/dictionary.jsonl.xz \
      --meta /usr/local/share/dictionary/dictionary-meta.json \
      --sv-date "$SVWIKTIONARY_DATE" \
      --fi-date "$FIWIKTIONARY_DATE" \
      --download-dir /tmp/dictionary-download \
    && rm -rf /tmp/dictionary-download
COPY docs/dictionaries.md /usr/local/share/dictionary/NOTICE

COPY analyzer/ ./analyzer/
COPY integrations/ ./integrations/
COPY storage/ ./storage/
COPY web/ ./web/
COPY migrations/ ./migrations/
COPY alembic.ini docker-entrypoint.sh ./
RUN useradd --uid 10001 --create-home --shell /usr/sbin/nologin app \
    && date -u '+%Y-%m-%d %H:%M UTC' > /app/build-timestamp \
    && chmod 0755 /app/docker-entrypoint.sh \
    && chmod 0644 /app/pyproject.toml /app/build-timestamp \
    && chown -R app:app /app

USER app

EXPOSE 8455
ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["python", "-m", "uvicorn", "web.server:app", "--host", "0.0.0.0", "--port", "8455"]
