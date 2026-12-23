"""Differential tests for the streaming boundary against the stdlib codec."""
import hashlib
import io
import json
import random
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from task_snapshot import JsonSnapshot, SnapshotCorrupt
import snapshot_reader


class StreamingTests(unittest.TestCase):
    def decode(self, raw, block):
        digest = hashlib.sha256()
        with patch.object(snapshot_reader, "_BLOCK", block):
            data = snapshot_reader.read_json(io.BytesIO(raw), digest)
        self.assertEqual(digest.digest(), hashlib.sha256(raw).digest())
        return data

    def test_every_short_block_size(self):
        examples = ['{"a":[-10.24e-2,1,0.003,2e+18,true,false,null], "z":{}}',
                    ' [null,{},[],{"a":"中🚀\\\\","b": ["\\uD834\\uDD1E"]}] \r\n',
                    '{"a":{"💡":"\\\"\\t\\n","b":[-0.0]},"a":{"b":5}}',
                    '{"tasks":{"t1":{}, "t2": [1.0,2.5]},"tasks":[{},1,2]}',
                    ' -1.23e+34 ', '"🚀"', 'null', '123456']
        for example in examples:
            raw = example.encode()
            for size in range(1, len(raw) + 2):
                with self.subTest(example=example, block=size):
                    self.assertEqual(self.decode(raw, size), json.loads(example))

    def test_rejects_bad_boundaries(self):
        for raw in (b'', b'[1,]', b'{"a":1,}', b'{1:1}', b'{"a"1}',
                    b'{"a":[1 2]}', b'[1]null', b'01', b'-1.', b'[2e-]',
                    b'{"a":{ "b":1', b'{}\x00', b'{"x":"\xf0\x9f"}',
                    b'\xef\xbb\xbf{}', b'{"bad":"line\nfeed"}', b'true\xff'):
            for size in range(1, len(raw) + 1):
                with self.subTest(raw=raw, block=size), self.assertRaises(ValueError):
                    self.decode(raw, size)

    def test_nested_random_roundtrip(self):
        rng = random.Random(52)

        def value(depth):
            if depth and rng.randrange(3):
                values = [value(depth - 1) for _ in range(rng.randrange(6))]
                if rng.randrange(2):
                    return values
                return {f'k"🚀{i}\n': v for i, v in enumerate(values)}
            return rng.choice([True, False, None, -0.0, 1, "任务🚀\n\t", 7e-34, "\x00"])

        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test"
            snapshot = JsonSnapshot(path)
            revision = None
            for data in ([value(4) for _ in range(400)],
                         {str(i): value(3) for i in range(300)},
                         {True: {None: -0.0, 5: 4}, 2.25: ("hi", {"x": 1})}):
                expected = (json.dumps(data, ensure_ascii=False, indent=1) + "\n").encode()
                revision = snapshot.commit(revision, data)
                self.assertEqual(path.read_bytes(), expected)
                self.assertEqual(revision, hashlib.sha256(expected).hexdigest())
                self.assertEqual(snapshot.read(), (json.loads(expected), revision))

    def test_generic_caller_can_reuse_and_edit_same_object(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "test"
            snapshot = JsonSnapshot(path)
            data = {"tasks": {str(i): {"x": [i]} for i in range(512)}}
            rev = snapshot.commit(None, data)
            data["tasks"]["2"]["x"][0] = True
            rev = snapshot.commit(rev, data)
            self.assertEqual(snapshot.read(), (data, rev))
            path.write_bytes(path.read_bytes() + b" " * 262144 + b"bad")
            with self.assertRaises(SnapshotCorrupt):
                snapshot.commit(rev, data)
            self.assertTrue(path.read_bytes().endswith(b"bad"))


if __name__ == "__main__":
    unittest.main()
