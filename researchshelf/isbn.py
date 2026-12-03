"""Validation and normalization of manually entered ISBNs."""

import re


def normalize_isbn(value: str | None) -> str | None:
    if value is None or not value.strip():
        return None
    isbn = re.sub(r"[\s-]", "", value).upper()
    if re.fullmatch(r"[0-9]{9}[0-9X]", isbn):
        digits = [10 if char == "X" else int(char) for char in isbn]
        if sum((10 - i) * digit for i, digit in enumerate(digits)) % 11 == 0:
            return isbn
    if (
        re.fullmatch(r"97[89][0-9]{10}", isbn)
        and sum(int(char) * (1 if i % 2 == 0 else 3) for i, char in enumerate(isbn)) % 10 == 0
    ):
        return isbn
    raise ValueError("Enter a valid ISBN-10 or ISBN-13 (spaces and hyphens are allowed).")
