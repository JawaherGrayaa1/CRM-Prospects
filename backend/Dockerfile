ARG PYTHON_IMAGE=python:3.12-slim
FROM ${PYTHON_IMAGE} AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy
RUN pip install --no-cache-dir uv
WORKDIR /app

FROM base AS deps
COPY pyproject.toml uv.lock* ./
RUN uv sync --no-dev --no-install-project --frozen

FROM base AS runtime
RUN useradd --create-home --uid 10001 app
COPY --from=deps /app/.venv /app/.venv
# Headless Chromium for the JavaScript-site fallback of the website reader
# (WP_CRAWLER_JS_RENDER). Build with --build-arg INSTALL_CHROMIUM=false for a smaller
# image (about 300 MB less); the reader then stays on plain HTTP.
ARG INSTALL_CHROMIUM=true
ENV PLAYWRIGHT_BROWSERS_PATH=/ms-playwright
# Playwright's bundled Node driver needs libatomic1 (and libstdc++) just to start, before
# `--with-deps` can install Chromium's own libraries; the slim image has no libatomic1.
RUN if [ "$INSTALL_CHROMIUM" = "true" ]; then \
      apt-get update \
      && apt-get install -y --no-install-recommends libatomic1 libstdc++6 \
      && /app/.venv/bin/python -m playwright install --with-deps --only-shell chromium \
      && rm -rf /var/lib/apt/lists/* && chmod -R a+rX /ms-playwright; \
    fi
COPY . .
# Download cache for the places loader (a named volume in Docker Compose).
RUN mkdir -p /app/data && chown app:app /app/data
ENV PATH="/app/.venv/bin:$PATH" WP_ENV=prod
USER app
EXPOSE 8000
# Same image runs the API (default), the worker and one-off commands (migrate, load-places).
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--proxy-headers"]
