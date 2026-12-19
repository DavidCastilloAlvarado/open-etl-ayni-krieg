import argparse
import logging
import os
import signal
import sys
from pathlib import Path

import pandas as pd
import requests
import yaml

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


def extract_data(input_path: str) -> pd.DataFrame:
    """
    Extract data from source
    Args:
        input_path: Path to input CSV file

    Returns:
        DataFrame with extracted data
    """
    # Download CSV from URL

    url = input_path
    csv_path = "./data/SINADEF_DATOS_ABIERTOS.csv"

    # Create data directory if it doesn't exist
    os.makedirs("./data", exist_ok=True)
    headers = {
        "accept": "text/csv,application/octet-stream,*/*",
        "accept-language": "en-US,en;q=0.9",
        "user-agent": (
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/158.0.0.0 Safari/537.36"
        ),
    }
    response = requests.get(url, headers=headers, timeout=300)

    # Check response status
    if response.status_code != 200:
        message = f"Failed to download dataset: HTTP {response.status_code}"
        logging.error(message)
        raise RuntimeError(message)
    # Check content type - should be text/csv or application/octet-stream, not text/html
    if "text/html" in response.headers.get("Content-Type", ""):
        message = "Source returned HTML (Cloudflare challenge) instead of CSV"
        logging.error(message)
        raise RuntimeError(message)
    with open(csv_path, "wb") as f:
        f.write(response.content)
    logging.info(f"Downloaded successfully: {len(response.content) / 1024 / 1024:.2f} MB")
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


def run_etl(input_path: str = None, output_path: str = None):
    """
    Main ETL execution

    Args:
        input_path: Optional input path (overrides config)
        output_path: Optional output path (overrides config)
    """
    logging.info("Starting Sinadef Analysis ETL")
    # Load configuration
    config = load_config()

    # Use provided paths or default from config
    input_path = input_path or config["parameters"]["input_path"]
    output_path = output_path or config["parameters"]["output_path"]

    # ETL Process
    df_raw = extract_data(input_path)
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
        run_etl(input_path=args.input_path, output_path=args.output_path)
    finally:
        if args.timeout:
            signal.alarm(0)  # Disable alarm
