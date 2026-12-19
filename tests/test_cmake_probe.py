import pytest

from cmake_probe import find_executable


@pytest.mark.parametrize("relative", [
    "Debug/probe.exe", "Release/probe.exe", "probe.exe", "probe",
])
def test_find_actual_cmake_output(tmp_path, relative):
    executable = tmp_path / relative
    executable.parent.mkdir(parents=True, exist_ok=True)
    executable.write_bytes(b"probe fixture")
    assert find_executable(tmp_path, "probe") == executable


def test_missing_cmake_output_fails(tmp_path):
    with pytest.raises(AssertionError, match="was not produced"):
        find_executable(tmp_path, "missing")


@pytest.mark.parametrize("configuration", ["Debug", "Release", "RelWithDebInfo", "MinSizeRel"])
def test_requested_configuration_wins(tmp_path, configuration):
    for config in ("Debug", "Release", "RelWithDebInfo", "MinSizeRel"):
        directory = tmp_path / config
        directory.mkdir()
        (directory / "probe").write_bytes(config.encode())
    assert find_executable(tmp_path, "probe", configuration) == tmp_path / configuration / "probe"
    with pytest.raises(AssertionError, match="Ambiguous"):
        find_executable(tmp_path, "probe")


def test_multi_config_does_not_fall_back_to_stale_root(tmp_path):
    (tmp_path / "CMakeCache.txt").write_text("CMAKE_CONFIGURATION_TYPES:STRING=Debug;Release\n")
    (tmp_path / "probe").write_bytes(b"stale")
    with pytest.raises(AssertionError, match="was not produced"):
        find_executable(tmp_path, "probe", "Release")


def test_single_config_rejects_wrong_build_type(tmp_path):
    (tmp_path / "CMakeCache.txt").write_text("CMAKE_BUILD_TYPE:STRING=Debug\n")
    (tmp_path / "probe").write_bytes(b"debug")
    with pytest.raises(AssertionError, match="requested"):
        find_executable(tmp_path, "probe", "Release")
