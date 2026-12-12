"""Exercise the promotion verifier with local synthetic artifacts."""

import io
import json
import runpy
import stat
import tarfile
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

VERIFIER = runpy.run_path(str(Path(__file__).resolve().parents[1] / "ci/release_candidate.py"))
VERSION = "1.2.3"
ROOT = f"ansible_agent_harness-{VERSION}"
VALID = b"Metadata-Version: 2.4\nVersion: 1.2.3\n\nVersion: body text\n"


class CandidateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        for name in (
            "current.oci.tar",
            "compat.oci.tar",
            "current-runtime.json",
            "compat-runtime.json",
            "runner-source-notices.tar",
            "native-package-sources.tar",
        ):
            (self.directory / name).touch()
        self.inspect = self.enterContext(
            patch("subprocess.check_output", return_value=b'{"config":{"digest":"fixture"}}')
        )

    def candidate(self, wheel=(VALID,), source=(VALID,)):
        with zipfile.ZipFile(self.directory / f"{ROOT}-py3-none-any.whl", "w") as archive:
            for data in wheel:
                with warnings.catch_warnings():
                    warnings.filterwarnings(
                        "ignore", message="Duplicate name:", category=UserWarning
                    )
                    info = zipfile.ZipInfo(f"{ROOT}.dist-info/METADATA")
                    if data is None:
                        info.external_attr = stat.S_IFLNK << 16
                        data = VALID
                    archive.writestr(info, data)
        with tarfile.open(self.directory / f"{ROOT}.tar.gz", "w:gz") as archive:
            for name, data in [
                ("ansible_agent_harness.egg-info/PKG-INFO", VALID),
                *(("PKG-INFO", item) for item in source),
            ]:
                member = tarfile.TarInfo(f"{ROOT}/{name}")
                if data is None:
                    member.type = tarfile.SYMTYPE
                    member.linkname = "ansible_agent_harness.egg-info/PKG-INFO"
                    data = b""
                member.size = len(data)
                archive.addfile(member, io.BytesIO(data))
        return VERIFIER["manifest"](
            self.directory, VERSION, "a" * 40, "ivaseeq/ansible-agent-harness"
        )

    def test_matching_versions(self):
        self.assertEqual(json.loads(self.candidate())["version"], VERSION)
        self.assertEqual(self.inspect.call_count, 2)

    def test_invalid_metadata_stops_before_image_inspection(self):
        cases = {
            "mismatch": (b"Version: 1.2.4\n",),
            "missing header": (b"Name: fixture\n",),
            "duplicate header": (b"Version: 1.2.3\nversion: 1.2.3\n",),
            "missing member": (),
            "duplicate member": (VALID, VALID),
            "symlink": (None,),
            "oversized": (VALID + b"x" * VERIFIER["MAX_METADATA"],),
        }
        for artifact in ("wheel", "source"):
            for case, entries in cases.items():
                with self.subTest(artifact=artifact, case=case):
                    with self.assertRaises(ValueError):
                        self.candidate(**{artifact: entries})
                    self.inspect.assert_not_called()
