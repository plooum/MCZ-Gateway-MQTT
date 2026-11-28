# docker build -t mcz-gateway .
# docker run -d --name mcz-gateway --restart unless-stopped --network host \
#   -v /path/to/config.toml:/etc/mcz-gateway/config.toml:ro mcz-gateway
# The host must be connected to the stove's Wi-Fi (scripts/setup-stove-wifi.sh).
FROM python:3.13-slim
WORKDIR /src
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . && rm -rf /src
USER nobody
ENTRYPOINT ["mcz-gateway", "--config", "/etc/mcz-gateway/config.toml"]
CMD ["run"]
