from cryptography.fernet import Fernet, InvalidToken

from app.core.config import settings


def get_fernet() -> Fernet:
    """Create a Fernet instance using the configured encryption key."""
    if not settings.token_encryption_key:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY is not configured.")

    try:
        return Fernet(settings.token_encryption_key.encode("utf-8"))
    except (ValueError, TypeError) as exc:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY is invalid.") from exc


def encrypt_token(token: str) -> str:
    """Encrypt a sensitive token before storing it."""
    if not token:
        raise ValueError("Token cannot be empty.")

    encrypted = get_fernet().encrypt(token.encode("utf-8"))
    return encrypted.decode("utf-8")


def decrypt_token(encrypted_token: str) -> str:
    """Decrypt a previously encrypted token."""
    if not encrypted_token:
        raise ValueError("Encrypted token cannot be empty.")

    try:
        decrypted = get_fernet().decrypt(
            encrypted_token.encode("utf-8")
        )
    except InvalidToken as exc:
        raise ValueError("Token decryption failed.") from exc

    return decrypted.decode("utf-8")
