from pathlib import Path

import vex


def test_package_imports_from_src_tree() -> None:
    package_path = Path(vex.__file__).resolve()
    expected_path = Path(__file__).parents[1] / "src" / "vex" / "__init__.py"

    assert package_path == expected_path.resolve()
    assert vex.__version__ == "0.1.0"
