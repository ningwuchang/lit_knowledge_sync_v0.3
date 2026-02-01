from typer.testing import CliRunner

from lit.cli import app


def test_cli_help():
    runner = CliRunner()
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "lit_knowledge_sync" in result.stdout
