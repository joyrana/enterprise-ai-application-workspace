# The API, the run worker, migrations and maintenance commands: one image, different commands.
#   docker build -f deploy/docker/api.Dockerfile -t workspace-api .
FROM ghcr.io/astral-sh/uv:0.9-python3.12-bookworm-slim@sha256:e5b65587bce7de595f299855d7385fe7fca39b8a74baa261ba1b7147afa78e58 AS build
WORKDIR /src
ENV UV_LINK_MODE=copy UV_COMPILE_BYTECODE=1 UV_PYTHON_DOWNLOADS=never UV_PROJECT_ENVIRONMENT=/opt/workspace
COPY pyproject.toml uv.lock ./
COPY packages packages
COPY skills skills
COPY evals evals
COPY services services
RUN uv sync --locked --no-dev --no-editable --package workspace-api

FROM python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
RUN groupadd --gid 10001 workspace && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin workspace
COPY --from=build /opt/workspace /opt/workspace
COPY services/api/alembic.ini /app/alembic.ini
COPY services/api/alembic /app/alembic
WORKDIR /app
ENV PATH=/opt/workspace/bin:$PATH PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
USER 10001:10001
EXPOSE 8000
# The access log is the application's own (structured, without query strings), so uvicorn's is off.
CMD ["uvicorn", "workspace_api.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--no-server-header", "--timeout-graceful-shutdown", "30"]
