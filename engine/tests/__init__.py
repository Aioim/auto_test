"""测试包根

显式声明为包，让 ``tests/unit/test_*.py`` 之间的模块名不会与其它目录里的
同名文件冲突（此前只有 ``tests/unit/__init__.py``，``tests/``、``tests/api/``、
``tests/e2e/`` 都不是包，混合布局容易撞名）。
"""
