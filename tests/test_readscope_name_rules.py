"""`ReadScope` 的凭据文件名规则（只收紧）：精确文件名、「主干恰好是某个词」（任意扩展名）都拒；子串不拒。

判据的主语：`ReadScope.check` 对**文件名**的结论（词法与解析后各判一次的那条路径），不是模式表本身。
大小写不敏感（Linux 上 `TOKEN.txt` 也拒）；目录不按名拦（既有规则）。
"""

from __future__ import annotations

import pytest

from tavotto.engine.fixtools import readscope


@pytest.fixture
def scope(tmp_path):
    home, proj = tmp_path / "home", tmp_path / "proj"
    home.mkdir()
    proj.mkdir()
    return readscope.ReadScope(home=str(home), project_root=proj), proj


DENIED = [
    "kubeconfig",
    "aws_credentials",
    "credentials",
    "known_hosts",
    "authorized_keys",
    "passwd",
    "shadow",
    "wallet.dat",
    "auth.json",
    "oauth.json",
    *(
        f"{stem}{ext}"
        for stem in (
            "secret",
            "secrets",
            "token",
            "tokens",
            "apikey",
            "api_key",
            "api-key",
            "access_token",
            "refresh_token",
            "password",
            "passwords",
        )
        for ext in (".txt", ".csv", ".json", ".yaml", ".toml", ".xlsx", "")
    ),
    "KUBECONFIG",
    "Token.TXT",
    "Secrets.Csv",
    "WALLET.DAT",
]

ALLOWED = [
    "tokens_per_layer.csv",  # 子串不拦
    "secretion_rate.csv",
    "token_counts.csv",
    "password_strength.py",
    "my_secret_garden.txt",
    "authors.json",
    "shadow_mask.csv",  # 主干不是整词
    "passwd_stats.csv",
    "wallet.data.csv",
    "tokenizer.json",
    "known_hosts_analysis.txt",
    "run1.log",
    # 代码文件：标准库有 `token.py` / `secrets.py`，严格试跑的守卫共用这张表，不能拦
    "token.py",
    "secrets.py",
    "token.cpython-313.pyc",
    "password.py",
]


@pytest.mark.parametrize("name", DENIED)
def test_credential_shaped_names_are_denied(scope, name):
    sc, proj = scope
    got = sc.check(str(proj / name))
    assert not got.ok and got.reason == readscope.REASON_DENIED, name


@pytest.mark.parametrize("name", ALLOWED)
def test_real_data_file_names_are_still_readable(scope, name):
    sc, proj = scope
    assert sc.check(str(proj / name)).ok, name


def test_a_directory_with_such_a_name_is_still_readable(scope):
    sc, proj = scope
    (proj / "tokens").mkdir()
    assert sc.check(str(proj / "tokens")).ok


def test_the_cli_permission_projection_carries_the_new_names():
    names = set(readscope.deny_spec()["names"])
    assert {"kubeconfig", "token", "token.txt", "secrets.csv", "api-key.json"} <= names
