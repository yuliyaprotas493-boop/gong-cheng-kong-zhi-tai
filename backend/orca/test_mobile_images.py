import json, tempfile, unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch
import mobile_images, acp_images
from test_acp_image_input import png_bytes

class MobileImageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
    def tearDown(self): self.tmp.cleanup()
    def test_request_scoped_storage_and_content_revalidation(self):
        payload = png_bytes()
        meta = mobile_images.upload(self.root, 'request-A', payload, 'image/png')
        self.assertEqual(len(meta['id']), 32)
        images, refs = mobile_images.resolve(self.root, 'request-A', [meta['id']])
        self.assertEqual(refs, [meta])
        self.assertEqual(images[0].data, payload)
        with self.assertRaises(ValueError): mobile_images.resolve(self.root, 'request-B', [meta['id']])
        image_path = self.root/'mobile-images'/__import__('hashlib').sha256(b'request-A').hexdigest()/(meta['id']+'.bin')
        image_path.write_bytes(png_bytes(rgba=b'\x00\x00\xff\xff'))
        with self.assertRaises(ValueError): mobile_images.resolve(self.root, 'request-A', [meta['id']])
    def test_type_size_count_and_reference_fail_closed(self):
        payload = png_bytes()
        with self.assertRaises(ValueError): mobile_images.upload(self.root, 'r', payload, 'image/jpeg')
        with self.assertRaises(ValueError): mobile_images.upload(self.root, 'r', b'x'*(acp_images.MAX_IMAGE_BYTES+1), 'image/png')
        with self.assertRaises(ValueError): mobile_images.resolve(self.root, 'r', ['../bad'])
        metas = [mobile_images.upload(self.root, 'r', payload, 'image/png') for _ in range(acp_images.MAX_IMAGES)]
        with self.assertRaises(ValueError): mobile_images.upload(self.root, 'r', payload, 'image/png')
        with self.assertRaises(ValueError): mobile_images.resolve(self.root, 'r', [m['id'] for m in metas]+[metas[0]['id']])
    def test_distinct_authorizations_cannot_share_an_attachment_scope(self):
        one = mobile_images.authorization_scope({"requestId":"same", "authorizationRef":"intake-A"})
        two = mobile_images.authorization_scope({"requestId":"same", "authorizationRef":"intake-B"})
        self.assertNotEqual(one, two)
        meta = mobile_images.upload(self.root, one, png_bytes(), 'image/png')
        with self.assertRaises(ValueError): mobile_images.resolve(self.root, two, [meta['id']])
    def test_storage_modes_are_private(self):
        meta = mobile_images.upload(self.root, 'r', png_bytes(), 'image/png')
        scope = self.root/'mobile-images'/__import__('hashlib').sha256(b'r').hexdigest()
        self.assertEqual(scope.stat().st_mode & 0o777, 0o700)
        self.assertEqual((scope/(meta['id']+'.bin')).stat().st_mode & 0o777, 0o600)

    def test_concurrent_uploads_cannot_exceed_request_image_limit(self):
        def upload_one(_):
            try:
                return mobile_images.upload(self.root, 'r', png_bytes(), 'image/png')
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(upload_one, range(8)))
        accepted = [item for item in results if item is not None]
        self.assertEqual(len(accepted), acp_images.MAX_IMAGES)
        self.assertEqual(len([p for p in (self.root/'mobile-images'/__import__('hashlib').sha256(b'r').hexdigest()).glob('*.json')
                              if len(p.stem) == 32]),
                         acp_images.MAX_IMAGES)

    def test_sidecar_failure_removes_uncommitted_image_bytes(self):
        real_write = mobile_images._write_atomic
        def fail_image_metadata(scope, name, data):
            if name.endswith('.json') and name != mobile_images.SCOPE_MARKER:
                raise OSError('simulated metadata failure')
            return real_write(scope, name, data)
        with patch.object(mobile_images, '_write_atomic', side_effect=fail_image_metadata):
            with self.assertRaises(OSError):
                mobile_images.upload(self.root, 'r', png_bytes(), 'image/png')
        scope = self.root/'mobile-images'/__import__('hashlib').sha256(b'r').hexdigest()
        self.assertEqual(list(scope.glob('*.bin')), [])
        self.assertEqual([p for p in scope.glob('*.json') if len(p.stem) == 32], [])

    def test_expired_authorization_rejects_and_cleans_private_scope(self):
        meta = mobile_images.upload(self.root, 'r', png_bytes(), 'image/png', expires_at=200, now=100)
        with self.assertRaises(ValueError):
            mobile_images.resolve(self.root, 'r', [meta['id']], now=200)
        self.assertEqual(mobile_images.cleanup_expired(self.root, now=200), 1)
        base = self.root/'mobile-images'
        self.assertEqual([p for p in base.iterdir() if p.is_dir()], [])

    def test_corrupt_metadata_and_unrepresentable_expiry_fail_closed(self):
        meta = mobile_images.upload(self.root, 'r', png_bytes(), 'image/png')
        scope = self.root/'mobile-images'/__import__('hashlib').sha256(b'r').hexdigest()
        (scope/(meta['id']+'.json')).write_text('[]')
        with self.assertRaises(ValueError): mobile_images.resolve(self.root, 'r', [meta['id']])
        with self.assertRaises(ValueError):
            mobile_images.upload(self.root, 'oversized-expiry', png_bytes(), 'image/png', expires_at=10**1000)

    def test_goal_contract_rejects_duplicate_ids_and_orphan_scope(self):
        import sys
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from channels import goal_contract
        ref = dict(id='a'*32, sha256='b'*64, mimeType='image/png', bytes=10, width=1, height=1)
        contract = dict(requestId='r', authorizationRef='ref', originalInput='task', objective='task',
                        boundaries='bounded', acceptance='verified', expiresAt=1000, maxDispatches=1,
                        retryDelaySec=30, steps=[dict(key='a', seat='bing.1', action='research',
                        instruction='inspect', effort='low', dependsOn=[])], images=[ref, dict(ref)],
                        imageScope='c'*64)
        with self.assertRaises(ValueError):
            goal_contract.validate(contract, lambda seat, action: True)
        contract['images'] = []
        with self.assertRaises(ValueError):
            goal_contract.validate(contract, lambda seat, action: True)

if __name__ == '__main__': unittest.main()
