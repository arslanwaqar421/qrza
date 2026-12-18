"""Key pairs generated at test time, so no key material lives in the repository."""

from cryptography.hazmat.primitives.asymmetric import ec

from qrza.core.signing_keys import private_key_pem, public_key_pem


def pem_pair(curve: ec.EllipticCurve | None = None) -> tuple[str, str]:
    """A fresh (private PEM, public PEM) pair, P-256 unless another curve is given."""
    key = ec.generate_private_key(curve or ec.SECP256R1())
    return private_key_pem(key), public_key_pem(key.public_key())
