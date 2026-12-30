# Dependabot bumps the digest within this Python version; for a new version, change deploy.yml's test job too.
FROM python:3.12-slim@sha256:df5f432ededef71dda688441d1e57f631b2427541ac6cce5cf65da41745d3f76

# Logs stream straight to `docker logs` without buffering.
ENV PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN useradd bot
USER bot

# Socket-mode worker: connects out to Slack, no inbound port.
CMD ["python3", "slack_bot.py"]
