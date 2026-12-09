import contextlib
import re
from enum import Enum

from playwright.sync_api import Locator, Page
from playwright.sync_api import TimeoutError as PlaywrightTimeoutError

from logger import logger

# 取"按行分组的表头单元格"，含 colspan/rowspan。必须在页面上下文里执行，
# 只有 DOM 顺序 + 合并信息才能还原真实的列号。
_HEADER_ROWS_JS = """rows => rows.map(row => Array.from(row.cells).map(cell => ({
    text: (cell.textContent || '').trim(),
    colspan: cell.colSpan || 1,
    rowspan: cell.rowSpan || 1,
})))"""


def _build_column_map(headers: list[list[dict]]) -> dict[str, int]:
    """把按行分组的表头单元格还原成 ``列名 -> 1-based 列号``。

    旧实现直接把 ``th`` 的出现序号当列号，遇到 ``colspan``/``rowspan``
    后面所有列都会错位：``<th colspan=2>姓名</th><th>部门</th>`` 会把
    "部门"算成第 2 列（真实是第 3 列），按列名过滤就会查错列。

    同名表头取第一个；空表头不参与映射。
    """
    mapping: dict[str, int] = {}
    # occupied[col] = 该列还有几行被上方 rowspan 占用（0 表示空闲）
    occupied: list[int] = []
    for row in headers:
        column = 0
        for cell in row:
            while column < len(occupied) and occupied[column] > 0:
                column += 1
            try:
                span = max(1, int(cell.get("colspan") or 1))
            except (TypeError, ValueError):
                span = 1
            try:
                row_span = max(1, int(cell.get("rowspan") or 1))
            except (TypeError, ValueError):
                row_span = 1
            key = str(cell.get("text") or "").strip().lower()
            for offset in range(span):
                index = column + offset
                if key and key not in mapping:
                    mapping[key] = index + 1
                if row_span > 1:
                    while len(occupied) <= index:
                        occupied.append(0)
                    occupied[index] = max(occupied[index], row_span)
            column += span
        for index in range(len(occupied)):
            if occupied[index] > 0:
                occupied[index] -= 1
    return mapping


class MatchMode(Enum):
    """文本匹配模式"""

    EXACT = "exact"
    PARTIAL = "partial"
    REGEX = "regex"


class TableHelper:
    """表格/列表操作工具类（同步）"""

    # 只有"没等到元素"才值得重试。PlaywrightError 是超时的基类，把它一起
    # 放进来会让点击超时也重试，删除/提交按钮因此可能被点两次。
    RETRYABLE_EXCEPTIONS = (PlaywrightTimeoutError,)

    def __init__(self, page: Page, default_row_selector: str = "tr"):
        self.page = page
        self.default_row_selector = default_row_selector

    def _apply_text_filter(self, locator: Locator, text: str | re.Pattern, mode: MatchMode) -> Locator:
        """根据匹配模式对定位器应用文本过滤"""
        if mode == MatchMode.REGEX:
            if not isinstance(text, re.Pattern):
                raise TypeError("REGEX 模式下必须提供 re.Pattern 对象")
            return locator.filter(has_text=text)
        elif mode == MatchMode.EXACT:
            # ``Locator.filter()`` 不接受 exact 参数（只有 get_by_text 有）：
            # 旧实现传 exact=True，真实浏览器会直接 TypeError。用锚定正则表达精确匹配。
            return locator.filter(has_text=re.compile(rf"^{re.escape(str(text))}$"))
        else:  # MatchMode.PARTIAL
            return locator.filter(has_text=text)

    def _get_action_locator(self, row_locator: Locator, action_text: str, mode: MatchMode) -> Locator:
        """根据匹配模式获取行内的操作按钮定位器"""
        if mode == MatchMode.REGEX:
            # 简化处理：将字符串编译为正则，假设 action_text 是合法正则表达式
            action = row_locator.get_by_text(re.compile(action_text))
        elif mode == MatchMode.EXACT:
            action = row_locator.get_by_text(action_text, exact=True)
        else:
            action = row_locator.get_by_text(action_text)
        # 行已唯一，同一行内文本重复（如单元格与按钮同字）时取第一个，
        # 避免 strict violation 让点击直接失败
        with contextlib.suppress(Exception):
            if action.count() > 1:
                logger.warning("行内匹配到多个 %r 操作元素，取第一个", action_text)
                return action.first
        return action

    def _header_rows(self, row_selector: str) -> list[list[dict]]:
        """按行读取表头单元格（含 colspan/rowspan）；定位不到返回空列表"""

        def _collect(locator: Locator) -> list[list[dict]]:
            try:
                data = locator.evaluate_all(_HEADER_ROWS_JS)
            except Exception as exc:  # page 关闭 / 选择器非法
                logger.debug("读取表头结构失败: %s", exc)
                return []
            return [row for row in (data or []) if row]

        rows = _collect(self.page.locator(f"{row_selector} thead tr"))
        if rows:
            return rows

        # row_selector 常写成 "#table tbody tr"：沿第一行向上找最近的 table
        table = None
        with contextlib.suppress(Exception):
            table = self.page.locator(row_selector).first.locator("xpath=ancestor::table[1]")
        if table is not None:
            rows = _collect(table.locator("thead tr"))
            if not rows:
                # 没有 <thead> 的表格：表头就是第一行
                rows = _collect(table.locator("tr").first)
            if rows:
                return rows

        tables = self.page.locator("table")
        if tables.count() == 1:
            rows = _collect(tables.locator("thead tr")) or _collect(tables.locator("tr").first)
            if rows:
                return rows
        elif tables.count() > 1:
            logger.warning("页面有多个表格且无法从 %r 定位表头，已放弃列名解析", row_selector)
        return []

    def _column_index_map(self, row_selector: str) -> dict[str, int]:
        """从表头解析 ``列名 -> 1-based 列号``。

        ``label`` 是列名的场景下（如 ``{"name": "张三", "dept": "测试部"}``）
        必须只过滤对应列，否则整行 AND 会被"备注列恰好含相同文字"的行误命中。
        表头不存在时返回空字典，调用方回落到整行过滤。
        """
        return _build_column_map(self._header_rows(row_selector))

    def get_row_locator(
        self,
        search_conditions: dict[str, str | re.Pattern],
        row_selector: str | None = None,
        mode: MatchMode = MatchMode.PARTIAL,
        column_map: dict[str, int] | None = None,
    ) -> Locator:
        """根据多条件获取行定位器。

        ``label`` 优先按列名解析为列号并只过滤该列（表头文本或
        ``column_map`` 提供）；解析不到时才回落到整行文本过滤。
        """
        if not search_conditions:
            logger.warning("查询条件为空")
            raise ValueError("搜索条件不能为空")

        selector = row_selector or self.default_row_selector
        row_locator = self.page.locator(selector)

        resolved_columns = {str(label).strip().lower(): int(index) for label, index in (column_map or {}).items()}
        if any(str(label).strip().lower() not in resolved_columns for label in search_conditions):
            header_map = self._column_index_map(selector)
            for label in search_conditions:
                key = str(label).strip().lower()
                if key not in resolved_columns and key in header_map:
                    resolved_columns[key] = header_map[key]

        for label, value in search_conditions.items():
            column_index = resolved_columns.get(str(label).strip().lower())
            if column_index:
                cell = self.page.locator(f"td:nth-child({column_index})")
                row_locator = row_locator.filter(has=self._apply_text_filter(cell, value, mode))
                logger.debug(
                    "添加列过滤条件：第 %s 列（%s）= %s (模式: %s)",
                    column_index,
                    label,
                    value,
                    mode.value,
                )
            else:
                row_locator = self._apply_text_filter(row_locator, value, mode)
                logger.debug(f"添加过滤条件：{label} = {value} (模式: {mode.value})")

        return row_locator

    def click_row_action(
        self,
        search_conditions: dict[str, str | re.Pattern],
        action_text: str,
        row_selector: str | None = None,
        timeout: float | None = 5000,
        max_retries: int = 3,
        mode: MatchMode = MatchMode.PARTIAL,
        retry_interval: int = 1000,
        column_map: dict[str, int] | None = None,
    ) -> bool:
        """在列表中根据多条件定位行，并点击行内的操作按钮。

        重试只覆盖"行/按钮还没出现"（``wait_for`` 超时）；``click`` 自身
        超时不重试、只执行一次，避免删除/提交类按钮被点两次。
        """
        if not search_conditions:
            raise ValueError("搜索条件不能为空")

        last_exception: PlaywrightTimeoutError | None = None

        for attempt in range(1, max_retries + 1):
            try:
                logger.info(f"尝试第 {attempt} 次点击操作...")
                row_locator = self.get_row_locator(
                    search_conditions,
                    row_selector,
                    mode=mode,
                    column_map=column_map,
                )
                # 条件命中多行时明确报错：Playwright 的 strict violation 只说
                # "resolved to N elements"，排查时看不出是条件范围太宽。
                matched_rows = row_locator.count()
                if matched_rows > 1:
                    raise RuntimeError(
                        f"条件命中 {matched_rows} 行，拒绝点击：{search_conditions}；"
                        "请补充更精确的条件或使用 column_map"
                    )
                action_btn = self._get_action_locator(row_locator, action_text, mode)
                action_btn.wait_for(state="visible", timeout=timeout)
            except PlaywrightTimeoutError as e:
                last_exception = e
                logger.warning(f"⚠️ 第 {attempt} 次尝试失败（可重试）：{e}")
                if attempt < max_retries:
                    self.page.wait_for_timeout(retry_interval)
                continue

            # click() 内部已包含可交互性等待；只尝试一次
            action_btn.click(timeout=timeout)
            logger.info(f"✅ 成功点击：条件={search_conditions}, 操作={action_text}")
            return True

        logger.error("❌ 达到最大重试次数，操作失败")
        raise last_exception or RuntimeError("未知错误导致操作失败")

    def click_row_by_columns(
        self,
        column_conditions: dict[int, str | re.Pattern],
        action_text: str,
        row_selector: str = "tr",
        timeout: float | None = 5000,
        mode: MatchMode = MatchMode.EXACT,
    ) -> bool:
        """基于列索引精确/部分/正则匹配"""
        if not column_conditions:
            logger.warning("列条件为空")
            raise ValueError("列条件不能为空")

        row_locator = self.page.locator(row_selector)

        for col_index, text in column_conditions.items():
            if col_index < 1:
                raise ValueError(f"列索引 {col_index} 无效，应为正数")

            cell_locator = self.page.locator(f"td:nth-child({col_index})")
            cell_locator = self._apply_text_filter(cell_locator, text, mode)
            logger.debug(f"添加列条件：第 {col_index} 列 = {text} (模式: {mode.value})")
            row_locator = row_locator.filter(has=cell_locator)

        action_btn = self._get_action_locator(row_locator, action_text, mode)
        action_btn.wait_for(state="visible", timeout=timeout)
        action_btn.click(timeout=timeout)

        logger.info(f"✅ 成功点击（列匹配）：条件={column_conditions}, 操作={action_text}")
        return True

    def get_row_data(
        self,
        search_conditions: dict[str, str | re.Pattern],
        row_selector: str | None = None,
        timeout: float | None = 5000,
        mode: MatchMode = MatchMode.PARTIAL,
        max_rows: int | None = None,
        column_map: dict[str, int] | None = None,
    ) -> list[list[str]]:
        """获取所有匹配行的单元格文本数据"""
        if not search_conditions:
            logger.warning("查询条件为空")
            raise ValueError("搜索条件不能为空")

        row_locator = self.get_row_locator(search_conditions, row_selector, mode=mode, column_map=column_map)
        row_locator.first.wait_for(state="visible", timeout=timeout)

        count = row_locator.count()
        if max_rows is not None:
            count = min(count, max_rows)

        all_rows_data = []
        for i in range(count):
            cells = row_locator.nth(i).locator("td").all_inner_texts()
            all_rows_data.append(cells)

        logger.info(f"📊 获取到 {len(all_rows_data)} 行数据")
        return all_rows_data

    def verify_row_exists(
        self,
        search_conditions: dict[str, str | re.Pattern],
        row_selector: str | None = None,
        timeout: float | None = 3000,
        mode: MatchMode = MatchMode.PARTIAL,
        column_map: dict[str, int] | None = None,
    ) -> bool:
        """验证行是否存在。

        只要求元素 **attached**（在 DOM 中），不要求 visible：加载中/折叠行
        同样算"存在"，否则"记录已删除"断言会在行被隐藏时假通过。
        只有"超时没等到"才算不存在；页面已关闭、选择器非法等错误必须
        抛出，否则"记录已删除"类断言会在页面没加载时假通过。
        """
        if not search_conditions:
            logger.warning("查询条件为空")
            raise ValueError("搜索条件不能为空")

        row_locator = self.get_row_locator(search_conditions, row_selector, mode=mode, column_map=column_map)
        try:
            row_locator.first.wait_for(state="attached", timeout=timeout)
        except PlaywrightTimeoutError:
            logger.warning(f"⚠️ 行不存在（超时）：条件={search_conditions}")
            return False

        logger.info(f"✅ 行存在：条件={search_conditions}")
        return True

    def count_matching_rows(
        self,
        search_conditions: dict[str, str | re.Pattern],
        row_selector: str | None = None,
        timeout: float | None = 3000,
        mode: MatchMode = MatchMode.PARTIAL,
        column_map: dict[str, int] | None = None,
    ) -> int:
        """统计匹配的行数（超时按 0 处理，其他错误照常抛出）"""
        if not search_conditions:
            logger.warning("查询条件为空")
            raise ValueError("搜索条件不能为空")

        row_locator = self.get_row_locator(search_conditions, row_selector, mode=mode, column_map=column_map)
        try:
            row_locator.first.wait_for(state="attached", timeout=timeout)
        except PlaywrightTimeoutError:
            logger.info(f"📊 匹配行数：0, 条件={search_conditions}")
            return 0

        count = row_locator.count()
        logger.info(f"📊 匹配行数：{count}, 条件={search_conditions}")
        return count


def click_table_row(page: Page, conditions: dict[str, str | re.Pattern], action: str, **kwargs) -> bool:
    """快速点击表格行操作（同步）"""
    helper = TableHelper(page)
    return helper.click_row_action(conditions, action, **kwargs)
