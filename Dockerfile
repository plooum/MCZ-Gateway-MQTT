# Docker mode, see compose.yaml and the README ("Mode 2: Docker container").
FROM python:3.13-slim
WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && rm -rf /src \
    && useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin mcz-gateway
WORKDIR /
USER 10001
ENTRYPOINT ["mcz-gateway", "--config", "/etc/mcz-gateway/config.toml"]
CMD ["run"]
