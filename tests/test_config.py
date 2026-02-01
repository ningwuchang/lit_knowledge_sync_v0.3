from lit.config import load_config


def test_load_config_with_env_override(tmp_path, monkeypatch):
    cfg_path = tmp_path / "config.yaml"
    cfg_path.write_text(
        "\n".join(
            [
                'version: "1"',
                "logging:",
                '  level: "INFO"',
                '  file: "./logs/app.log"',
                "  console: true",
                "storage:",
                '  sqlite_path: "./data/lit.db"',
                '  pdf_dir: "./data/pdfs"',
                '  obsidian_vault: ""',
                "topics: []",
                "llm:",
                '  provider: "openai"',
                "  openai:",
                '    api_key: "${OPENAI_API_KEY}"',
            ]
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("LIT__LOGGING__LEVEL", "DEBUG")
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")

    cfg = load_config(cfg_path)
    assert cfg.logging.level == "DEBUG"
    assert cfg.llm.openai.api_key == "test-key"
