from __future__ import annotations

import asyncio
import csv
import json
import random
import string
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, runtime_checkable

from faker import Faker
from tqdm import tqdm as sync_tqdm
from tqdm.asyncio import tqdm as async_tqdm

from logger import logger


# ==================== 生成策略协议 ====================
@runtime_checkable
class GeneratorStrategy(Protocol):
    """生成策略协议 - 支持自定义生成逻辑"""

    def generate(self, context: dict[str, Any] | None = None) -> Any: ...


# ==================== 核心生成器 ====================
class TestDataGenerator:
    """高性能测试数据生成器 - 基于 Faker 构建"""

    def __init__(self, locale: str = "zh_CN", seed: int | None = None):
        """
        :param locale: Faker 区域
        :param seed: 可复现随机种子；只播种本实例的 RNG（Faker + random.Random），
                     不再调用模块级 ``random.seed()``，避免污染同进程的其他用例/线程
        """
        self.faker: Faker = Faker(locale)
        self.seed = seed
        # 每个实例独立 RNG：两个生成器交错调用也不会互相串随机序列
        self._rng = random.Random(seed)
        if seed is not None:
            self.faker.seed_instance(seed)
        self._strategies: dict[str, GeneratorStrategy] = {}
        logger.info("TestDataGenerator initialized (seed=%s)", seed)

    def reseed(self, seed: int) -> None:
        """重置本实例的随机序列（Faker 与 random_* 一起重置）。"""
        self.seed = seed
        self._rng = random.Random(seed)
        self.faker.seed_instance(seed)

    # ---------- 基础类型生成 ----------
    def random_string(self, length: int = 10, chars: str = string.ascii_letters + string.digits) -> str:
        """生成随机字符串（原生实现，使用实例 RNG）"""
        return "".join(self._rng.choices(chars, k=length))

    def random_int(self, min_val: int = 0, max_val: int = 100) -> int:
        """生成随机整数"""
        return self._rng.randint(min_val, max_val)

    def random_float(self, min_val: float = 0.0, max_val: float = 100.0, decimals: int = 2) -> float:
        """生成随机浮点数"""
        return round(self._rng.uniform(min_val, max_val), decimals)

    def random_bool(self, true_prob: float = 0.5) -> bool:
        """生成随机布尔值"""
        return self._rng.random() < true_prob

    def random_choice(self, choices: list[Any], weights: list[float] | None = None) -> Any:
        """从列表中随机选择"""
        if weights:
            return self._rng.choices(choices, weights=weights, k=1)[0]
        return self._rng.choice(choices)

    # ---------- Faker 增强的业务数据生成 ----------
    def generate_username(self) -> str:
        """生成用户名"""
        return self.faker.user_name()

    def generate_email(self, domain: str | None = None) -> str:
        """生成邮箱地址"""
        if domain:
            username = self.faker.user_name()
            return f"{username}@{domain}"
        return self.faker.email()

    def generate_phone(self) -> str:
        """生成手机号码（根据 locale 自动适配）"""
        return self.faker.phone_number()

    def generate_address(self) -> str:
        """生成地址（自动处理多行 -> 单行）"""
        return self.faker.address().replace("\n", " ")

    def generate_company(self) -> str:
        """生成公司名称"""
        return self.faker.company()

    def generate_job(self) -> str:
        """生成职位"""
        return self.faker.job()

    def generate_credit_card(self) -> dict[str, str]:
        """生成信用卡信息（测试用）"""
        return {
            "number": self.faker.credit_card_number(),
            "provider": self.faker.credit_card_provider(),
            "expire": self.faker.credit_card_expire(),
            "cvv": self.faker.credit_card_security_code(),
        }

    def generate_ipv4(self) -> str:
        """生成 IPv4 地址"""
        return self.faker.ipv4()

    def generate_mac_address(self) -> str:
        """生成 MAC 地址"""
        return self.faker.mac_address()

    def generate_url(self) -> str:
        """生成 URL"""
        return self.faker.url()

    def generate_text(self, max_nb_chars: int = 200) -> str:
        """生成随机文本"""
        return self.faker.text(max_nb_chars=max_nb_chars)

    def generate_sentence(self, nb_words: int = 6) -> str:
        """生成句子"""
        return self.faker.sentence(nb_words=nb_words)

    def generate_paragraph(self, nb_sentences: int = 3) -> str:
        """生成段落"""
        return self.faker.paragraph(nb_sentences=nb_sentences)

    def generate_date_time(
        self, start_date: str = "-30y", end_date: str = "now", tzinfo: timezone | None = None
    ) -> datetime:
        """生成随机 datetime"""
        return self.faker.date_time_between(start_date=start_date, end_date=end_date, tzinfo=tzinfo)

    def generate_date(self, pattern: str = "%Y-%m-%d") -> str:
        """生成格式化日期字符串"""
        return self.faker.date(pattern=pattern)

    def generate_time(self, pattern: str = "%H:%M:%S") -> str:
        """生成格式化时间字符串"""
        return self.faker.time(pattern=pattern)

    def generate_uuid(self, short: bool = False, upper: bool = True) -> str:
        """
        生成 UUID（修复原始错误的核心方法）

        :param short: 是否返回短格式（8位十六进制）
        :param upper: 是否大写
        :return: UUID 字符串
        """
        uuid_str = self.faker.uuid4()
        if short:
            # 移除连字符后取前8位
            cleaned = uuid_str.replace("-", "")
            result = cleaned[:8]
            return result.upper() if upper else result.lower()
        return uuid_str.upper() if upper else uuid_str.lower()

    # ---------- 复杂结构生成 ----------
    @staticmethod
    def generate_dict(schema: dict[str, Callable[[], Any]], count: int = 1) -> dict[str, Any] | list[dict[str, Any]]:
        """根据 schema 生成字典结构"""

        def _gen_one():
            return {key: gen() for key, gen in schema.items()}

        if count == 1:
            return _gen_one()
        return [_gen_one() for _ in range(count)]

    def generate_list(self, item_generator: Callable[[], Any], min_len: int = 1, max_len: int = 10) -> list[Any]:
        """生成随机长度的列表"""
        length = self.random_int(min_len, max_len)
        return [item_generator() for _ in range(length)]

    # ---------- 唯一性约束 ----------
    @staticmethod
    def _validate_unique_fields(schema: dict[str, Callable[[], Any]], unique_fields: list[str] | None) -> list[str]:
        """校验 unique_fields 都存在于 schema 中，返回规范化后的字段列表"""
        fields = list(unique_fields or [])
        unknown = [field for field in fields if field not in schema]
        if unknown:
            raise ValueError(f"unique_fields 中的字段未在 schema 中定义: {unknown}")
        return fields

    @staticmethod
    def _register_unique(
        record: dict[str, Any],
        unique_fields: list[str],
        seen: dict[str, set[Any]],
        lock: threading.Lock | None = None,
    ) -> bool:
        """检查并登记唯一字段；全部未冲突返回 True，否则 False。

        ``lock`` 用于异步批量生成时保护多个工作线程共享的 ``seen``。
        """
        if not unique_fields:
            return True

        def _try() -> bool:
            for field in unique_fields:
                value = record[field]
                try:
                    if value in seen[field]:
                        return False
                except TypeError as exc:
                    raise ValueError(f"unique_fields 字段 {field!r} 的值不可哈希: {value!r}") from exc
            for field in unique_fields:
                seen[field].add(record[field])
            return True

        if lock is None:
            return _try()
        with lock:
            return _try()

    @staticmethod
    def _generate_unique_record(
        schema: dict[str, Callable[[], Any]],
        unique_fields: list[str],
        seen: dict[str, set[Any]],
        max_retries: int,
        lock: threading.Lock | None = None,
    ) -> dict[str, Any]:
        """生成一条记录；唯一字段冲突时重试，超过 ``max_retries`` 抛错"""
        for _ in range(max_retries + 1):
            record = {key: gen() for key, gen in schema.items()}
            if TestDataGenerator._register_unique(record, unique_fields, seen, lock):
                return record
        raise ValueError(
            f"生成唯一记录失败：{max_retries + 1} 次尝试后 unique_fields={unique_fields} 仍有重复，"
            "请增大生成空间或提高 max_retries"
        )

    # ---------- 批量生成（同步）----------
    @staticmethod
    def batch_generate(
        schema: dict[str, Callable[[], Any]],
        count: int = 100,
        show_progress: bool = True,
        unique_fields: list[str] | None = None,
        max_retries: int = 100,
    ) -> list[dict[str, Any]]:
        """批量生成结构化数据（同步）。

        :param unique_fields: 需要保证批内唯一的字段名列表；冲突会重新生成该条记录
        :param max_retries: 单条记录因唯一冲突而重试的最大次数
        """
        fields = TestDataGenerator._validate_unique_fields(schema, unique_fields)
        if max_retries < 0:
            raise ValueError("max_retries 必须 >= 0")
        logger.info(f"Starting batch generation of {count} records (unique_fields={fields})")

        seen: dict[str, set[Any]] = {field: set() for field in fields}
        results = []
        iterable = range(count)
        if show_progress:
            iterable = sync_tqdm(iterable, desc="Generating test data", unit="record")

        for _ in iterable:
            results.append(TestDataGenerator._generate_unique_record(schema, fields, seen, max_retries))

        logger.info(f"Successfully generated {len(results)} records")
        return results

    # ---------- 异步批量生成 ----------
    @staticmethod
    async def batch_generate_async(
        schema: dict[str, Callable[[], Any]],
        count: int = 100,
        concurrency: int = 10,
        show_progress: bool = True,
        unique_fields: list[str] | None = None,
        max_retries: int = 100,
    ) -> list[dict[str, Any]]:
        """异步批量生成数据，真正在线程池中并发执行并限制并发度。

        :param unique_fields: 需要保证批内唯一的字段名列表；冲突会重新生成该条记录
        :param max_retries: 单条记录因唯一冲突而重试的最大次数
        """
        fields = TestDataGenerator._validate_unique_fields(schema, unique_fields)
        if max_retries < 0:
            raise ValueError("max_retries 必须 >= 0")
        if concurrency < 1:
            raise ValueError("concurrency 必须 >= 1")

        logger.info(f"Starting async batch generation of {count} records (concurrency={concurrency})")

        semaphore = asyncio.Semaphore(concurrency)
        seen: dict[str, set[Any]] = {field: set() for field in fields}
        seen_lock = threading.Lock()

        async def _generate_one() -> dict[str, Any]:
            async with semaphore:
                # 生成逻辑是同步的（random/Faker），放进线程池才是真并发
                return await asyncio.to_thread(
                    TestDataGenerator._generate_unique_record,
                    schema,
                    fields,
                    seen,
                    max_retries,
                    seen_lock,
                )

        async def _generate_indexed(index: int) -> tuple[int, dict[str, Any]]:
            return index, await _generate_one()

        # 用下标包装任务：as_completed 按“完成顺序”产出，直接 append 会让返回
        # 顺序随线程调度漂移；按 index 回填后，与 gather/同步 batch_generate 一致。
        tasks = [asyncio.create_task(_generate_indexed(index)) for index in range(count)]
        ordered: list[dict[str, Any] | None] = [None] * count
        if show_progress:
            for future in async_tqdm.as_completed(tasks, desc="Generating async data", unit="record"):
                index, record = await future
                ordered[index] = record
        else:
            for index, record in await asyncio.gather(*tasks):
                ordered[index] = record

        results = [record for record in ordered if record is not None]
        if len(results) != count:
            # 理论上不会发生；显式报错比静默少返回一条记录更容易排查
            raise RuntimeError(f"异步批量生成结果数量异常: 期望 {count}，实际 {len(results)}")

        logger.info(f"Successfully generated {len(results)} records asynchronously")
        return results

    # ---------- 自定义策略注册 ----------
    def register_strategy(self, name: str, strategy: GeneratorStrategy) -> None:
        """注册自定义生成策略"""
        self._strategies[name] = strategy
        logger.debug(f"Registered custom strategy: {name}")

    def use_strategy(self, name: str, context: dict[str, Any] | None = None) -> Any:
        """使用已注册的策略生成数据"""
        if name not in self._strategies:
            raise ValueError(f"Strategy '{name}' not registered")
        return self._strategies[name].generate(context)

    # ---------- 数据导出 ----------
    @staticmethod
    def export_to_json(data: dict | list, filepath: Path, indent: int = 2, ensure_ascii: bool = False) -> None:
        """导出为 JSON 文件"""
        Path(filepath).parent.mkdir(parents=True, exist_ok=True)
        with open(filepath, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=indent, ensure_ascii=ensure_ascii)

        record_count = len(data) if isinstance(data, list) else 1
        logger.info(f"Exported {record_count} record(s) to JSON: {filepath}")

    @staticmethod
    def export_to_csv(data: list[dict], filepath: Path, fieldnames: list[str] | None = None) -> None:
        """导出为 CSV 文件（utf-8-sig 兼容 Excel）"""
        if not data:
            raise ValueError("No data to export")

        if fieldnames is None:
            fieldnames = list(data[0].keys())

        Path(filepath).parent.mkdir(parents=True, exist_ok=True)
        with open(filepath, "w", newline="", encoding="utf-8-sig") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            writer.writerows(data)

        logger.info(f"Exported {len(data)} records to CSV: {filepath}")


# ==================== 使用示例 ====================
# 完整用法见 docs/ 与 README；这里只保留一个最小可运行片段，
# 避免 100 行 demo 占据模块体积、并在导入/静态检查时产生噪音。
if __name__ == "__main__":
    from config import PROJECT_ROOT

    generator = TestDataGenerator()

    # 1) 同步批量生成
    users = generator.batch_generate(
        {
            "user_id": lambda: generator.random_int(100000, 999999),
            "username": generator.generate_username,
            "email": generator.generate_email,
            "phone": generator.generate_phone,
            "is_active": generator.random_bool,
        },
        count=10,
    )

    # 2) 导出
    output_dir = PROJECT_ROOT / "output" / "data_faker"
    output_dir.mkdir(parents=True, exist_ok=True)
    generator.export_to_json(users, output_dir / "users.json")
    generator.export_to_csv(users, output_dir / "users.csv")

    # 3) 自定义策略
    @dataclass
    class SequentialIdStrategy:
        prefix: str = "SEQ"
        counter: int = 0

        def generate(self, context: dict[str, Any] | None = None) -> str:
            self.counter += 1
            return f"{self.prefix}{self.counter:06d}"

    generator.register_strategy("user_seq_id", SequentialIdStrategy(prefix="USR"))

    print(f"生成 {len(users)} 条用户数据 -> {output_dir.resolve()}")
    print(f"序列化 ID 示例: {generator.use_strategy('user_seq_id')}")
