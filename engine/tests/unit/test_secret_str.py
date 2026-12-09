"""SecretStr / mask_value 的泄露回归测试。

锁住 P0 修复：``visible_end=0`` 时 ``val[-0:]`` 等于 ``val[0:]``，
旧实现会把整串明文追加在星号后面。
"""

from __future__ import annotations

import pytest

from security.secret_str import SecretStr, format_safely, mask_value

PLAINTEXT = "hunter2"


@pytest.fixture()
def secret() -> SecretStr:
    return SecretStr(PLAINTEXT, name="api_key")


def test_str_mask_does_not_leak_plaintext(secret: SecretStr):
    assert str(secret) == "*" * len(PLAINTEXT)
    assert PLAINTEXT not in str(secret)


def test_repr_mask_does_not_leak_plaintext(secret: SecretStr):
    text = repr(secret)
    assert PLAINTEXT not in text
    assert "api_key" in text


def test_fstring_mask_does_not_leak_plaintext(secret: SecretStr):
    assert PLAINTEXT not in f"{secret}"
    # 显式覆盖 str.format()：这是 __format__ 的另一个入口，不能用 f-string 代替
    assert PLAINTEXT not in "{}".format(secret)  # noqa: UP032
    assert PLAINTEXT not in f"{secret:<20}"


def test_format_safely_masks_secret(secret: SecretStr):
    text = format_safely("token={token}", token=secret)
    assert text == "token=" + "*" * len(PLAINTEXT)
    assert PLAINTEXT not in text


def test_mask_visible_end_keeps_tail_only(secret: SecretStr):
    masked = secret.mask(visible_end=2)
    assert masked == "*****r2"
    assert PLAINTEXT not in masked


def test_mask_visible_start_keeps_head_only(secret: SecretStr):
    masked = secret.mask(visible_start=3)
    assert masked == "hun****"
    assert PLAINTEXT not in masked


def test_mask_visible_both_ends(secret: SecretStr):
    masked = secret.mask(visible_start=2, visible_end=2)
    assert masked == "hu***r2"
    assert PLAINTEXT not in masked


@pytest.mark.parametrize(("start", "end"), [(-3, 0), (0, -2), (-1, -1)])
def test_mask_clamps_negative_visibility(secret: SecretStr, start: int, end: int):
    masked = secret.mask(start, end)
    assert set(masked) == {"*"}
    assert PLAINTEXT not in masked


def test_mask_short_value_and_fully_visible_fallback():
    # 长度 >= 1 且未要求可见位：按原长度遮蔽（不泄露内容，长度可见）
    assert SecretStr("ab").mask() == "**"
    assert mask_value("ab") == "**"
    # 要求可见位 >= 长度时（全部可见等价于明文），退化为至少 6 个星号
    assert SecretStr("ab").mask(visible_start=5) == "*" * 6
    assert mask_value("ab", 0, 5) == "*" * 6


def test_mask_value_matches_secret_mask(secret: SecretStr):
    assert mask_value(PLAINTEXT, 2, 2) == secret.mask(2, 2)


def test_mask_value_rejects_non_str():
    assert mask_value(1234) == "******"  # type: ignore[arg-type]


def test_core_semantics_preserved(secret: SecretStr):
    assert len(secret) == len(PLAINTEXT)
    assert bool(secret) is True
    assert bool(SecretStr("")) is False
    assert secret == PLAINTEXT
    assert secret == SecretStr(PLAINTEXT)
    assert secret != "hunter3"


def test_pickle_and_hash_are_blocked(secret: SecretStr):
    import pickle

    with pytest.raises(TypeError):
        hash(secret)
    with pytest.raises(RuntimeError):
        pickle.dumps(secret)


def test_get_returns_plaintext_and_marks_accessed(secret: SecretStr):
    assert secret.is_accessed() is False
    assert secret.get() == PLAINTEXT
    assert secret.is_accessed() is True
