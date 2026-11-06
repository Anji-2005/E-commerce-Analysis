"""Generate the Snowflake service user's RSA key pair outside the repository.

- Private key: encrypted PKCS#8 PEM, file mode 0600, directory mode 0700.
- Public key: PEM (not secret) for `RSA_PUBLIC_KEY`.
- Output reports only paths and the SHA-256 fingerprint in Snowflake's
  `RSA_PUBLIC_KEY_FP` format, never key material or the passphrase.
"""

from __future__ import annotations

import base64
import hashlib
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from .config import REPO_ROOT, ConfigError

DEFAULT_KEY_DIR = Path.home() / ".ecom-analytics" / "snowflake"
MIN_PASSPHRASE = 12


def fingerprint(public_key_pem: bytes) -> str:
    """'SHA256:<base64>' of the DER SubjectPublicKeyInfo, as Snowflake reports it."""
    pub = serialization.load_pem_public_key(public_key_pem)
    der = pub.public_bytes(
        serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    return "SHA256:" + base64.b64encode(hashlib.sha256(der).digest()).decode()


def generate(
    passphrase: str, key_dir: Path | str = DEFAULT_KEY_DIR, overwrite: bool = False
) -> dict:
    key_dir = Path(key_dir).expanduser().resolve()
    if key_dir.is_relative_to(REPO_ROOT):
        raise ConfigError("refusing to write keys inside the repository")
    if len(passphrase) < MIN_PASSPHRASE:
        raise ConfigError(f"passphrase must be at least {MIN_PASSPHRASE} characters")
    priv_path, pub_path = key_dir / "rsa_key.p8", key_dir / "rsa_key.pub"
    if priv_path.exists() and not overwrite:
        raise ConfigError(f"{priv_path} exists; pass overwrite=True to rotate deliberately")

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    private_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(passphrase.encode()),
    )
    public_pem = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    key_dir.mkdir(parents=True, exist_ok=True)
    os.chmod(key_dir, 0o700)
    fd = os.open(priv_path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as fh:
        fh.write(private_pem)
    os.chmod(priv_path, 0o600)
    pub_path.write_bytes(public_pem)
    return {
        "private_key_path": str(priv_path),
        "public_key_path": str(pub_path),
        "fingerprint": fingerprint(public_pem),
    }


def load_private_key_der(path: str, passphrase: str | None) -> bytes:
    """Decrypt the PKCS#8 key and return DER bytes for the Snowflake connector."""
    data = Path(path).expanduser().read_bytes()
    key = serialization.load_pem_private_key(
        data, password=passphrase.encode() if passphrase else None
    )
    return key.private_bytes(
        serialization.Encoding.DER, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    )
