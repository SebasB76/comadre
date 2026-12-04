# Comadre on Hermes Agent's official image: one container, one gateway, every state in /opt/data.
# The base is pinned by digest (the one Vinci ran on): a Hermes update reaches Comadre only when this line changes.
FROM nousresearch/hermes-agent:latest@sha256:9774f4f39a9bb8c2f68ce728ed5e99ddbad282163be56764afacf88ed952b784

USER root

# ffmpeg turns the summary's mp3 into a WhatsApp voice note (the bridge's /send-media).
RUN apt-get -o Acquire::Retries=3 update && \
    apt-get -o Acquire::Retries=3 install -y --no-install-recommends ffmpeg && \
    rm -rf /var/lib/apt/lists/*

# The WhatsApp bridge's Node deps: the image ships bridge.js without them, and /opt/hermes is read-only at runtime.
RUN cd /opt/hermes/scripts/whatsapp-bridge && \
    npm ci --no-audit --omit=dev --fetch-retries=5 && \
    npm cache clean --force

COPY . /opt/comadre
RUN python3 -m venv /tmp/uv && \
    /tmp/uv/bin/pip install --no-cache-dir --disable-pip-version-check uv && \
    cd /opt/comadre && \
    UV_PROJECT_ENVIRONMENT=/opt/comadre/.venv UV_PYTHON=/usr/local/bin/python3 UV_PYTHON_DOWNLOADS=never \
        /tmp/uv/bin/uv sync --frozen --no-dev --no-cache && \
    /tmp/uv/bin/uv pip install --no-cache --python /opt/hermes/.venv/bin/python edge-tts==7.3.1 && \
    rm -rf /tmp/uv && \
    chmod 0755 /opt/comadre/deploy/boot.sh /opt/comadre/deploy/healthcheck.sh && \
    install -m 0755 /opt/comadre/deploy/cont-init.sh /etc/cont-init.d/019-comadre && \
    install -m 0755 /opt/comadre/deploy/as-hermes.sh /usr/local/bin/comadre && \
    for service in comadre-reloj comadre-panel; do \
        cp -r /opt/comadre/deploy/s6/$service /etc/s6-overlay/s6-rc.d/$service && \
        touch /etc/s6-overlay/s6-rc.d/user/contents.d/$service; \
    done

ENV COMADRE_HERMES_ROOT=/opt/data \
    COMADRE_DATA=/opt/data/comadre \
    COMADRE_CONFIG=/opt/data/comadre/config.toml \
    COMADRE_SECRETS=/opt/data/comadre/secrets.env \
    HERMES_BIN=/opt/hermes/.venv/bin/hermes \
    GATEWAY_ALLOW_ALL_USERS=false \
    MALLOC_ARENA_MAX=2

# The leader's panel and the operator's /agente/ routes (deploy/s6/comadre-panel).
EXPOSE 8787

HEALTHCHECK --interval=60s --timeout=10s --start-period=5m --retries=3 CMD ["/opt/comadre/deploy/healthcheck.sh"]

CMD ["gateway", "run"]
