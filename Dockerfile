FROM python:3.11.18-alpine3.24@sha256:7fbad8e4652eae0186429a6f26cf5b23e27e8c6fd7ac4d0cfd7a6988cdeea1e1

RUN apk upgrade --no-cache

WORKDIR /app

COPY requirements.txt requirements.runtime.lock ./

RUN export PIP_ONLY_BINARY=:all: && python -m pip install --no-cache-dir --upgrade pip==26.3 setuptools==84.2.1 wheel==0.46.2 \
    && python -m pip install --no-cache-dir -r requirements.txt -r requirements.runtime.lock \
    && python -m pip check \
    && python -m pip uninstall --yes pip

RUN python -c "import importlib.util; assert importlib.util.find_spec('pip') is None"

COPY backend backend

COPY scripts scripts

COPY data data

RUN addgroup -g 10001 quality && adduser -D -u 10001 -G quality quality

USER quality

EXPOSE 8000

CMD ["uvicorn","backend.main:app","--host","0.0.0.0","--port","8000"]
