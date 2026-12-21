FROM python:3.13-slim-bookworm@sha256:e7eb637a371cde6969075753238611dfda78dc9eeea4b5790708ebf4f1addee7
LABEL org.opencontainers.image.source="https://github.com/taylorcjensen/seasonarr" \
      org.opencontainers.image.licenses="MIT" \
      org.opencontainers.image.description="Calendar-driven management of tagged Radarr movies and Sonarr series"

ENV SEASONARR_CONFIG_DIR=/config PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 TZ=UTC
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir --disable-pip-version-check --only-binary=:all: --require-hashes -r requirements.txt \
    && mkdir /config && chown 1000:1000 /config
COPY LICENSE .
COPY seasonarr/ ./seasonarr/
USER 1000:1000
ENTRYPOINT ["python","-m","seasonarr"]
CMD ["serve"]
