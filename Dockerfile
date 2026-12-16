# Image with the command-line program; without arguments it runs the logger.
FROM python:3.15-slim AS build
WORKDIR /build
COPY pyproject.toml LICENSE ./
COPY src ./src
RUN pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.15-slim
LABEL org.opencontainers.image.source="https://github.com/krauspeter/pv-insight" \
      org.opencontainers.image.description="Data logger for Sungrow SH inverters" \
      org.opencontainers.image.licenses="MIT"
RUN --mount=from=build,source=/wheels,target=/wheels \
    pip install --no-cache-dir --no-index /wheels/*.whl
USER 10001
ENTRYPOINT ["pv-insight"]
CMD ["logger"]
