from harness import __version__
from harness.cli import main


def test_package_imports():
    assert __version__ == "0.1.0"


def test_cli_without_command_prints_help(capsys):
    assert main([]) == 0
    assert "harness" in capsys.readouterr().out
