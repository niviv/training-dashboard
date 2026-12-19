"""Encrypt / decrypt the site's JSON so the public repo and site hold no readable health data.

Format (compatible with the browser's WebCrypto):
  {"v": 1, "kdf": "pbkdf2-sha256", "iter": N, "salt": b64, "iv": b64, "ct": b64}
  key = PBKDF2-HMAC-SHA256(password, salt, iter) -> 32 bytes
  ct  = AES-256-GCM(key, iv, gzip(json)) with the 16-byte tag appended (WebCrypto's layout)

Needs the `cryptography` package (installed in the workflow).
"""
import base64
import gzip
import json
import os

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

ITERATIONS = 600_000


class WrongPassword(Exception):
    pass


def _b64(b):
    return base64.b64encode(b).decode()


def derive_key(password, salt, iterations=ITERATIONS):
    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=iterations)
    return kdf.derive(password.encode("utf-8"))


class Box:
    """Holds one derived key so several files in a run share the salt (the browser derives once)."""

    def __init__(self, password, salt=None, iterations=ITERATIONS):
        self.password = password
        self.salt = salt or os.urandom(16)
        self.iterations = iterations
        self.key = derive_key(password, self.salt, iterations)

    def encrypt(self, obj):
        plain = gzip.compress(json.dumps(obj, separators=(",", ":"), ensure_ascii=False).encode("utf-8"), mtime=0)
        iv = os.urandom(12)
        ct = AESGCM(self.key).encrypt(iv, plain, None)
        return {
            "v": 1,
            "kdf": "pbkdf2-sha256",
            "iter": self.iterations,
            "salt": _b64(self.salt),
            "iv": _b64(iv),
            "ct": _b64(ct),
        }

    def decrypt(self, env):
        salt = base64.b64decode(env["salt"])
        key = self.key
        if salt != self.salt or env.get("iter") != self.iterations:
            key = derive_key(self.password, salt, env["iter"])
        try:
            plain = AESGCM(key).decrypt(base64.b64decode(env["iv"]), base64.b64decode(env["ct"]), None)
        except Exception as e:  # InvalidTag
            raise WrongPassword("cannot decrypt: wrong password or corrupted file") from e
        return json.loads(gzip.decompress(plain).decode("utf-8"))


def salt_of(env):
    return base64.b64decode(env["salt"]), env.get("iter", ITERATIONS)
