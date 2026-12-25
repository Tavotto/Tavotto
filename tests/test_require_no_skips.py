"""scripts/ci/require_no_skips.py：跳过、空报告都要失败，全部真跑才放行。"""

import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "ci" / "require_no_skips.py"


@pytest.mark.parametrize(
    ("body", "code"),
    [
        ("def test_a():\n    pass\n", 0),
        (
            "import pytest\n\n\ndef test_a():\n    pass\n\n\ndef test_b():\n    pytest.skip('x')\n",
            1,
        ),
        ("import pytest\n\npytest.skip('x', allow_module_level=True)\n", 1),
        ("", 1),
    ],
    ids=["all-ran", "one-skipped", "module-skipped", "nothing-collected"],
)
def test_only_a_run_without_skips_passes(tmp_path, body, code):
    (tmp_path / "test_sample.py").write_text(body, encoding="utf-8")
    report = tmp_path / "report.xml"
    subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider"]
        + ["--rootdir", str(tmp_path), "--junitxml", str(report), "test_sample.py"],
        cwd=tmp_path,
        capture_output=True,
        check=False,
    )
    done = subprocess.run([sys.executable, str(SCRIPT), str(report)], check=False)
    assert done.returncode == code
