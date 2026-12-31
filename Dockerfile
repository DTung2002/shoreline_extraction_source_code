FROM python:3.11-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    libgdal-dev \
    g++ \
    gcc \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY src/ ./src/
COPY scripts/ ./scripts/
COPY config/batch_cases_2026.csv ./config/batch_cases_2026.csv

# GDAL env for rasterio
ENV GDAL_CACHEMAX=256
ENV CPL_ZIP_ENCODING=UTF-8

# Pipeline output and DEM cache volumes
VOLUME ["/app/data/output", "/app/data/dem"]

ENTRYPOINT ["python", "-m", "src.pipeline.run_water_detection"]
