# The public demo: the whole dashboard in one container, in demo mode.
#
# Stage 1 builds the React app; stage 2 runs FastAPI, which serves the
# built pages as well as /api (SERVE_FRONTEND). DEMO_MODE is baked in, so
# this image only ever talks to the built-in fake Canvas: it has no Canvas
# credentials and needs none. Used by render.yaml; works on any Docker host:
#
#   docker build -t cetl-dashboard-demo .
#   docker run -p 8000:8000 cetl-dashboard-demo     # then open http://localhost:8000
#
# This is not how the campus server runs (that's IIS + a Windows service,
# see DEPLOYMENT.md).

FROM node:22-slim AS frontend
WORKDIR /app/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=shared \
    DEMO_MODE=1 \
    SERVE_FRONTEND=1
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY api/ api/
COPY shared/ shared/
COPY tools/ tools/
COPY --from=frontend /app/frontend/dist frontend/dist
RUN useradd --create-home demo && chown -R demo /app
USER demo
EXPOSE 8000
# Render (and most hosts) pass the port in $PORT.
CMD ["sh", "-c", "exec uvicorn api.main:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
