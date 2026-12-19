# sinadef-analysis

ETL pipeline for analyzing Peru death records from SINADEF (Sistema Informático Nacional de Defunciones). Downloads the latest dataset from MINSA (~688 MB, 1.6M+ rows, 2017–2026), categorizes homicides by weapon type using DuckDB SQL queries, and uploads results to Google Cloud Storage.

## Dashboard

📊 **[View Interactive Dashboard →](https://lookerstudio.google.com/reporting/60c8a004-b760-427d-a44f-a1d1990bad0d/page/5fQjF)**

The dashboard displays daily processed homicide data from this ETL pipeline, updated automatically.

> **Data note:** the current snapshot covers records from **2017-01-01 through 2026-12-17**. The 2026 totals are partial and are not directly comparable with full prior years.

![Homicide Trends](doc/homicidios_trends.png)

## Overview

**Data Source**: [MINSA - REUNIS: Defunciones Registradas](https://www.minsa.gob.pe/reunis/?op=1&niv=1&tbl=1)

![MINSA REUNIS - Defunciones Registradas](doc/reunis_defunciones.png)

**Pipeline**:
- **Extract**: Downloads the comma-separated CSV from MINSA's public Nextcloud DAV link using browser headers and browser session cookies. Cloud egress IPs are challenged by Cloudflare without these cookies. The URL is configured in `resources/config.yaml`; HTTP failures, HTML/Cloudflare responses, and timeouts fail fast with a clear error instead of continuing to an empty-file `FileNotFoundError`. Because the `__cf_bm` cookie is short-lived, the download retries once with any refreshed cookies returned by Cloudflare; if it still returns HTTP 403, recapture the browser cookies and `requesttoken`, then update them in `src/pipeline.py`.
- **Transform**: DuckDB SQL queries to clean and categorize homicides by:
  - Gunshot wounds (PAF / Proyectil de Arma de Fuego), including source variants such as `PAF`, `PERDIGON`, `ARMA E FUEGO`, and truncated `... POR PROYECTI`
  - Knife/stabbing (Arma blanca, punzocortante)
  - Blunt force (Contusión, contundente)
  - Organ failure/hemorrhage (Shock hipovolémico, hemorragia aguda)
- **Load**: Save locally and upload to GCS with automatic authentication

**Technologies**: Pandas, DuckDB, PyArrow, Google Cloud Storage, Requests

## Structure

```
sinadef-analysis/
├── src/                    # Python source code
│   ├── pipeline.py         # Main ETL logic (extract-transform-load)
│   ├── transforms.py       # DuckDB SQL queries for data transformation
│   └── utils.py            # GCS upload utility with authentication
├── resources/              # Configuration files
│   └── config.yaml         # ETL configuration (schedule, compute, paths)
├── notebooks/              # Exploratory analysis
│   └── explore_sinadef.ipynb  # Uses the same transforms as the pipeline
├── doc/                    # Generated documentation assets
│   ├── homicidios_trends.png
│   └── reunis_defunciones.png
├── tests/                  # Unit tests
│   └── test_pipeline.py
├── pyproject.toml          # Poetry dependencies
└── Dockerfile              # Multi-stage container with non-root user
```

## Local Development

### Install dependencies
```bash
poetry install
```

### Run ETL locally
```bash
poetry run poe run
```

### Run tests
```bash
poetry run poe test
```

### Lint code
```bash
poetry run poe ruff
```

### Explore the dataset in Jupyter

The notebook [`notebooks/explore_sinadef.ipynb`](notebooks/explore_sinadef.ipynb) loads the downloaded CSV, normalizes it to the pipeline's column contract, applies the same `select_and_clean_columns()` / `filter_and_agg_violent_deaths()` transforms, and generates the trend chart with `render_year_trend_and_change()`.

By default it reads `~/Downloads/SINADEF_DATOS_ABIERTOS.csv`. Point it at another file with `SINADEF_CSV_PATH`:

```bash
export SINADEF_CSV_PATH=/path/to/SINADEF_DATOS_ABIERTOS.csv
```

## Configuration

Edit `resources/config.yaml` to configure:
- **Schedule**: `"0 14 * * *"` - Daily at 14:00 UTC (9am UTC-5)
- **Compute**: 4 CPU, 16Gi memory, 1 hour timeout
- **Input**: MINSA public DAV CSV URL (`https://files.minsa.gob.pe/public.php/dav/files/RjeWiJt2wX3pMdG/SINADEF_DATOS_ABIERTOS.csv`)
- **Output**: GCS path with Jinja2 template - `gs://{{ GCP_BUCKET }}/data/homicidios_detallado.csv`
- **Retry**: 1 retry with 5-minute exponential backoff

**Environment Variables**:
- `GCP_BUCKET`: Target bucket name (rendered at pipeline compilation time)

## Deployment

Deploy via GitHub Actions:
1. Go to Actions tab in GitHub
2. Select "Deploy ETL to Vertex AI"
3. Click "Run workflow"
4. Select **`sinadef-analysis`** and environment (dev/prod)
5. Approve deployment (owner only)

**Prerequisites**:
- Set `GCP_BUCKET` repository variable in GitHub
- Ensure service account has `storage.admin` role
- Workload Identity configured for Vertex AI

**Output**: Results uploaded to `gs://{GCP_BUCKET}/data/homicidios_detallado.csv`
