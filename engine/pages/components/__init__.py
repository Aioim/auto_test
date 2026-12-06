"""可复用页面组件。

组件与 Page 的区别：组件不拥有独立 URL，而是附着在某个页面上，
通过 page 对象定位内部元素（如登录表单、顶部导航）。

导入示例::

    from pages.components.login_page import login_page
    login_page(page, "admin", "secret")

注意：**不要**在本包 ``__init__`` 里重导出 ``login_page`` 函数 ——
那会把 ``pages.components.login_page`` 这个模块属性覆盖成函数，
``import pages.components.login_page as m`` 或
``importlib.import_module("pages.components.login_page")`` 会拿到函数而不是模块。
"""
