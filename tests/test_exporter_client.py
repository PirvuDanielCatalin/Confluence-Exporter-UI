import os
import unittest
from datetime import datetime, timezone
from unittest.mock import Mock, patch
from urllib.parse import parse_qs

os.environ.setdefault("EXPORTER_ENDPOINT", "http://exporter.example.test")
os.environ.setdefault("S3_BUCKET", "archive")

import exporter_client
import requests


class ExporterClientTests(unittest.TestCase):
    def setUp(self):
        endpoint_patch = patch.object(
            exporter_client,
            "EXPORTER_ENDPOINT",
            "http://exporter.example.test",
        )
        endpoint_patch.start()
        self.addCleanup(endpoint_patch.stop)
        bucket_patch = patch.object(exporter_client, "S3_BUCKET", "archive")
        bucket_patch.start()
        self.addCleanup(bucket_patch.stop)
        directory_patch = patch.object(
            exporter_client, "LOCAL_DIRECTORY_PATH", "root"
        )
        directory_patch.start()
        self.addCleanup(directory_patch.stop)
        self.response = Mock()
        self.response.json.return_value = {
            "pages_archived": 1,
            "pages_failed": 0,
            "results": [],
        }

    def test_s3_export_keeps_the_existing_endpoint_and_bucket_parameter(self):
        with patch.object(
            exporter_client._session,
            "post",
            return_value=self.response,
        ) as post:
            exporter_client.export_page("42")

        self.assertEqual(
            post.call_args.args[0],
            "http://exporter.example.test/export/page/42/s3",
        )
        self.assertEqual(post.call_args.kwargs["params"]["bucket"], "archive")
        self.assertFalse(post.call_args.kwargs["params"]["recursive"])

    def test_local_archive_check_uses_the_local_directory_endpoint(self):
        with patch.object(
            exporter_client,
            "_get_json",
            return_value={"ok": True},
        ) as get_json:
            exporter_client.check_local_directory("root")

        get_json.assert_called_once_with("/get/local/root")

    def test_local_export_passes_directory_path_and_timestamps(self):
        local_directory_path = "team exports"
        start = datetime(2025, 1, 1, tzinfo=timezone.utc)
        with (
            patch.object(
                exporter_client._session,
                "post",
                return_value=self.response,
            ) as post,
        ):
            exporter_client.export_page(
                "42",
                recursive=True,
                start_timestamp=start,
                destination="local",
                local_directory_path=local_directory_path,
            )

        self.assertEqual(
            post.call_args.args[0],
            "http://exporter.example.test/export/page/42/local",
        )
        prepared = requests.Request(
            "POST",
            post.call_args.args[0],
            params=post.call_args.kwargs["params"],
        ).prepare()
        query = parse_qs(prepared.path_url.split("?", 1)[1])
        self.assertEqual(query["local_directory_path"], ["team exports"])
        self.assertEqual(query["start_timestamp"], ["2025-01-01T00:00:00+00:00"])
        self.assertEqual(query["recursive"], ["True"])

    def test_local_directory_path_reads_from_env(self):
        with patch.dict(os.environ, {"LOCAL_DIRECTORY": "my-archive"}):
            # Re-import to pick up the env var at module load time.
            import importlib

            importlib.reload(exporter_client)
            self.assertEqual(exporter_client.LOCAL_DIRECTORY_PATH, "my-archive")

    def test_check_bucket_calls_bucket_endpoint(self):
        with patch.object(
            exporter_client,
            "_get_json",
            return_value={"ok": True},
        ) as get_json:
            exporter_client.check_bucket()

        get_json.assert_called_once_with("/get/bucket/archive")

    def test_load_archive_hierarchy_returns_list(self):
        with patch.object(
            exporter_client,
            "_get_json",
            return_value={"hierarchy": [{"page_id": "1", "title": "Root"}]},
        ) as get_json:
            hierarchy = exporter_client.load_archive_hierarchy()

        self.assertEqual(
            hierarchy,
            [{"page_id": "1", "title": "Root"}],
        )
        get_json.assert_called_once_with("/get/bucket/archive/hierarchy")

    def test_load_archive_hierarchy_rejects_non_list(self):
        with patch.object(
            exporter_client,
            "_get_json",
            return_value={"hierarchy": "not-a-list"},
        ):
            with self.assertRaises(ValueError):
                exporter_client.load_archive_hierarchy()

    def test_list_archive_keys_paginates(self):
        pages = [
            {"keys": ["pages/1/versions/1.json"], "is_truncated": True,
             "next_continuation_token": "tok2"},
            {"keys": ["pages/1/versions/2.json"], "is_truncated": False},
        ]
        with patch.object(
            exporter_client,
            "_get_json",
            side_effect=pages,
        ) as get_json:
            keys = exporter_client.list_archive_keys()

        self.assertEqual(
            keys,
            ["pages/1/versions/1.json", "pages/1/versions/2.json"],
        )
        self.assertEqual(get_json.call_args_list[0].kwargs["params"],
                         {"max_keys": 1000})
        self.assertEqual(get_json.call_args_list[1].kwargs["params"],
                         {"max_keys": 1000, "continuation_token": "tok2"})

    def test_list_archive_keys_rejects_invalid_keys(self):
        with patch.object(
            exporter_client,
            "_get_json",
            return_value={"keys": ["ok", 123], "is_truncated": False},
        ):
            with self.assertRaises(ValueError):
                exporter_client.list_archive_keys()

    def test_load_archive_json_calls_objects_endpoint(self):
        with patch.object(
            exporter_client._session,
            "get",
            return_value=Mock(json=Mock(return_value={"body": {}})),
        ) as get:
            exporter_client.load_archive_json("pages/1/versions/1.json")

        get.assert_called_once_with(
            "http://exporter.example.test/get/bucket/archive/objects/"
            "pages/1/versions/1.json",
            timeout=120,
        )

    def test_presigned_attachment_url_returns_url(self):
        with patch.object(
            exporter_client,
            "_get_json",
            return_value={"url": "http://presigned.example.test/url"},
        ) as get_json:
            url = exporter_client.presigned_attachment_url(
                "pages/1/attachments/a/versions/1"
            )

        self.assertEqual(url, "http://presigned.example.test/url")
        get_json.assert_called_once_with(
            "/get/bucket/archive/attachment-url",
            params={"key": "pages/1/attachments/a/versions/1"},
        )

    def test_export_page_unknown_destination_raises(self):
        with self.assertRaises(ValueError):
            exporter_client.export_page("42", destination="ftp")

    def test_export_page_invalid_result_raises(self):
        bad_response = Mock()
        bad_response.json.return_value = {"pages_archived": "not-an-int"}
        bad_response.raise_for_status = Mock()
        with patch.object(
            exporter_client._session,
            "post",
            return_value=bad_response,
        ):
            with self.assertRaises(ValueError):
                exporter_client.export_page("42")

    def test_load_page_tree_validates_nodes(self):
        with patch.object(
            exporter_client,
            "_get_json",
            return_value={
                "page_id": "1",
                "title": "Root",
                "children": [
                    {"page_id": "2", "title": "Child", "children": []}
                ],
            },
        ):
            tree = exporter_client.load_page_tree("1")

        self.assertEqual(tree["page_id"], "1")
        self.assertEqual(len(tree["children"]), 1)
        self.assertEqual(tree["children"][0]["page_id"], "2")

    def test_load_page_tree_rejects_duplicate_page_id(self):
        with patch.object(
            exporter_client,
            "_get_json",
            return_value={
                "page_id": "1",
                "title": "Root",
                "children": [
                    {"page_id": "1", "title": "Dup", "children": []}
                ],
            },
        ):
            with self.assertRaises(ValueError):
                exporter_client.load_page_tree("1")

    def test_load_page_title_returns_title(self):
        with patch.object(
            exporter_client,
            "_get_json",
            return_value={"ok": True, "page_title": "My Page"},
        ):
            title = exporter_client.load_page_title("42")

        self.assertEqual(title, "My Page")

    def test_load_page_title_missing_ok_raises(self):
        with patch.object(
            exporter_client,
            "_get_json",
            return_value={"ok": False},
        ):
            with self.assertRaises(ValueError):
                exporter_client.load_page_title("42")

    def test_list_spaces_returns_list(self):
        spaces = [{"space_key": "DEV", "space_name": "Dev", "page_id": "1"}]
        with patch.object(
            exporter_client,
            "_get_json",
            return_value={"spaces": spaces},
        ) as get_json:
            result = exporter_client.list_spaces()

        self.assertEqual(result, spaces)
        get_json.assert_called_once_with("/get/space/all")

    def test_list_spaces_rejects_non_list(self):
        with patch.object(
            exporter_client,
            "_get_json",
            return_value={"spaces": "not-a-list"},
        ):
            with self.assertRaises(ValueError):
                exporter_client.list_spaces()

    def test_load_space_details_calls_space_endpoint(self):
        details = {
            "space_key": "DEV",
            "space_name": "Dev",
            "root_page_id": "1",
            "total_pages": 10,
        }
        with patch.object(
            exporter_client,
            "_get_json",
            return_value=details,
        ) as get_json:
            result = exporter_client.load_space_details("My Space")

        self.assertEqual(result, details)
        get_json.assert_called_once_with("/get/space/My%20Space")

    def test_export_space_local_passes_directory_path(self):
        with patch.object(
            exporter_client._session,
            "post",
            return_value=self.response,
        ) as post:
            exporter_client.export_space(
                "Dev",
                destination="local",
                local_directory_path="team exports",
            )

        self.assertEqual(
            post.call_args.args[0],
            "http://exporter.example.test/export/space/Dev/local",
        )
        prepared = requests.Request(
            "POST",
            post.call_args.args[0],
            params=post.call_args.kwargs["params"],
        ).prepare()
        query = parse_qs(prepared.path_url.split("?", 1)[1])
        self.assertEqual(query["local_directory_path"], ["team exports"])

    def test_export_space_s3_passes_bucket(self):
        with patch.object(
            exporter_client._session,
            "post",
            return_value=self.response,
        ) as post:
            exporter_client.export_space("Dev", destination="s3")

        self.assertEqual(
            post.call_args.args[0],
            "http://exporter.example.test/export/space/Dev/s3",
        )
        self.assertEqual(post.call_args.kwargs["params"]["bucket"], "archive")

    def test_export_space_unknown_destination_raises(self):
        with self.assertRaises(ValueError):
            exporter_client.export_space("Dev", destination="ftp")

    def test_export_space_invalid_result_raises(self):
        bad_response = Mock()
        bad_response.json.return_value = {"pages_archived": "not-an-int"}
        bad_response.raise_for_status = Mock()
        with patch.object(
            exporter_client._session,
            "post",
            return_value=bad_response,
        ):
            with self.assertRaises(ValueError):
                exporter_client.export_space("Dev")


if __name__ == "__main__":
    unittest.main()
