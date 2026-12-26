"""Test package: never inherit the operator's tmux socket."""
from .tmux_isolation import install_suite_guard

install_suite_guard()
