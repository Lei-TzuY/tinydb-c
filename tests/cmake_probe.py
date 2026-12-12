from pathlib import Path

_CONFIGURATIONS = ("Debug", "Release", "RelWithDebInfo", "MinSizeRel")


def find_executable(build, name, configuration=None):
    """Select the requested CMake configuration; reject ambiguous outputs."""
    build = Path(build)
    if configuration is not None and configuration not in _CONFIGURATIONS:
        raise AssertionError(f"Unsupported CMake configuration: {configuration}")
    cache = build / "CMakeCache.txt"
    multi = False
    single = None
    if cache.is_file():
        for line in cache.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("CMAKE_CONFIGURATION_TYPES:"):
                multi = bool(line.partition("=")[2])
            if line.startswith("CMAKE_BUILD_TYPE:"):
                single = line.partition("=")[2] or None
    if configuration and not multi and single and single != configuration:
        raise AssertionError(f"CMake build type {single} != requested {configuration}")

    def outputs(directory):
        return [path for path in (directory / (name + ".exe"), directory / name)
                if path.is_file()]

    configured = {config: outputs(build / config) for config in _CONFIGURATIONS}
    root = outputs(build)
    if configuration is None:
        candidates = root + [p for paths in configured.values() for p in paths]
    elif multi:
        candidates = configured[configuration]
    elif single:
        candidates = root
    else:
        candidates = configured[configuration]
        if not candidates and not any(configured.values()):
            candidates = root
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        raise AssertionError(f"Ambiguous CMake probe {name!r} in {build}")
    raise AssertionError(f"CMake probe {name!r} was not produced in {build}")
