"""Bounded request fields."""

import re

IDENTIFIER = re.compile(r'[a-z0-9][a-z0-9_-]{0,63}')

def require_identifier(value, label):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError(f'{label} must be a lowercase identifier of up to 64 characters.')


def require_text(value, label, limit):
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise ValueError(f'{label} must contain 1 to {limit} characters of text.')
