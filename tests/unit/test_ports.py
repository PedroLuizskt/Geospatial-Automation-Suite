from __future__ import annotations

import pytest

from geosuite.ports import CacheKey, CachePolicy


def test_digest_ignores_parameter_order() -> None:
    first = CacheKey("ibge/malhas", {"code": "31", "qualidade": "maxima"})
    second = CacheKey("ibge/malhas", {"qualidade": "maxima", "code": "31"})
    assert first.digest == second.digest
    assert len(first.digest) == 64


@pytest.mark.parametrize(
    "other",
    [
        CacheKey("ibge/malhas", {"code": "32", "qualidade": "maxima"}),
        CacheKey("ibge/localidades", {"code": "31", "qualidade": "maxima"}),
        CacheKey("ibge/malhas", {"code": "31", "qualidade": "maxima"}, version="2"),
    ],
)
def test_digest_changes_with_any_part_of_the_request(other: CacheKey) -> None:
    assert CacheKey("ibge/malhas", {"code": "31", "qualidade": "maxima"}).digest != other.digest


def test_digest_does_not_depend_on_the_suffix() -> None:
    assert CacheKey("a", suffix=".json").digest == CacheKey("a", suffix=".geojson").digest


@pytest.mark.parametrize("namespace", ["", "IBGE", "ibge/", "../etc", "ibge//malhas", "a b"])
def test_namespace_must_be_a_safe_path(namespace: str) -> None:
    with pytest.raises(ValueError, match="Invalid cache namespace"):
        CacheKey(namespace)


@pytest.mark.parametrize("suffix", ["json", ".", ".geo/json", ".JSON"])
def test_suffix_must_be_a_simple_extension(suffix: str) -> None:
    with pytest.raises(ValueError, match="Invalid cache suffix"):
        CacheKey("ibge", suffix=suffix)


def test_cache_policies_are_named_after_the_cli_flags() -> None:
    assert {policy.value for policy in CachePolicy} == {"default", "refresh", "offline"}
