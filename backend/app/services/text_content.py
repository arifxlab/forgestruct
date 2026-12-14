import unicodedata

_TEXT_CONTROL_CHARACTERS = "\t\n\r\v\f\x85"
_TEXT_FORMAT_CHARACTERS = "\u200c\u200d"


def contains_unsupported_text_controls(text: str) -> bool:
    """Reject non-whitespace controls and invisible format controls in plain text."""

    return any(
        (unicodedata.category(character) == "Cc" and character not in _TEXT_CONTROL_CHARACTERS)
        or (unicodedata.category(character) == "Cf" and character not in _TEXT_FORMAT_CHARACTERS)
        or unicodedata.category(character) == "Cs"
        for character in text
    )
