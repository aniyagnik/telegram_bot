FROM python:3.12-slim

WORKDIR /app

# reportlab/matplotlib need a few system libs; keep this minimal.
RUN apt-get update && apt-get install -y --no-install-recommends \
    libfreetype6 libjpeg62-turbo \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

RUN mkdir -p /app/data /app/generated/invoices /app/generated/decks

ENV DATABASE_URL=sqlite:////app/data/kirana_store.db
ENV INVOICE_OUTPUT_DIR=/app/generated/invoices
ENV DECK_OUTPUT_DIR=/app/generated/decks

# Only used when WEBHOOK_URL is set (see src/bot/telegram_bot.py) — the bot
# falls back to polling automatically if it isn't, so this EXPOSE is a no-op
# in that mode. Most PaaS platforms override PORT at runtime; 8443 is just
# the container-local default so `docker run -p` works without extra config.
EXPOSE 8443

# Seed on first boot is idempotent (skips existing SKUs), safe to run every start.
CMD ["sh", "-c", "python -m src.db.seed && python -m src.bot.telegram_bot"]
