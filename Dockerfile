# Container image for the Automated API Testing Framework.
#
# The packages come from the same environment.yml that ./run.sh uses. They are
# installed with micromamba, a small Conda-compatible installer, so the Conda and
# Docker setups always run the same package versions. Build and start the image
# through Docker Compose (see compose.yaml and "Run with Docker" in README.md):
#
#   docker compose up --build
FROM mambaorg/micromamba:2.9.0-debian13-slim

# Build as root, so the installed packages and code are read-only for the
# unprivileged user that runs the app (see USER at the end).
USER root

# 1. Dependencies. This slow layer is reused until environment.yml changes.
#    Nothing is installed at run time, so the whole download cache is removed.
COPY environment.yml /tmp/environment.yml
RUN micromamba install --yes --name base --file /tmp/environment.yml \
    && micromamba clean --all --force-pkgs-dirs --yes \
    && rm /tmp/environment.yml

# Use the environment's Python directly; no Conda activation step is needed.
# Inside the container the app listens on every interface so Docker can forward
# the published port to it (compose.yaml publishes that port on the host's
# 127.0.0.1 only). The database and reports go to the /data volume.
ENV PATH=/opt/conda/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    APITF_HOST=0.0.0.0 \
    APITF_ALLOW_NON_LOCAL_BIND=true \
    APITF_DATABASE_URL=sqlite:////data/apitf.sqlite3 \
    APITF_REPORTS_DIR=/data/reports

# 2. Application code, copied last because it changes most often.
WORKDIR /app
COPY pyproject.toml ./
COPY app ./app
COPY test_data ./test_data
COPY tests ./tests
COPY docker/entrypoint.sh ./docker/entrypoint.sh
# A Windows checkout can turn the script's LF line endings into CRLF, which a
# Linux shell cannot run: normalize them and make sure the script is executable.
RUN sed -i 's/\r$//' docker/entrypoint.sh \
    && chmod 0755 docker/entrypoint.sh \
    && install -d -o "$MAMBA_USER" -g "$MAMBA_USER" /data

# 3. Run as the base image's unprivileged user (mambauser), which can write only
#    to /data. A numeric id lets tools such as Kubernetes verify it is not root.
USER $MAMBA_USER_ID:$MAMBA_USER_GID
EXPOSE 5050
# The server shuts down cleanly on SIGINT (the Ctrl+C signal); Docker sends it on stop.
STOPSIGNAL SIGINT
HEALTHCHECK --interval=10s --timeout=5s --start-period=30s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request as u; u.build_opener(u.ProxyHandler({})).open('http://127.0.0.1:%s/api/v1/health' % os.environ.get('APITF_PORT', '5050'), timeout=4)"]
ENTRYPOINT ["/app/docker/entrypoint.sh"]
CMD ["start"]
