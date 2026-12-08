"""Check that unittest discovery can reach every Python test module."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def missing_packages(tests: Path) -> list[str]:
    tests = tests.resolve()
    missing = set()
    for module in tests.rglob("test*.py"):
        for folder in module.parents:
            if folder == tests:
                break
            if not (folder / "__init__.py").is_file():
                missing.add(folder.relative_to(tests).as_posix())
    return sorted(missing)


def main() -> int:
    missing = missing_packages(ROOT / "tests")
    for name in missing:
        print(f"tests/{name}: add __init__.py so unittest discovery can find its tests")
    print(f"{len(missing)} unreachable test packages")
    return bool(missing)


if __name__ == "__main__":
    raise SystemExit(main())
