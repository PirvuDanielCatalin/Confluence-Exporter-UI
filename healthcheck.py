import json
import os
from urllib.parse import quote

import requests


def _read(url):
    response = requests.get(url, timeout=5)
    if response.status_code != 200:
        raise RuntimeError(f"Health endpoint returned HTTP {response.status_code}: {url}")
    return response.content


def main():
    exporter_endpoint = os.environ["EXPORTER_ENDPOINT"].rstrip("/")
    bucket = os.environ["S3_BUCKET"]
    if not exporter_endpoint or not bucket:
        raise ValueError("EXPORTER_ENDPOINT and S3_BUCKET must be non-empty")

    streamlit_health = _read("http://127.0.0.1:8501/_stcore/health")
    if streamlit_health.strip().lower() != b"ok":
        raise RuntimeError("Streamlit health endpoint did not return 'ok'")

    bucket_health = json.loads(
        _read(f"{exporter_endpoint}/get/bucket/{quote(bucket, safe='')}")
    )
    if bucket_health.get("ok") is not True:
        raise RuntimeError(
            f"Exporter API bucket check failed for {bucket!r}: "
            f"{bucket_health.get('detail', 'no detail returned')}"
        )

    local_archive = json.loads(
        _read(f"{exporter_endpoint}/get/local/root")
    )
    if local_archive.get("ok") is not True:
        raise RuntimeError(
            "Exporter API local archive check failed: "
            f"{local_archive.get('detail', 'no detail returned')}"
        )


if __name__ == "__main__":
    main()
