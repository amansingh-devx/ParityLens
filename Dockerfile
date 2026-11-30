# ParityLens: one image with GnuCOBOL 3.2 (built from GNU source, to match the version the
# sample's reference output was produced with), Python 3.11 and the built frontend.

FROM node:22-slim AS web
WORKDIR /web
COPY frontend/package*.json ./
RUN npm install
COPY frontend/ ./
RUN npm run build

FROM python:3.11-slim AS app
RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential libgmp-dev libncurses-dev curl xz-utils make \
    && curl -fsSL https://ftp.gnu.org/gnu/gnucobol/gnucobol-3.2.tar.xz | tar xJ -C /tmp \
    && cd /tmp/gnucobol-3.2 && ./configure --without-db --without-json --prefix=/usr/local \
    && make -j"$(nproc)" && make install && ldconfig \
    && cd / && rm -rf /tmp/gnucobol-3.2 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt
COPY . .
COPY --from=web /web/dist frontend/dist

# run as an unprivileged user; generated code executes as this user too
RUN useradd -m paritylens && mkdir -p /app/.work && chown -R paritylens /app
USER paritylens
ENV PARITYLENS_WORK_DIR=/app/.work
EXPOSE 8000
WORKDIR /app/backend
# Render (and similar hosts) pass the port in $PORT; default 8000 locally.
CMD ["sh", "-c", "python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000}"]
