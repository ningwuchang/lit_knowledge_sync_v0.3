# lit_knowledge_sync

文献自动检索、PDF 管理、LLM 结构化摘要与 Obsidian 同步的最小可用框架。

## 安装

```bash
python -m pip install -e .[dev,viewer]
```

## 目录约定（当前默认）

- DB: `data/lit.db`
- Vault: `../vault`
  - PDF: `../vault/pdfs`
  - Notes: `../vault/notes`
  - Template: `../vault/template/Paper.md`

> 如需更改路径，修改 `config.yaml` 与 `config/viewer.json`。

## 配置（config.yaml）

关键字段：
- `storage.sqlite_path`: SQLite 路径
- `storage.pdf_dir`: PDF 目录（建议绝对路径或相对项目路径）
- `storage.obsidian_vault`: Vault 根目录
- `openalex.email`: OpenAlex polite pool 邮箱
- `openalex.api_key`: OpenAlex API key（可选）
- `openalex.filters`: 检索过滤条件
- `llm.provider` + `llm.openai/deepseek`: LLM 配置

环境变量覆盖示例：
```bash
set LIT__OPENALEX__EMAIL=you@example.com
set LIT__LLM__OPENAI__API_KEY=sk-xxx
```

## 主流程

1) **同步 OpenAlex**（会自动下载 `pdf_url` 到 Vault，并写入 `pdf_local_path`）
```bash
lit sync --keyword-group default
```

2) **Viewer 主界面**
```bash
run_viewer.bat
```
- 查看/编辑元数据
- Link PDF（上传或移动）
- Gen MD（LLM → 模板生成）
- Import by DOI/OpenAlex

3) **LLM 生成 Markdown（批量）**
```bash
lit llm run --limit 10
```

## Viewer 入口

- `run_viewer.bat` 启动
- 主界面提供 Sync OpenAlex / Import / Link PDF / Gen MD

## PDF 元数据导入（新功能）

从单篇或会议合集 PDF 解析元数据并入库：
```bash
lit pdf import --path D:\path\to\paper_or_proceedings.pdf
```

可选参数：
- `--source <tag>` 写入 `source_keyword`

## CLI 速查

- `lit sync --keyword-group default`
- `lit pdf scan`
- `lit pdf attach --work-id 1 --path D:\pdfs\paper.pdf`
- `lit pdf import --path D:\pdfs\proceedings.pdf`
- `lit llm run --limit 10`
- `lit doctor --check-network`

## 常见问题

- `llm: api_key missing`: 检查 `config.yaml` 或环境变量
- `pdf_dir: not writable`: 检查目录权限与磁盘空间
- `db: error`: 路径无权限或被占用
- `openalex: error`: 网络代理或 base_url 异常

## 说明

- 同步时只要有 `pdf_url` 就会自动下载并写入 `pdf_local_path`
- `md_path` / `pdf_local_path` 均写入绝对路径
- 模板文件：`../vault/template/Paper.md`
- 提示词文件：`prompts/prompt_v1.txt`（摘要）与 `prompts/prompt_meta_v1.txt`（元数据导入）

