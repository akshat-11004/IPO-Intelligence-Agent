import hashlib
import hmac
import io
import json
import os
import re
import secrets
from pathlib import Path
from tempfile import NamedTemporaryFile

import joblib
import sklearn

from config.strategy import default_strategy
from ml.config import SCHEMA_VERSION, TARGETS, model_dir


VERSION_PATTERN = re.compile(r"[a-f0-9]{20}")
MAX_ARTIFACT = 32 * 1024 * 1024


def atomic_write(path, contents):
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        temp.write(contents)
    try:
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)


def canonical(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, default=str).encode()


class ModelRegistry:
    def __init__(self, root: Path | None = None):
        self.root = root if root is not None else model_dir()

    def key(self, create=False):
        from_env = os.environ.get("IPO_MODEL_SIGNING_KEY")
        if from_env:
            if len(from_env.encode()) < 32:
                raise ValueError("The model signing key must have at least 32 bytes")
            return from_env.encode()
        path = self.root / ".signing-key"
        if create:
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with path.open("xb") as handle:
                    handle.write(secrets.token_bytes(32))
            except FileExistsError:
                pass
        secret = path.read_bytes()
        if len(secret) != 32:
            raise ValueError("Invalid local model signing key")
        return secret

    def save(self, target, metadata, model):
        if target not in (*TARGETS, "opening_loss") or metadata.get("target") != target:
            raise ValueError("Unknown model target")
        payload = b""
        if model is not None:
            buffer = io.BytesIO()
            joblib.dump(model, buffer, compress=3)
            payload = buffer.getvalue()
            if len(payload) > MAX_ARTIFACT:
                raise ValueError("Model exceeds the serving size limit")
        key = self.key(create=True)
        manifest = metadata | {"artifact_sha256": hashlib.sha256(payload).hexdigest() if payload else None,
                               "sklearn_version": sklearn.__version__}
        version = hashlib.sha256(canonical(manifest)).hexdigest()[:20]
        manifest["version"] = version
        signature = hmac.new(key, canonical(manifest), hashlib.sha256).hexdigest()
        path = self.root / target / version
        if payload:
            atomic_write(path / "pipeline.joblib", payload)
        atomic_write(path / "manifest.json", canonical({"metadata": manifest, "signature": signature}))
        atomic_write(self.root / target / "latest", version.encode())
        return manifest

    def manifest(self, target, version=None, pointer="production"):
        if target not in (*TARGETS, "opening_loss"):
            raise ValueError("Unknown model target")
        if version is None:
            version = (self.root / target / pointer).read_text().strip()
        if not VERSION_PATTERN.fullmatch(version):
            raise ValueError("Invalid model version")
        path = self.root / target / version
        record = json.loads((path / "manifest.json").read_bytes())
        metadata = record["metadata"]
        signature = hmac.new(self.key(), canonical(metadata), hashlib.sha256).hexdigest()
        if (not hmac.compare_digest(signature, record["signature"]) or metadata["target"] != target
                or metadata["version"] != version):
            raise ValueError("Model manifest failed verification")
        return path, metadata

    def status(self, target, pointer="production"):
        try:
            return self.manifest(target, pointer=pointer)[1]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def load(self, target, version=None, *, research=False):
        path, metadata = self.manifest(target, version)
        if ((not research and not metadata["eligible"]) or not metadata["artifact_sha256"] or
                metadata["schema_version"] != SCHEMA_VERSION or metadata["sklearn_version"] != sklearn.__version__
                or metadata["strategy_version"] != default_strategy().version):
            raise ValueError("Model is ineligible or incompatible")
        artifact = path / "pipeline.joblib"
        with artifact.open("rb") as handle:
            payload = handle.read(MAX_ARTIFACT + 1)
        if len(payload) > MAX_ARTIFACT or hashlib.sha256(payload).hexdigest() != metadata["artifact_sha256"]:
            raise ValueError("Model artifact failed verification")
        # Deserialize only the exact bytes authenticated through the signed manifest.
        return joblib.load(io.BytesIO(payload)), metadata

    def promote(self, target, version=None):
        if version is None:
            _, metadata = self.manifest(target, pointer="latest")
            version = metadata["version"]
        self.load(target, version)
        atomic_write(self.root / target / "production", version.encode())
        return version

    def versions(self):
        return tuple((self.status(target) or {}).get("version") for target in TARGETS)
