"""Validated ErosionGuard configuration loaded from pyproject.toml."""

from __future__ import annotations

import math
import tomllib
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


class ConfigurationError(ValueError):
    """Raised for invalid user-controlled configuration."""


def _string_tuple(value: object, key: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ConfigurationError(f"{key} must be an array of strings")
    result = tuple(value)
    if any(not item.strip() for item in result):
        raise ConfigurationError(f"{key} entries must not be empty")
    return result


def _validate_include(values: Iterable[str]) -> tuple[str, ...]:
    result = tuple(values)
    if not result:
        raise ConfigurationError("include must contain at least one path")
    for value in result:
        normalized = value.replace("\\", "/")
        path = PurePosixPath(normalized)
        if path.is_absolute() or ".." in path.parts:
            raise ConfigurationError(f"include path must stay relative: {value}")
    return result


@dataclass(frozen=True, slots=True)
class ErosionGuardConfig:
    """Complete effective configuration with stable defaults."""

    include: tuple[str, ...] = (".",)
    exclude: tuple[str, ...] = ()
    complexity_threshold: int = 10
    max_erosion_increase: float = 0.02
    max_new_high_complexity: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "include", _validate_include(self.include))
        if any(not isinstance(item, str) or not item.strip() for item in self.exclude):
            raise ConfigurationError("exclude entries must be non-empty strings")
        if (
            isinstance(self.complexity_threshold, bool)
            or not isinstance(self.complexity_threshold, int)
            or self.complexity_threshold < 0
        ):
            raise ConfigurationError(
                "complexity_threshold must be a non-negative integer"
            )
        if (
            isinstance(self.max_erosion_increase, bool)
            or not isinstance(self.max_erosion_increase, (int, float))
            or not math.isfinite(self.max_erosion_increase)
            or self.max_erosion_increase < 0
        ):
            raise ConfigurationError(
                "max_erosion_increase must be finite and non-negative"
            )
        if (
            isinstance(self.max_new_high_complexity, bool)
            or not isinstance(self.max_new_high_complexity, int)
            or self.max_new_high_complexity < 0
        ):
            raise ConfigurationError(
                "max_new_high_complexity must be a non-negative integer"
            )

    def with_overrides(
        self,
        *,
        include: tuple[str, ...] | None = None,
        exclude: tuple[str, ...] | None = None,
        complexity_threshold: int | None = None,
        max_erosion_increase: float | None = None,
        max_new_high_complexity: int | None = None,
    ) -> ErosionGuardConfig:
        """Return a validated copy where explicit values replace file values."""

        return ErosionGuardConfig(
            include=self.include if include is None else include,
            exclude=self.exclude if exclude is None else exclude,
            complexity_threshold=(
                self.complexity_threshold
                if complexity_threshold is None
                else complexity_threshold
            ),
            max_erosion_increase=(
                self.max_erosion_increase
                if max_erosion_increase is None
                else max_erosion_increase
            ),
            max_new_high_complexity=(
                self.max_new_high_complexity
                if max_new_high_complexity is None
                else max_new_high_complexity
            ),
        )


_ALLOWED_KEYS = frozenset(
    {
        "include",
        "exclude",
        "complexity_threshold",
        "max_erosion_increase",
        "max_new_high_complexity",
    }
)


def load_config(root: str | Path) -> ErosionGuardConfig:
    """Load the tool.erosionguard table; missing configuration uses defaults."""

    path = Path(root) / "pyproject.toml"
    if not path.exists():
        return ErosionGuardConfig()
    try:
        with path.open("rb") as stream:
            document = tomllib.load(stream)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ConfigurationError(f"invalid pyproject.toml: {error}") from error

    tool = document.get("tool", {})
    if not isinstance(tool, dict):
        raise ConfigurationError("tool must be a TOML table")
    section = tool.get("erosionguard", {})
    if not isinstance(section, dict):
        raise ConfigurationError("tool.erosionguard must be a TOML table")
    unknown = sorted(set(section) - _ALLOWED_KEYS)
    if unknown:
        raise ConfigurationError(
            "unknown configuration keys: " + ", ".join(unknown)
        )

    include = (
        _string_tuple(section["include"], "include")
        if "include" in section
        else (".",)
    )
    exclude = (
        _string_tuple(section["exclude"], "exclude")
        if "exclude" in section
        else ()
    )
    return ErosionGuardConfig(
        include=include,
        exclude=exclude,
        complexity_threshold=section.get("complexity_threshold", 10),
        max_erosion_increase=section.get("max_erosion_increase", 0.02),
        max_new_high_complexity=section.get("max_new_high_complexity", 0),
    )
