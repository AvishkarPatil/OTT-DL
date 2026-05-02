"""Utility collection functions."""

from typing import Any


def merge_dict(base: dict, override: dict) -> dict:
    """Deep merge override into base dict. Override values take priority."""
    result = base.copy()
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = merge_dict(result[key], value)
        else:
            result[key] = value
    return result


def as_list(value: Any) -> list:
    """Ensure a value is a list. Wraps non-list values in a list."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return list(value)
    return [value]


def flatten(lst: list) -> list:
    """Flatten a nested list one level deep."""
    result = []
    for item in lst:
        if isinstance(item, (list, tuple)):
            result.extend(item)
        else:
            result.append(item)
    return result
