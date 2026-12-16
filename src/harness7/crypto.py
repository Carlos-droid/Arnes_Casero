from __future__ import annotations

import hashlib
import json
from datetime import UTC, datetime
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
    PublicFormat,
)

EVENT_CHAIN_GENESIS = "0" * 64


class CryptoError(ValueError):
    """Error criptográfico o de serialización canónica."""


def sha256_hex(data: bytes) -> str:
    """Devuelve el digest SHA-256 en hexadecimal minúsculas."""
    return hashlib.sha256(data).hexdigest()


def canonical_json_bytes(obj: Any) -> bytes:
    """Serializa un objeto a JSON canónico UTF-8 sin espacios ni NaN/Infinity."""
    try:
        rendered = json.dumps(
            obj,
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=False,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise CryptoError(f"Error al serializar JSON canónico: {exc}") from exc
    return rendered.encode("utf-8")


def _no_duplicate_keys_hook(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise CryptoError(f"Clave JSON duplicada: {key}")
        result[key] = value
    return result


def _reject_non_finite_constant(token: str) -> Any:
    raise CryptoError(f"Constante JSON no finita prohibida: {token}")


def strict_json_loads(raw: bytes | str) -> Any:
    """Parsea JSON estricto rechazando UTF-8 inválido, claves duplicadas y NaN/Inf."""
    text = raw.decode("utf-8") if isinstance(raw, bytes) else raw
    return json.loads(
        text,
        object_pairs_hook=_no_duplicate_keys_hook,
        parse_constant=_reject_non_finite_constant,
    )


def utc_now_z() -> str:
    """Devuelve la marca temporal actual en formato UTC ISO-8601 con sufijo Z."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_utc_z(ts: str) -> datetime:
    """Parsea una fecha ISO-8601 UTC terminada en 'Z'."""
    if not isinstance(ts, str) or not ts.endswith("Z"):
        raise CryptoError(f"Timestamp UTC inválido (requiere sufijo 'Z'): {ts!r}")
    try:
        dt = datetime.fromisoformat(ts[:-1] + "+00:00")
    except ValueError as exc:
        raise CryptoError(f"Timestamp UTC inválido: {ts!r}") from exc
    if dt.tzinfo is None:
        raise CryptoError(f"Timestamp sin zona horaria: {ts!r}")
    return dt.astimezone(UTC)


def generate_ed25519_keypair_hex() -> tuple[str, str]:
    """Genera un par de claves Ed25519 en formato (privada_hex, publica_hex)."""
    priv = Ed25519PrivateKey.generate()
    priv_bytes = priv.private_bytes(
        encoding=Encoding.Raw,
        format=PrivateFormat.Raw,
        encryption_algorithm=NoEncryption(),
    )
    pub_bytes = priv.public_key().public_bytes(
        encoding=Encoding.Raw,
        format=PublicFormat.Raw,
    )
    return priv_bytes.hex(), pub_bytes.hex()


def sign_attestation(payload: dict[str, Any], private_key_hex: str) -> str:
    """Firma el JSON canónico del payload con Ed25519 y devuelve la firma hex."""
    try:
        priv = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(private_key_hex))
    except ValueError as exc:
        raise CryptoError(f"Clave privada Ed25519 inválida: {exc}") from exc
    msg = canonical_json_bytes(payload)
    return priv.sign(msg).hex()


def verify_attestation(
    payload: dict[str, Any],
    signature_hex: str,
    public_key_hex: str,
) -> bool:
    """Verifica una firma Ed25519 sobre el JSON canónico del payload."""
    try:
        pub = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key_hex))
        sig_bytes = bytes.fromhex(signature_hex)
    except ValueError:
        return False
    msg = canonical_json_bytes(payload)
    try:
        pub.verify(sig_bytes, msg)
        return True
    except InvalidSignature:
        return False


def chain_event_digest(prev_sha256: str, body: dict[str, Any]) -> str:
    """Calcula el digest SHA-256 encadenado de un evento de auditoría."""
    return sha256_hex(
        canonical_json_bytes(
            {
                "prev_sha256": prev_sha256,
                "body": body,
            }
        )
    )
