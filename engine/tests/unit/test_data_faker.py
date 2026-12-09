"""P2: TestDataGenerator 的 seed / 唯一字段 / 真异步并发。"""

from __future__ import annotations

import asyncio
import random
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from data.data_faker import TestDataGenerator as DataGenerator


def _run_async(coro):
    """在独立线程里驱动协程。

    全套件运行时，Playwright 的 sync API 会在主线程留下一个 running loop，
    ``asyncio.run`` 会直接报错；单测本身仍应能在任意执行顺序下运行。
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as executor:
        return executor.submit(asyncio.run, coro).result()


def test_seed_makes_random_and_faker_reproducible():
    first = DataGenerator(seed=2026)
    first_faker = [first.generate_username() for _ in range(5)]
    first_random = [first.random_int(0, 1_000_000) for _ in range(5)]

    second = DataGenerator(seed=2026)
    second_faker = [second.generate_username() for _ in range(5)]
    second_random = [second.random_int(0, 1_000_000) for _ in range(5)]

    assert first_faker == second_faker
    assert first_random == second_random


def test_instance_seed_does_not_pollute_global_random():
    """构造/使用生成器不能改变同进程其他代码的全局随机序列。"""
    random.seed(12345)
    expected = [random.random() for _ in range(5)]

    random.seed(12345)
    generator = DataGenerator(seed=999)
    for _ in range(5):
        generator.random_int(0, 100)
        generator.generate_username()

    assert [random.random() for _ in range(5)] == expected


def test_two_instances_with_same_seed_are_independent_and_interleaved():
    first = DataGenerator(seed=42)
    second = DataGenerator(seed=42)

    first_values = []
    second_values = []
    for _ in range(5):
        first_values.append(first.random_int(0, 1_000_000))
        second_values.append(second.random_int(0, 1_000_000))

    assert first_values == second_values
    assert first.random_string(8) == second.random_string(8)
    assert first.random_float() == second.random_float()


def test_reseed_restarts_instance_rng():
    generator = DataGenerator(seed=1)
    first = [generator.random_int(0, 1000) for _ in range(5)]

    generator.reseed(1)
    assert [generator.random_int(0, 1000) for _ in range(5)] == first


def test_batch_generate_async_preserves_input_order_with_progress(monkeypatch):
    """as_completed 按完成顺序返回；慢任务最后完成也不能打乱结果顺序。

    这里把 ``asyncio.to_thread`` 换成受控协程：任务在事件循环里按创建顺序
    取号、按相反顺序完成，从而**确定性地**证明"结果顺序 = 任务下标顺序"
    而不是完成顺序。旧写法依赖真实线程抢全局计数器，线程调度一抖就失败。
    """
    ordinals = iter(range(8))
    completed: list[int] = []

    async def fake_to_thread(_fn, *_args, **_kwargs):
        index = next(ordinals)
        await asyncio.sleep(0.01 * (8 - index))  # 下标越小越晚完成
        completed.append(index)
        return {"value": index}

    monkeypatch.setattr(asyncio, "to_thread", fake_to_thread)

    result = _run_async(
        DataGenerator.batch_generate_async(
            {"value": lambda: 0},
            count=8,
            concurrency=8,
            show_progress=True,
        )
    )

    assert [record["value"] for record in result] == list(range(8))
    # 完成顺序与结果顺序确实相反（否则这个用例证明不了任何事）
    assert completed == list(reversed(range(8)))


def test_dict_generation_uses_instance_rng():
    first = DataGenerator(seed=7)
    first_batch = first.batch_generate({"name": first.generate_username}, count=5, show_progress=False)

    second = DataGenerator(seed=7)
    second_batch = second.batch_generate({"name": second.generate_username}, count=5, show_progress=False)

    assert first_batch == second_batch


def test_batch_generate_deduplicates_unique_fields():
    values = iter([1, 1, 1, 2, 2, 2, 3, 3, 3])
    generator = DataGenerator(seed=0)

    records = generator.batch_generate(
        {"uid": lambda: next(values)},
        count=3,
        show_progress=False,
        unique_fields=["uid"],
        max_retries=10,
    )

    assert [record["uid"] for record in records] == [1, 2, 3]


def test_batch_generate_raises_when_unique_space_exhausted():
    generator = DataGenerator(seed=0)

    with pytest.raises(ValueError, match="唯一记录"):
        generator.batch_generate(
            {"uid": lambda: 1},
            count=2,
            show_progress=False,
            unique_fields=["uid"],
            max_retries=3,
        )


def test_unknown_unique_field_rejected():
    generator = DataGenerator(seed=0)

    with pytest.raises(ValueError, match="未在 schema 中定义"):
        generator.batch_generate({"uid": lambda: 1}, count=1, show_progress=False, unique_fields=["id"])


def test_batch_generate_async_runs_in_real_threads():
    """两个任务必须能同时在各自线程里到达屏障，证明不是 sleep(0) 的假并发"""
    barrier = threading.Barrier(2, timeout=5)
    thread_ids: set[int] = set()
    lock = threading.Lock()

    def generate():
        with lock:
            thread_ids.add(threading.get_ident())
        barrier.wait()
        return 1

    result = _run_async(
        DataGenerator.batch_generate_async({"value": generate}, count=2, concurrency=2, show_progress=False)
    )

    assert len(result) == 2
    assert len(thread_ids) == 2


def test_batch_generate_async_deduplicates_unique_fields():
    counter = iter(range(10))
    result = _run_async(
        DataGenerator.batch_generate_async(
            {"uid": lambda: next(counter)},
            count=5,
            concurrency=3,
            show_progress=False,
            unique_fields=["uid"],
        )
    )

    assert len({record["uid"] for record in result}) == 5
