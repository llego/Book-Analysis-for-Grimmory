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

# wordfreq ships reference lists for more than 40 languages. The word-rarity
# metric supports English, Swedish, and Finnish, whose large lists are the only
# data files needed at runtime. Removing the others keeps this layer small.
RUN python -c "from pathlib import Path; import wordfreq; data = Path(wordfreq.__file__).parent / 'data'; keep = {'large_en.msgpack.gz', 'large_sv.msgpack.gz', 'large_fi.msgpack.gz'}; [path.unlink() for path in data.iterdir() if path.is_file() and path.name not in keep]"

# Download linguistic resources before copying the source so code-only changes
# reuse this layer instead of fetching the corpora again.
RUN python -m nltk.downloader -d "$NLTK_DATA" \
      averaged_perceptron_tagger_eng punkt_tab

# Fetch the pinned Open English WordNet 2025+ WNDB archive used for English
# lemmatization and definitions. The checksum is from NLTK's data index.
ARG OEWN_URL=https://raw.githubusercontent.com/nltk/nltk_data/gh-pages/packages/corpora/english_wordnet.zip
ARG OEWN_SHA256=d5441a8972de29d18559068eb2c1004af864b1921adb5cb0958f7b9e4dacc802
RUN mkdir -p "$NLTK_DATA/corpora" \
    && OEWN_URL="$OEWN_URL" OEWN_SHA256="$OEWN_SHA256" python -c "import hashlib, io, os, urllib.request, zipfile; url=os.environ['OEWN_URL']; expected=os.environ['OEWN_SHA256']; data=urllib.request.urlopen(url, timeout=300).read(); assert hashlib.sha256(data).hexdigest() == expected, 'Open English WordNet checksum mismatch'; zipfile.ZipFile(io.BytesIO(data)).extractall(os.path.join(os.environ['NLTK_DATA'], 'corpora'))"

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
COPY docs/word-rarity.md /usr/local/share/wordfreq/NOTICE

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
