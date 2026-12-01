import os
from datetime import datetime
from urllib.parse import quote

import requests
from dotenv import load_dotenv

load_dotenv()

EXPORTER_ENDPOINT = os.environ["EXPORTER_ENDPOINT"].rstrip("/")
S3_BUCKET = os.environ["S3_BUCKET"]
LOCAL_DIRECTORY_PATH = os.environ.get("LOCAL_DIRECTORY", "root")

_session = requests.Session()
_REQUEST_TIMEOUT = 120
_EXPORT_TIMEOUT = 600


def _get_json(path, params=None):
    response = _session.get(
        f"{EXPORTER_ENDPOINT}{path}",
        params=params,
        timeout=_REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def check_confluence():
    return _get_json("/health/confluence")


def check_s3():
    return _get_json("/health/s3")


def check_local_directory(local_directory_path=LOCAL_DIRECTORY_PATH):
    encoded_path = quote(local_directory_path, safe="/")
    return _get_json(f"/get/local/{encoded_path}")


def check_bucket():
    bucket = quote(S3_BUCKET, safe="")
    return _get_json(f"/get/bucket/{bucket}")


def load_archive_hierarchy():
    bucket = quote(S3_BUCKET, safe="")
    hierarchy = _get_json(f"/get/bucket/{bucket}/hierarchy").get("hierarchy")
    if not isinstance(hierarchy, list):
        raise ValueError("Exporter API returned an invalid archive hierarchy.")
    return hierarchy


def load_local_archive_hierarchy(local_directory_path=LOCAL_DIRECTORY_PATH):
    encoded_path = quote(local_directory_path, safe="/")
    hierarchy = _get_json(
        f"/get/local/{encoded_path}/hierarchy",
    ).get("hierarchy")
    if not isinstance(hierarchy, list):
        raise ValueError("Exporter API returned an invalid local archive hierarchy.")
    return hierarchy


def load_page_tree(page_id: str) -> dict:
    encoded_page_id = quote(str(page_id), safe="")
    node = _get_json(f"/get/page/{encoded_page_id}/tree")
    seen_page_ids = set()

    def validate_tree_node(value):
        if not isinstance(value, dict):
            raise ValueError("Exporter API returned an invalid page tree.")
        node_page_id = value.get("page_id")
        title = value.get("title")
        children = value.get("children")
        if (
            not isinstance(node_page_id, str)
            or not node_page_id
            or not isinstance(title, str)
            or not isinstance(children, list)
            or node_page_id in seen_page_ids
        ):
            raise ValueError("Exporter API returned an invalid page tree.")
        seen_page_ids.add(node_page_id)
        return {
            "page_id": node_page_id,
            "title": title,
            "children": [validate_tree_node(child) for child in children],
        }

    return validate_tree_node(node)


def load_page_title(page_id: str) -> str:
    encoded_page_id = quote(str(page_id), safe="")
    page = _get_json(f"/get/page/{encoded_page_id}")
    if not isinstance(page, dict) or page.get("ok") is not True:
        detail = page.get("detail") if isinstance(page, dict) else None
        raise ValueError(detail or "Exporter API could not find this page.")
    title = page.get("page_title")
    if not isinstance(title, str) or not title:
        raise ValueError("Exporter API returned an invalid page title.")
    return title


def list_archive_keys():
    bucket = quote(S3_BUCKET, safe="")
    keys = []
    continuation_token = None

    while True:
        params = {"max_keys": 1000}
        if continuation_token:
            params["continuation_token"] = continuation_token
        page = _get_json(
            f"/get/bucket/{bucket}/objects",
            params=params,
        )
        page_keys = page.get("keys")
        if not isinstance(page_keys, list) or not all(
            isinstance(key, str) for key in page_keys
        ):
            raise ValueError("Exporter API returned an invalid archive listing.")
        keys.extend(page_keys)

        if page.get("is_truncated") is not True:
            return keys

        next_token = page.get("next_continuation_token")
        if (
            not isinstance(next_token, str)
            or not next_token
            or next_token == continuation_token
        ):
            raise ValueError("Exporter API returned an invalid continuation token.")
        continuation_token = next_token


def list_local_archive_keys(local_directory_path=LOCAL_DIRECTORY_PATH):
    keys = []
    continuation_token = None
    encoded_path = quote(local_directory_path, safe="/")

    while True:
        params = {"max_keys": 1000}
        if continuation_token:
            params["continuation_token"] = continuation_token
        page = _get_json(
            f"/get/local/{encoded_path}/objects",
            params=params,
        )
        page_keys = page.get("keys")
        if not isinstance(page_keys, list) or not all(
            isinstance(key, str) for key in page_keys
        ):
            raise ValueError("Exporter API returned an invalid local archive listing.")
        keys.extend(page_keys)

        if page.get("is_truncated") is not True:
            return keys

        next_token = page.get("next_continuation_token")
        if (
            not isinstance(next_token, str)
            or not next_token
            or next_token == continuation_token
        ):
            raise ValueError(
                "Exporter API returned an invalid local archive continuation token."
            )
        continuation_token = next_token


def load_archive_json(key):
    bucket = quote(S3_BUCKET, safe="")
    encoded_key = quote(key, safe="/")
    response = _session.get(
        f"{EXPORTER_ENDPOINT}/get/bucket/{bucket}/objects/{encoded_key}",
        timeout=_REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def load_local_archive_json(key, local_directory_path=LOCAL_DIRECTORY_PATH):
    encoded_directory = quote(local_directory_path, safe="/")
    encoded_key = quote(key, safe="/")
    response = _session.get(
        f"{EXPORTER_ENDPOINT}/get/local/{encoded_directory}/objects/{encoded_key}",
        timeout=_REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    return response.json()


def presigned_attachment_url(key):
    bucket = quote(S3_BUCKET, safe="")
    return _get_json(
        f"/get/bucket/{bucket}/attachment-url",
        params={"key": key},
    )["url"]


def local_attachment_url(key, local_directory_path=LOCAL_DIRECTORY_PATH):
    encoded_directory = quote(local_directory_path, safe="/")
    encoded_key = quote(key, safe="")
    return (
        f"{EXPORTER_ENDPOINT}/get/local/{encoded_directory}/attachment"
        f"?key={encoded_key}"
    )


def export_page(
    page_id: str,
    recursive: bool = False,
    start_timestamp: datetime | None = None,
    end_timestamp: datetime | None = None,
    destination: str = "s3",
    local_directory_path: str = LOCAL_DIRECTORY_PATH,
) -> dict:
    encoded_page_id = quote(str(page_id), safe="")
    if destination == "s3":
        path = f"/export/page/{encoded_page_id}/s3"
        params = {"bucket": S3_BUCKET, "recursive": recursive}
    elif destination == "local":
        path = f"/export/page/{encoded_page_id}/local"
        params = {"local_directory_path": local_directory_path, "recursive": recursive}
    else:
        raise ValueError(f"Unknown export destination: {destination}")
    if start_timestamp is not None:
        params["start_timestamp"] = start_timestamp.isoformat(timespec="seconds")
    if end_timestamp is not None:
        params["end_timestamp"] = end_timestamp.isoformat(timespec="seconds")

    response = _session.post(
        f"{EXPORTER_ENDPOINT}{path}",
        params=params,
        timeout=_EXPORT_TIMEOUT,
    )
    try:
        response.raise_for_status()
    except requests.HTTPError as error:
        try:
            body = response.json()
        except ValueError:
            body = None
        detail = body.get("detail") if isinstance(body, dict) else None
        if detail:
            raise RuntimeError(
                f"Exporter API returned HTTP {response.status_code}: {detail}"
            ) from error
        raise

    result = response.json()
    if not isinstance(result, dict):
        raise ValueError("Exporter API returned an invalid export response.")
    for field in ("pages_archived", "pages_failed"):
        if type(result.get(field)) is not int or result[field] < 0:
            raise ValueError(
                f"Exporter API returned an invalid {field} value."
            )
    return result


def list_spaces() -> list:
    payload = _get_json("/get/space/all")
    spaces = payload.get("spaces")
    if not isinstance(spaces, list):
        raise ValueError("Exporter API returned an invalid space listing.")
    return spaces


def load_space_details(space_name: str) -> dict:
    encoded_name = quote(str(space_name), safe="")
    details = _get_json(f"/get/space/{encoded_name}")
    if not isinstance(details, dict):
        raise ValueError("Exporter API returned invalid space details.")
    return details


def export_space(
    space_name: str,
    destination: str = "s3",
    start_timestamp: datetime | None = None,
    end_timestamp: datetime | None = None,
    local_directory_path: str = LOCAL_DIRECTORY_PATH,
) -> dict:
    encoded_name = quote(str(space_name), safe="")
    if destination == "s3":
        path = f"/export/space/{encoded_name}/s3"
        params = {"bucket": S3_BUCKET}
    elif destination == "local":
        path = f"/export/space/{encoded_name}/local"
        params = {"local_directory_path": local_directory_path}
    else:
        raise ValueError(f"Unknown export destination: {destination}")
    if start_timestamp is not None:
        params["start_timestamp"] = start_timestamp.isoformat(timespec="seconds")
    if end_timestamp is not None:
        params["end_timestamp"] = end_timestamp.isoformat(timespec="seconds")

    response = _session.post(
        f"{EXPORTER_ENDPOINT}{path}",
        params=params,
        timeout=_EXPORT_TIMEOUT,
    )
    try:
        response.raise_for_status()
    except requests.HTTPError as error:
        try:
            body = response.json()
        except ValueError:
            body = None
        detail = body.get("detail") if isinstance(body, dict) else None
        if detail:
            raise RuntimeError(
                f"Exporter API returned HTTP {response.status_code}: {detail}"
            ) from error
        raise

    result = response.json()
    if not isinstance(result, dict):
        raise ValueError("Exporter API returned an invalid space export response.")
    for field in ("pages_archived", "pages_failed"):
        if type(result.get(field)) is not int or result[field] < 0:
            raise ValueError(
                f"Exporter API returned an invalid {field} value."
            )
    return result
