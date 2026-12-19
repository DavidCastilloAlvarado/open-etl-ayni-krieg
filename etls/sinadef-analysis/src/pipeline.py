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
        "accept": "application/json, text/plain, */*",
        "accept-language": "en-US,en;q=0.9",
        "priority": "u=1, i",
        "requesttoken": (
            "AOhgReqhzRj8gB440Wf9E2Ke/+n1AwpfJgz3yc2cWJY=:"
            "cccFJIHA/XutxHFyoBe3UCDUhYS9YU4bF1/OgrXMC9M="
        ),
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
        "x-requested-with": "XMLHttpRequest, XMLHttpRequest",
    }
    # Browser session cookies for the MINSA public share. Cloud egress IPs are
    # challenged by Cloudflare without them; the short-lived __cf_bm cookie is
    # refreshed from a 403 response below when necessary.
    cookies = {
        "__Host-nc_sameSiteCookielax": "true",
        "__Host-nc_sameSiteCookiestrict": "true",
        "ocys5xdczo5m": "1bbef239de69dba42a0c4cf479d331cd",
        "oc_sessionPassphrase": (
            "xKeCZNsv%2Bn0U4vjA1QFwsl6nTuIl2RDXQ9x5Nlx7I6PpIKzuGLYJkp0wSL37WQRz"
            "LZc2nUtW%2F6IYUmnF9VrBdkbYHFZd0zJRXc4DS3q7IWhBm7Ev3KEct2Jom0zlyY26"
        ),
        "__cf_bm": (
            "D0zSbb7RB8QNOJONpE4WHb8ovsFyCfNXXZRnefO1.4o-1797706138.8116055-"
            "1.0.1.1-Cxp3uvLu6WFx4gvqGZ2phi6bpFxJYgE7Fq5GIQ9936UKeixZM0D2YiNUBRZa"
            "Wkudba6KTYnVhQRjNZ8Cq0BRNpwpkc.pMCkqxC.XIq9FTimqI6_HeGZqpg0mKO4btmtO"
        ),
    }
    response = requests.get(url, headers=headers, cookies=cookies, timeout=300)
    if response.status_code == 403 and response.cookies:
        # Cloudflare rotates __cf_bm quickly and includes a fresh one even on a
        # 403. Retry once with the new cookies before failing the task.
        refreshed_cookies = {**cookies, **response.cookies.get_dict()}
        logging.warning("Dataset host returned HTTP 403; retrying with refreshed cookies")
        response = requests.get(url, headers=headers, cookies=refreshed_cookies, timeout=300)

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
