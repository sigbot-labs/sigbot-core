ARG PYTHON_IMAGE
FROM ${PYTHON_IMAGE}
ARG BUILD_PYPI_INDEX_URL=https://pypi.org/simple
WORKDIR /app
COPY deploy/mock-openai-api/source /app
RUN pip install --no-cache-dir --index-url "${BUILD_PYPI_INDEX_URL}" .
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MARKETPULSE_CONFIG_ROOT=/app/mock_openai_api/config
USER 65532:65532
EXPOSE 8080
CMD ["uvicorn", "mock_openai_api.main:app", "--host", "0.0.0.0", "--port", "8080"]
