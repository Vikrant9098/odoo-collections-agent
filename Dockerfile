# Two images from one file. The agent image contains no Odoo code, the guard image no model code.

FROM python:3.13-slim AS base
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /srv
RUN useradd --system --no-create-home --uid 10001 app \
    && mkdir /srv/data && chown app /srv/data

FROM base AS agent
COPY requirements-agent.txt .
RUN pip install --no-cache-dir -r requirements-agent.txt
COPY agent ./agent
USER app
CMD ["python", "-m", "agent.worker"]

FROM base AS guard
COPY requirements-guard.txt .
RUN pip install --no-cache-dir -r requirements-guard.txt
COPY guard ./guard
COPY demo/data.json ./demo/data.json
COPY policy.yaml .
USER app
VOLUME /srv/data
EXPOSE 8080
HEALTHCHECK --interval=15s --timeout=3s --start-period=10s CMD \
    ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=2)"]
# One worker process on purpose: it is the only writer of the SQLite file.
CMD ["uvicorn", "guard.main:create_app", "--factory", "--host", "0.0.0.0", "--port", "8080", "--no-access-log"]
