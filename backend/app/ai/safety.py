import re

_SENSITIVE_FILENAMES = {
    "credentials",
    "credentials.json",
    "id_rsa",
    "id_ed25519",
    "secrets",
    "secrets.json",
}
_SENSITIVE_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".p8", ".jks", ".keystore"}
_ASSIGNMENT_PATTERN = re.compile(
    r"(?i)(\b(?:access[_-]?token|api[_-]?key|auth[_-]?token|client[_-]?secret|"
    r"connection[_-]?string|credential|database[_-]?url|db[_-]?url|password|"
    r"private[_-]?key|secret|token|aws[_-]?secret[_-]?access[_-]?key)\b\s*[:=]\s*)"
    r"(?:\"[^\"]*\"|'[^']*'|[^\r\n,;]+)"
)
_KNOWN_TOKEN_PATTERN = re.compile(
    r"(?i)\b(?:AIza[0-9A-Z_-]{20,}|gh[pousr]_[A-Z0-9]{20,}|sk-[A-Z0-9_-]{20,}|"
    r"eyJ[A-Z0-9_-]{10,}\.[A-Z0-9_-]{10,}\.[A-Z0-9_-]{10,})\b"
)
_BEARER_PATTERN = re.compile(r"(?i)\bBearer\s+[A-Z0-9._~+/-]+=*")
_PRIVATE_KEY_PATTERN = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----",
    re.DOTALL,
)


def is_sensitive_filename(filename: str) -> bool:
    normalized = filename.strip().lower().replace("\\", "/").rsplit("/", 1)[-1]
    return (
        normalized == ".env"
        or normalized.startswith(".env.")
        or ".env." in normalized
        or normalized.endswith(".env")
        or normalized in _SENSITIVE_FILENAMES
        or normalized.endswith(tuple(_SENSITIVE_SUFFIXES))
        or "credential" in normalized
        or "secret" in normalized
        or "service-account" in normalized
        or "service_account" in normalized
    )


def redact_sensitive_content(content: str) -> str:
    content = _PRIVATE_KEY_PATTERN.sub("[REDACTED PRIVATE KEY]", content)
    content = _BEARER_PATTERN.sub("Bearer [REDACTED]", content)
    content = _KNOWN_TOKEN_PATTERN.sub("[REDACTED TOKEN]", content)
    return _ASSIGNMENT_PATTERN.sub(r"\1[REDACTED]", content)
