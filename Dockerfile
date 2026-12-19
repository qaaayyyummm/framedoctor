FROM python:3.12-slim
WORKDIR /app
COPY pyproject.toml README.md LICENSE ./
COPY src ./src
RUN pip install --no-cache-dir . && useradd --create-home app
USER app
ENV OPENCV_LOG_LEVEL=ERROR
EXPOSE 9108
# `serve` listens on 127.0.0.1 by default; inside a container bind all interfaces:
#   docker run -p 9108:9108 framedoctor serve --host 0.0.0.0 lobby=rtsp://user:pass@camera/stream
ENTRYPOINT ["framedoctor"]
CMD ["--help"]
