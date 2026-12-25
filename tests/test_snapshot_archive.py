import hashlib
import importlib.util
import json
from pathlib import Path
import tempfile
import unittest

spec = importlib.util.spec_from_file_location('archive', Path(__file__).resolve().parents[1] / 'snapshot-archive.py')
archive = importlib.util.module_from_spec(spec)
spec.loader.exec_module(archive)

class ArchiveTests(unittest.TestCase):
    def test_roundtrip_integrity_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / 'source'
            source.mkdir()
            (source / 'data').write_bytes(b'frozen')
            (source / 'manifest.json').write_text(json.dumps({'schema_version': 1, 'baseline_date': '2026-12-17', 'files': {'data': hashlib.sha256(b'frozen').hexdigest()}}))
            bundle = root / 'snapshot.tar.gz'
            archive.pack(source, bundle)
            archive.extract(bundle, root / 'extracted')
            self.assertEqual((root / 'extracted/data').read_bytes(), b'frozen')
            with self.assertRaisesRegex(RuntimeError, 'overwrite'):
                archive.pack(source, bundle)
            bundle.write_bytes(b'corrupted')
            with self.assertRaisesRegex(RuntimeError, 'checksum'):
                archive.extract(bundle, root / 'rejected')
            self.assertFalse((root / 'rejected').exists())
