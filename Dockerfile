# Dependabot bumps the digest within this Python version; for a new version, change deploy.yml's test job too.
FROM python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14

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
