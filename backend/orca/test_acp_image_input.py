import base64
import json
from pathlib import Path
import struct
import tempfile
import unittest
import zlib

import acp_images
import model_resources as mr


def png_bytes(width=1, height=1, rgba=b"\xff\x00\x00\xff"):
    def chunk(kind, data):
        crc = zlib.crc32(kind + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", crc)
    scanlines = b"".join(b"\x00" + rgba * width for _ in range(height))
    header = struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)
    return (acp_images.PNG_SIGNATURE + chunk(b"IHDR", header)
            + chunk(b"IDAT", zlib.compress(scanlines)) + chunk(b"IEND", b""))


def jpeg_header_bytes(width=1, height=1):
    def segment(marker, payload):
        return b"\xff" + bytes([marker]) + struct.pack(">H", len(payload) + 2) + payload
    frame = bytes([8]) + struct.pack(">HH", height, width) + bytes([1, 1, 0x11, 0])
    scan = bytes([1, 1, 0, 0, 63, 0])
    return (b"\xff\xd8" + segment(0xC0, frame) + segment(0xDA, scan)
            + b"\x00\xff\xd9")


def source_record(*, image=True):
    capabilities = ["text", "image"] if image else ["text"]
    return {"id": "oc", "adapter": "opencode", "platform": "OpenCode", "quotaPool": "free-pool",
            "funding": "free", "models": [{"id": "oc/model", "effortOrder": ["low", "mid", "high"],
            "capabilities": capabilities}]}


def source_binding():
    return {"sourceId": "oc", "platform": "OpenCode", "model": "oc/model",
            "minEffort": "low", "maxEffort": "high"}


class ImageProvider:
    def __init__(self, source, image_capability=True):
        self.source = source
        self.image_capability = image_capability
        self.calls = []
        self.text_parts = []
        self.permission_requests = 0
        self.config_violation = False
        self.config_guard = None
        self.model = "default"
        self.effort = "low"
        self.closed = False

    def options(self):
        return [
            {"id": "selected_model", "category": "model", "type": "select", "currentValue": self.model,
             "options": [{"value": "default"}, {"value": "oc/model"}]},
            {"id": "reasoning_effort", "category": "thought_level", "type": "select", "currentValue": self.effort,
             "options": [{"value": "low"}, {"value": "mid"}, {"value": "high"}]},
        ]

    def call(self, method, params, timeout):
        self.calls.append((method, params))
        if method == "initialize":
            capabilities = {"promptCapabilities": {"image": True}} if self.image_capability else {}
            return {"result": {"protocolVersion": 1, "agentCapabilities": capabilities}}
        if method == "session/new":
            return {"result": {"sessionId": "image-session", "configOptions": self.options()}}
        if method == "session/set_config_option":
            if params["configId"] == "selected_model":
                self.model = params["value"]
            else:
                self.effort = params["value"]
            return {"result": {"configOptions": self.options()}}
        if method == "session/prompt":
            self.text_parts = ["image reply"]
            return {"result": {"stopReason": "end_turn"}}
        raise AssertionError(method)

    def close(self):
        self.closed = True


class AcpImageInputTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.image_path = self.root / "selected.png"
        self.image_path.write_bytes(png_bytes())
        self.source = source_record()
        self.index = mr.source_index({"version": 1, "sources": [self.source]})
        self.clients = []

    def factory(self, source, _cwd):
        client = ImageProvider(source)
        self.clients.append(client)
        return client

    def run_image(self, invocation="image-job", images=None, index=None):
        images = acp_images.load_images([self.image_path]) if images is None else images
        return mr.run_bound(self.root, index or self.index, [source_binding()], invocation,
                            "Describe the attached image.", seat="bing.1", action="research",
                            required=("text", "image"), images=images, factory=self.factory)

    def test_png_jpeg_are_recognized_by_bytes_and_dimensions(self):
        png = self.image_path
        jpeg = self.root / "photo.bin"
        jpeg.write_bytes(jpeg_header_bytes(640, 480))
        images = acp_images.load_images([png, jpeg])
        self.assertEqual([(image.mime_type, image.width, image.height) for image in images],
                         [("image/png", 1, 1), ("image/jpeg", 640, 480)])
        self.assertEqual(images[0].prompt_block()["data"], base64.b64encode(images[0].data).decode("ascii"))

    def test_png_integrity_animation_and_dimensions_are_checked(self):
        corrupt = self.root / "bad.png"
        raw = bytearray(png_bytes())
        raw[-5] ^= 0x01
        corrupt.write_bytes(raw)
        with self.assertRaises(acp_images.ImageInputError):
            acp_images.load_images([corrupt])
        too_large = self.root / "large.png"
        too_large.write_bytes(png_bytes(acp_images.MAX_DIMENSION + 1, 1))
        with self.assertRaises(acp_images.ImageInputError):
            acp_images.load_images([too_large])
        animated = self.root / "animated.png"
        def chunk(kind, data):
            return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        animated.write_bytes(acp_images.PNG_SIGNATURE + chunk(b"IHDR", struct.pack(">IIBBBBB", 1, 1, 8, 6, 0, 0, 0))
                             + chunk(b"acTL", struct.pack(">II", 2, 0))
                             + chunk(b"IDAT", zlib.compress(b"\x00\xff\x00\x00\xff")) + chunk(b"IEND", b""))
        with self.assertRaises(acp_images.ImageInputError):
            acp_images.load_images([animated])

    def test_unsafe_paths_unsupported_format_and_count_are_rejected(self):
        link = self.root / "image-link.png"
        link.symlink_to(self.image_path)
        with self.assertRaises(acp_images.ImageInputError):
            acp_images.load_images([link])
        unsupported = self.root / "payload.webp"
        unsupported.write_bytes(b"RIFF" + b"0" * 12 + b"WEBP")
        with self.assertRaises(acp_images.ImageInputError):
            acp_images.load_images([unsupported])
        oversized = self.root / "oversized.png"
        with oversized.open("wb") as stream:
            stream.truncate(acp_images.MAX_IMAGE_BYTES + 1)
        with self.assertRaises(acp_images.ImageInputError):
            acp_images.load_images([oversized])
        with self.assertRaises(acp_images.ImageInputError):
            acp_images.load_images([self.image_path] * (acp_images.MAX_IMAGES + 1))

    def test_run_text_sends_an_acp_image_block_only_after_capability_negotiation(self):
        image = acp_images.load_images([self.image_path])
        receipt = self.run_image(images=image)
        self.assertEqual(receipt["state"], "completed")
        prompt = next(params for method, params in self.clients[0].calls if method == "session/prompt")
        self.assertEqual(prompt["prompt"][0], {"type": "text", "text": "Describe the attached image."})
        self.assertEqual(prompt["prompt"][1], image[0].prompt_block())
        saved = (self.root / "resource-receipts" / "image-job.json").read_text()
        self.assertNotIn(base64.b64encode(image[0].data).decode("ascii"), saved)
        self.assertNotIn(image[0].fingerprint()["sha256"], saved)
        self.assertNotIn(str(self.image_path), saved)
        self.assertEqual(len(json.loads(saved)["fingerprint"]), 64)

    def test_provider_without_image_prompt_capability_fails_before_session_or_prompt(self):
        self.clients.clear()
        self.factory = lambda source, _cwd: self._remember(ImageProvider(source, image_capability=False))
        receipt = self.run_image()
        self.assertEqual(receipt["state"], "resource_waiting")
        self.assertEqual(receipt["waitingReason"], "image_prompt_unsupported")
        self.assertFalse(any(method in ("session/new", "session/resume", "session/prompt")
                             for method, _ in self.clients[0].calls))

    def _remember(self, client):
        self.clients.append(client)
        return client

    def test_model_must_explicitly_authorize_image_capability(self):
        text_only = mr.source_index({"version": 1, "sources": [source_record(image=False)]})
        receipt = self.run_image(index=text_only)
        self.assertEqual(receipt["state"], "resource_waiting")
        self.assertEqual(receipt["waitingReason"], "image_model_capability_not_authorized")
        self.assertEqual(self.clients, [])

    def test_invocation_fingerprint_binds_image_content(self):
        first = acp_images.load_images([self.image_path])
        self.run_image(invocation="same-id", images=first)
        self.image_path.write_bytes(png_bytes(rgba=b"\x00\xff\x00\xff"))
        changed = acp_images.load_images([self.image_path])
        with self.assertRaisesRegex(ValueError, "different input"):
            self.run_image(invocation="same-id", images=changed)
        self.assertEqual(len(self.clients), 1)

    def test_text_only_calls_remain_supported_by_providers_without_image_capability(self):
        self.clients.clear()
        self.factory = lambda source, _cwd: self._remember(ImageProvider(source, image_capability=False))
        receipt = mr.run_bound(self.root, self.index, [source_binding()], "text-only", "plain text",
                               seat="bing.1", action="research", factory=self.factory)
        self.assertEqual(receipt["state"], "completed")
        prompt = next(params for method, params in self.clients[0].calls if method == "session/prompt")
        self.assertEqual(prompt["prompt"], [{"type": "text", "text": "plain text"}])


if __name__ == "__main__":
    unittest.main()
