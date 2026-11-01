FROM python:3.11-slim

WORKDIR /app

# Install system utilities (ping, traceroute) for physical probe capabilities
RUN apt-get update && apt-get install -y --no-install-recommends \
    iputils-ping \
    traceroute \
    curl \
    && rm -rf /var/lib/apt/lists/*

# Install python dependencies
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Create non-root user
RUN useradd -u 1000 -m appuser && \
    mkdir -p /app/logs && \
    chown -R appuser:appuser /app

# Copy application files
COPY --chown=appuser:appuser backend/ ./backend/
COPY --chown=appuser:appuser frontend/ ./frontend/
COPY --chown=appuser:appuser docs/ ./docs/
COPY --chown=appuser:appuser samples/ ./samples/
COPY --chown=appuser:appuser demo.py benchmark.py external_agent.py organizer_colab_generator.py ./

USER appuser

EXPOSE 8000

ENV PYTHONUNBUFFERED=1

HEALTHCHECK --interval=30s --timeout=5s --start-period=5s --retries=3 \
    CMD python -c "import urllib.request; urllib.request.urlopen('http://localhost:8000/api/protocol')" || exit 1

CMD ["uvicorn", "backend.main:app", "--host", "0.0.0.0", "--port", "8000"]
