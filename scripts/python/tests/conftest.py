"""Apply the same safety boundary when pytest imports tests as top-level files."""
try:
    from .tmux_isolation import install_suite_guard
except ImportError:  # pytest --import-mode=prepend / direct test directory
    from tmux_isolation import install_suite_guard

install_suite_guard()
