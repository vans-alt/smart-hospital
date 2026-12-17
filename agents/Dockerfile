FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1 KB_DIR=/srv/knowledge
WORKDIR /srv
COPY common/requirements.txt /tmp/requirements.txt
COPY agents/requirements.txt /tmp/agents-requirements.txt
RUN pip install -r /tmp/requirements.txt -r /tmp/agents-requirements.txt
COPY common /opt/common
RUN pip install --no-deps /opt/common && useradd --uid 10001 --no-create-home app
COPY data/knowledge /srv/knowledge
COPY agents/app /srv/app
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=3s CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/health')"
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
