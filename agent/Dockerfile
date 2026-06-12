FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /agent
RUN pip install --no-cache-dir httpx==0.27.2
COPY agent/probe_agent.py /agent/probe_agent.py

CMD ["python", "/agent/probe_agent.py"]

