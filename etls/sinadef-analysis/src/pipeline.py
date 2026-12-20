import argparse
import logging
import os
import signal
import sys
from pathlib import Path

import pandas as pd
import requests
import yaml

from mtls_proxy import mtls_proxy_session
from transforms import (
    filter_and_agg_violent_deaths,
    render_year_trend_and_change,
    select_and_clean_columns,
)
from utils import upload_to_gcs


def load_config():
    """Load configuration from resources/config.yaml"""
    config_path = Path(__file__).parent.parent / "resources" / "config.yaml"
    with open(config_path) as f:
        return yaml.safe_load(f)


DATASET_HEADERS = {
    "accept": "text/csv,application/json,text/plain,*/*",
    "accept-language": "en-US,en;q=0.9",
    "sec-ch-ua": '"Chromium";v="158", "Not.A/Brand";v="24", "Brave";v="158"',
    "sec-ch-ua-mobile": "?0",
    "sec-ch-ua-platform": '"Linux"',
    "sec-fetch-dest": "empty",
    "sec-fetch-mode": "cors",
    "sec-fetch-site": "same-origin",
    "sec-gpc": "1",
    "user-agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
    ),
}


def _download_dataset(session: requests.Session, url: str, csv_path: str) -> int:
    """Stream the dataset from the source and return the number of bytes read."""
    with session.get(
        url,
        headers=DATASET_HEADERS,
        stream=True,
        timeout=(30, 300),
    ) as response:
        if response.status_code != 200:
            message = f"Failed to download dataset: HTTP {response.status_code}"
            logging.error(message)
            raise RuntimeError(message)
        # The source returns an HTML Cloudflare challenge instead of CSV when
        # it rejects the request.
        if "text/html" in response.headers.get("Content-Type", ""):
            message = "Source returned HTML (Cloudflare challenge) instead of CSV"
            logging.error(message)
            raise RuntimeError(message)

        downloaded_bytes = 0
        with open(csv_path, "wb") as f:
            for chunk in response.iter_content(chunk_size=1024 * 1024):
                if chunk:
                    f.write(chunk)
                    downloaded_bytes += len(chunk)
    return downloaded_bytes


def extract_data(
    input_path: str,
    proxy_url: str | None = None,
    proxy_ca_secret: str | None = None,
    proxy_cert_secret: str | None = None,
    proxy_key_secret: str | None = None,
) -> pd.DataFrame:
    """
    Extract data from source
    Args:
        input_path: Path to input CSV file
        proxy_url: Optional HTTPS mTLS forward proxy URL
        proxy_ca_secret: Secret Manager resource name for the proxy CA
        proxy_cert_secret: Secret Manager resource name for the client certificate
        proxy_key_secret: Secret Manager resource name for the client private key

    Returns:
        DataFrame with extracted data
    """
    url = input_path
    csv_path = "./data/SINADEF_DATOS_ABIERTOS.csv"

    # Create data directory if it doesn't exist
    os.makedirs("./data", exist_ok=True)

    if proxy_url:
        if not (proxy_ca_secret and proxy_cert_secret and proxy_key_secret):
            raise ValueError(
                "proxy_url requires proxy_ca_secret, proxy_cert_secret, and proxy_key_secret"
            )
        logging.info("Downloading through mTLS proxy: %s", proxy_url)
        with mtls_proxy_session(
            proxy_url,
            proxy_ca_secret,
            proxy_cert_secret,
            proxy_key_secret,
        ) as session:
            downloaded_bytes = _download_dataset(session, url, csv_path)
    else:
        with requests.Session() as session:
            downloaded_bytes = _download_dataset(session, url, csv_path)

    logging.info(f"Downloaded successfully: {downloaded_bytes / 1024 / 1024:.2f} MB")
    # Read the CSV
    df_raw = pd.read_csv(csv_path, sep=",", encoding="utf-8")
    return df_raw


def transform_data(df_raw: pd.DataFrame) -> pd.DataFrame:
    """
    Transform data using scikit-learn

    Args:
        df: Input DataFrame

    Returns:
        Transformed DataFrame
    """
    logging.info("Transforming data...")
    df = select_and_clean_columns(df_raw)
    df = filter_and_agg_violent_deaths(df)
    return df


def load_data(df: pd.DataFrame, output_path: str):
    """
    Load transformed data to destination
    Args:
        df: Transformed DataFrame
        output_path: Path to GCS location (gs://bucket/path/file.csv) or local path
    """
    # Save locally first
    local_path = "data/homicidios_detallado.csv"
    os.makedirs("data", exist_ok=True)
    df.to_csv(local_path, index=False)
    logging.info(f"Saved locally: {local_path}")

    # Upload to GCS if output_path is a GCS path
    if output_path.startswith("gs://"):
        upload_to_gcs(local_path, output_path)

    logging.info(f"ETL completed: {len(df)} rows processed")


def run_etl(
    input_path: str | None = None,
    output_path: str | None = None,
    proxy_url: str | None = None,
    proxy_ca_secret: str | None = None,
    proxy_cert_secret: str | None = None,
    proxy_key_secret: str | None = None,
):
    """
    Main ETL execution

    Args:
        input_path: Optional input path (overrides config)
        output_path: Optional output path (overrides config)
        proxy_url: Optional mTLS proxy URL (overrides config)
        proxy_ca_secret: Optional Secret Manager resource name (overrides config)
        proxy_cert_secret: Optional Secret Manager resource name (overrides config)
        proxy_key_secret: Optional Secret Manager resource name (overrides config)
    """
    logging.info("Starting Sinadef Analysis ETL")
    # Load configuration
    config = load_config()
    params = config["parameters"]

    # Use provided paths or default from config
    input_path = input_path or params["input_path"]
    output_path = output_path or params["output_path"]
    proxy_url = proxy_url or params.get("proxy_url")
    proxy_ca_secret = proxy_ca_secret or params.get("proxy_ca_secret")
    proxy_cert_secret = proxy_cert_secret or params.get("proxy_cert_secret")
    proxy_key_secret = proxy_key_secret or params.get("proxy_key_secret")

    # ETL Process
    df_raw = extract_data(
        input_path,
        proxy_url=proxy_url,
        proxy_ca_secret=proxy_ca_secret,
        proxy_cert_secret=proxy_cert_secret,
        proxy_key_secret=proxy_key_secret,
    )
    df = transform_data(df_raw)
    render_year_trend_and_change(df)
    load_data(df, output_path)
    logging.info("ETL completed successfully!")


if __name__ == "__main__":
    # Configure logging to stdout
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        handlers=[logging.StreamHandler(sys.stdout)],
    )

    # Parse command-line arguments
    parser = argparse.ArgumentParser(description="sinadef analysis pipeline")
    parser.add_argument("--input-path", type=str, help="Path to input data")
    parser.add_argument("--output-path", type=str, help="Path to output data")
    parser.add_argument("--proxy-url", type=str, help="HTTPS mTLS forward proxy URL")
    parser.add_argument(
        "--proxy-ca-secret",
        type=str,
        help="Secret Manager resource name for the proxy CA",
    )
    parser.add_argument(
        "--proxy-cert-secret",
        type=str,
        help="Secret Manager resource name for the client certificate",
    )
    parser.add_argument(
        "--proxy-key-secret",
        type=str,
        help="Secret Manager resource name for the client private key",
    )
    parser.add_argument("--timeout", type=int, help="Timeout in seconds")

    args = parser.parse_args()

    # Set timeout if provided
    if args.timeout:

        def timeout_handler(signum, frame):
            raise TimeoutError(f"ETL execution exceeded timeout of {args.timeout} seconds")

        signal.signal(signal.SIGALRM, timeout_handler)
        signal.alarm(args.timeout)
        logging.info(f"Timeout set to {args.timeout} seconds")

    try:
        # Run ETL with provided arguments
        run_etl(
            input_path=args.input_path,
            output_path=args.output_path,
            proxy_url=args.proxy_url,
            proxy_ca_secret=args.proxy_ca_secret,
            proxy_cert_secret=args.proxy_cert_secret,
            proxy_key_secret=args.proxy_key_secret,
        )
    finally:
        if args.timeout:
            signal.alarm(0)  # Disable alarm
