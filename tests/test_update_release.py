import json
import sys
import tempfile
import unittest
from pathlib import Path
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))

from update_release import UpdateError, _parse_release, update_release  # noqa: E402


RELEASE = {
    "tag_name": "v1.2.3",
    "tarball_url": "https://example.test/archive.tar.gz",
    "html_url": "https://github.com/example/project/releases/tag/v1.2.3",
    "draft": False,
    "prerelease": False,
}


class FakeResponse:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def read(self):
        return self.body


class UpdateReleaseTests(unittest.TestCase):
    def opener_for(self, archive=b"archive bytes"):
        release_body = json.dumps(RELEASE).encode()

        def opener(request):
            if request.full_url.endswith("/releases/latest"):
                return FakeResponse(release_body)
            return FakeResponse(archive)

        return opener

    def test_rejects_malformed_release_metadata(self):
        with self.assertRaisesRegex(UpdateError, "semantic-version"):
            _parse_release(b'{"tag_name":"latest"}', "example/project")

    def test_reports_download_failures(self):
        def failing_opener(_request):
            raise URLError("offline")

        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(UpdateError, "download failed"):
                update_release(
                    "example/project", Path(directory) / "release.json", opener=failing_opener
                )

    def test_repeated_execution_is_idempotent(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "release.json"
            first, first_changed = update_release(
                "example/project", output, opener=self.opener_for()
            )
            before = output.read_bytes()
            second, second_changed = update_release(
                "example/project", output, opener=self.opener_for()
            )
            self.assertTrue(first_changed)
            self.assertFalse(second_changed)
            self.assertEqual(first, second)
            self.assertEqual(before, output.read_bytes())

    def test_rejects_hash_change_for_existing_release(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "release.json"
            update_release("example/project", output, opener=self.opener_for(b"first"))
            with self.assertRaisesRegex(UpdateError, "source hash changed"):
                update_release("example/project", output, opener=self.opener_for(b"second"))


if __name__ == "__main__":
    unittest.main()
