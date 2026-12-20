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
- **Extract**: Downloads the comma-separated CSV from MINSA's public Nextcloud DAV link through a self-hosted mTLS forward proxy. The proxy URL is injected at pipeline compilation time from the `SINADEF_PROXY_URL` GitHub secret and is not stored in this repository. The proxy exits through a home WAN IP, so Cloudflare sees an accepted residential IP instead of a GCP egress IP. The client CA, client certificate, and client private key are fetched from Google Secret Manager at runtime and used only for the proxy TLS connection; the CSV is streamed directly through the proxy. HTTP failures, HTML/Cloudflare challenges, and timeouts fail fast with a clear error. Certificate material is never stored in the repository.
- **Transform**: DuckDB SQL queries to clean and categorize homicides by:
  - Gunshot wounds (PAF / Proyectil de Arma de Fuego), including source variants such as `PAF`, `PERDIGON`, `ARMA E FUEGO`, and truncated `... POR PROYECTI`
  - Knife/stabbing (Arma blanca, punzocortante)
  - Blunt force (Contusión, contundente)
  - Organ failure/hemorrhage (Shock hipovolémico, hemorragia aguda)
- **Load**: Save locally and upload to GCS with automatic authentication

**Technologies**: Pandas, DuckDB, PyArrow, Google Cloud Storage, Google Secret Manager, Requests (mTLS)

## Structure

```
sinadef-analysis/
├── src/                    # Python source code
│   ├── pipeline.py         # Main ETL logic (extract-transform-load)
│   ├── mtls_proxy.py       # mTLS custom requests adapter and Secret Manager credential loading
│   ├── transforms.py       # DuckDB SQL queries for data transformation
│   └── utils.py            # GCS and Secret Manager utilities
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
- **Schedule**: `"0 14 * * 3"` - Every Wednesday at 14:00 UTC (9am UTC-5)
- **Compute**: 4 CPU, 16Gi memory, 1 hour timeout
- **Input**: MINSA public DAV CSV URL (`https://files.minsa.gob.pe/public.php/dav/files/RjeWiJt2wX3pMdG/SINADEF_DATOS_ABIERTOS.csv`)
- **Output**: GCS path with Jinja2 template - `gs://{{ GCP_BUCKET }}/data/homicidios_detallado.csv`
- **Proxy**: mTLS forward proxy URL injected from `SINADEF_PROXY_URL`, plus Secret Manager resource names for the CA, client certificate, and client key
- **Retry**: 1 retry with 5-minute exponential backoff

**Environment Variables**:
- `GCP_BUCKET`: Target bucket name (rendered at pipeline compilation time)
- `GCP_PROJECT_ID`: GCP project ID used to render the Secret Manager resource names at pipeline compilation time
- `SINADEF_PROXY_URL`: mTLS forward proxy URL (required for `sinadef-analysis`, rendered at pipeline compilation time, and provided through a GitHub secret)

## Proxy URL secret

The proxy hostname is intentionally not committed to the repository. In
`resources/config.yaml`, `proxy_url` is a Jinja2 placeholder:

```yaml
proxy_url: "{{ SINADEF_PROXY_URL }}"
```

The deploy workflow injects the value from the GitHub secret
`SINADEF_PROXY_URL` into the deployment environment before compiling the
pipeline. The compiled Vertex AI pipeline receives the actual URL, but the
repository only contains the variable name. For local deployments, export
`SINADEF_PROXY_URL` in your shell or `.env` file using the proxy's HTTPS URL;
never commit its value.

## mTLS proxy credentials

The proxy requires three files from the proxy deployment: `ca.crt`, `cloud.crt`,
and `cloud.key`. Store them as the latest versions of three Secret Manager
secrets with these exact IDs:

- `peru-proxy-ca`
- `peru-proxy-client-cert`
- `peru-proxy-client-key`

The `peru-proxy-*` IDs are shared names and can be reused by other services;
do not use SINADEF-specific secret names. The IDs must match the resource names
in `resources/config.yaml`.

Secret Manager names cannot be renamed. If you previously created
`sinadef-proxy-*` secrets, create the `peru-proxy-*` secrets below and grant
IAM on the new secrets; the old ones are not read by this pipeline. Delete the
old copies after the new setup is verified:

```bash
export GCP_PROJECT_ID="your-project-id"
export GCP_SERVICE_ACCOUNT="your-vertex-service-account@your-project.iam.gserviceaccount.com"
PROXY_CERTS=/path/to/home-vpn-ip-auto-rotation/proxy/certs

gcloud secrets create peru-proxy-ca \
  --data-file="${PROXY_CERTS}/ca/ca.crt" \
  --replication-policy=automatic
gcloud secrets create peru-proxy-client-cert \
  --data-file="${PROXY_CERTS}/clients/cloud.crt" \
  --replication-policy=automatic
gcloud secrets create peru-proxy-client-key \
  --data-file="${PROXY_CERTS}/clients/cloud.key" \
  --replication-policy=automatic

for secret in peru-proxy-ca peru-proxy-client-cert peru-proxy-client-key; do
  gcloud secrets add-iam-policy-binding "${secret}" \
    --member="serviceAccount:${GCP_SERVICE_ACCOUNT}" \
    --role="roles/secretmanager.secretAccessor"
done
```

If the secrets already exist, upload new versions with `gcloud secrets versions
add <secret-name> --data-file=<path>`. The pipeline always reads the `latest`
version, so certificate rotation does not require a code change. The secret
names are configured in `resources/config.yaml`; update that file if you use
different names.

If the earlier `sinadef-proxy-*` secrets are still present, remove them after
the new secrets are verified:

```bash
gcloud secrets delete sinadef-proxy-ca --quiet
gcloud secrets delete sinadef-proxy-client-cert --quiet
gcloud secrets delete sinadef-proxy-client-key --quiet
```

## Deployment

Deploy via GitHub Actions:
1. Go to Actions tab in GitHub
2. Select "Deploy ETL to Vertex AI"
3. Click "Run workflow"
4. Select **`sinadef-analysis`** and environment (dev/prod)
5. Approve deployment (owner only)

This workflow builds and pushes the new image, submits a new Vertex AI pipeline
job, and recreates the schedule. No separate manual Vertex AI job update is
required. The new image and schedule take effect for subsequent runs after the
workflow completes.

**Prerequisites**:
- Set `GCP_BUCKET` repository variable in GitHub
- Set `GCP_PROJECT_ID` in the deployment environment
- Set the `SINADEF_PROXY_URL` GitHub secret (repository or deployment environment secret) to the mTLS forward proxy URL
- Create the three `peru-proxy-*` proxy secrets and grant the Vertex service account
  `roles/secretmanager.secretAccessor`
- Ensure service account has `storage.admin` role
- Workload Identity configured for Vertex AI

**Output**: Results uploaded to `gs://{GCP_BUCKET}/data/homicidios_detallado.csv`
