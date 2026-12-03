"""CUDA 12 needs a new enough NVIDIA driver, even when nvidia-smi is off PATH."""

from sis.nvidia import (
    CUDA12_MIN,
    driver_supports_cuda12,
    nvidia_smi_candidates,
    parse_driver_version,
)


def test_old_quadro_driver_is_not_cuda12():
    assert parse_driver_version("391.33") == (391, 33)
    assert driver_supports_cuda12("391.33") is False
    assert driver_supports_cuda12("527.40") is False
    assert driver_supports_cuda12("527.41") is True
    assert driver_supports_cuda12("530.41.03") is True
    assert CUDA12_MIN == (527, 41)


def test_smi_search_includes_the_nvsm_folder():
    text = " ".join(str(path) for path in nvidia_smi_candidates())
    assert "NVIDIA Corporation" in text
    assert "NVSMI" in text
    assert "System32" in text
