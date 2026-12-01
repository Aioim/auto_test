"""
可复用页面组件

组件与 Page 的区别：组件不拥有独立 URL，而是附着在某个页面上，
通过 page 对象定位内部元素（如登录表单、顶部导航）。

导入示例::

    from pages.components.login_page import login_page
    login_page.fill_username(page, "admin")
"""
from pages.components.login_page import login_page

__all__ = ["login_page"]
