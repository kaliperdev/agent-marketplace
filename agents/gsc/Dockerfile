# The Google Search Console agent service. Built from agents/ so the shared kit is included:
#   docker build -f agents/gsc/Dockerfile -t kaliper/agent-gsc:1.0.0 agents
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.21 /uv /usr/local/bin/uv
WORKDIR /app
COPY kit /kit
COPY gsc/pyproject.toml gsc/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY gsc/gsc_agent ./gsc_agent
RUN uv sync --frozen --no-dev
ENV PYTHONUNBUFFERED=1
EXPOSE 8080
# The environment was built above; running it directly skips a re-sync on every start.
CMD ["/app/.venv/bin/python", "-m", "gsc_agent.server"]
