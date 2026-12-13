FROM python:3.15.2-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /code

# curl: scripts/demo_activity.sh run inside the compose network on the hosted demo (docs/deploy/RUNBOOK.md).
RUN apt-get update && apt-get install -y --no-install-recommends curl && rm -rf /var/lib/apt/lists/*

COPY requirements.txt constraints.txt ./
# --only-binary: if any package has no wheel for Python 3.15, fail here instead of building from source.
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.txt -c constraints.txt

COPY . .
