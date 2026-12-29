"""Signatures of the binary formats that are recognized but never processed.

Format detection also needs them, because a file of one of these formats can contain a PDF.
"""

_SIGNATURES: tuple[tuple[bytes, str, str], ...] = (
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "ole", "application/x-ole-storage"),
    (b"{\\rtf", "rtf", "application/rtf"),
    (b"\x1f\x8b", "gzip", "application/gzip"),
    (b"7z\xbc\xaf\x27\x1c", "7z", "application/x-7z-compressed"),
    (b"Rar!\x1a\x07", "rar", "application/vnd.rar"),
    (b"BZh", "bzip2", "application/x-bzip2"),
    (b"\xfd7zXZ\x00", "xz", "application/x-xz"),
    (b"II*\x00", "tiff", "image/tiff"),
    (b"MM\x00*", "tiff", "image/tiff"),
    (b"\x7fELF", "elf", "application/x-executable"),
    (b"SQLite format 3\x00", "sqlite", "application/vnd.sqlite3"),
)
# HEIF and AVIF images use the MP4 container but are not videos.
_IMAGE_BRANDS = {
    *(b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"hevm", b"hevs"),
    *(b"mif1", b"msf1", b"avif", b"avis"),
}


def identify_binary_signature(header: bytes) -> tuple[str, str] | None:
    """Return the format and media type. Some signatures are short, so exclude text first."""

    for signature, file_format, media_type in _SIGNATURES:
        if header.startswith(signature):
            return file_format, media_type
    if header.startswith(b"RIFF") and header[8:12] == b"WEBP":
        return "webp", "image/webp"
    if header.startswith(b"RIFF") and header[8:12] == b"WAVE":
        return "wav", "audio/wav"
    if header[4:8] == b"ftyp" and header[8:12] not in _IMAGE_BRANDS:
        return "mp4", "video/mp4"
    # Two letters alone are too weak for these; both formats fix more of the header.
    if header.startswith(b"BM") and header[6:10] == b"\0\0\0\0" and len(header) > 14:
        return "bmp", "image/bmp"
    if header.startswith(b"MZ"):
        offset = int.from_bytes(header[60:64], "little")
        if header[offset : offset + 4] == b"PE\0\0" or offset >= len(header):
            return "exe", "application/vnd.microsoft.portable-executable"
    if header[257:262] == b"ustar":
        return "tar", "application/x-tar"
    return None
