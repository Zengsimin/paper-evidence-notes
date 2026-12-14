# 可核验文献笔记

一个供 Agent 使用的科研论文阅读 Skill。按论文自己的章节提纲整理可复用笔记，逐条保留适用条件、原文引句和精确出处。脚本将文献页转成可复核的行号，并对中间笔记做可重复检查。

## 安装与依赖

复制本目录到 Agent 的 Skill 目录。Bohrium 评测环境安装于 `/skills/weekly-skill`。脚本支持 Python 3.8 及以上。TXT、Markdown 用标准库即可。PDF 优先使用 Poppler 的 `pdftotext`（macOS 可用 `brew install poppler`，Debian/Ubuntu 包名为 `poppler-utils`），也支持已安装的 PyMuPDF。无需访问网络或模型 API。脚本、规则和示例由本作品编写，版本 1.0。

## 调用示例

以下两行是接口演示用的自编数据，存为 UTF-8 的 `tiny.txt`。

```text
## Results
On cohort A, the error rate was 12%.
```

从命令行运行，使用 Skill 的实际安装路径。

```bash
python3 scripts/evidence.py index tiny.txt tiny-index.json --id example
python3 scripts/evidence.py find tiny-index.json 'the error rate was'
python3 scripts/evidence.py view tiny-index.json 1
```

把取回的位置与核对后的笔记写入中间文件 `notes.json`。下面是示例输出，实际措辞与字段遵守各个案例要求。

```json
{
  "case_id": "example-case",
  "required_fields": ["result"],
  "claims": [{
    "id": "result-01",
    "field": "result",
    "section": "Results",
    "status": "reported",
    "statement": "队列 A 的错误率为 12%。",
    "boundary": "仅对应队列 A。",
    "evidence": [{
      "source": "example",
      "page": 1,
      "start": 2,
      "end": 2,
      "quote": "On cohort A, the error rate was 12%."
    }]
  }]
}
```

```bash
python3 scripts/evidence.py audit notes.json audit.json tiny-index.json
```

示意摘要为 `{"verified_spans": 1, "issues": {}}`。打开报告可看到校验过的引句、位置和待复核问题。语义复核后把条目及引用转入最终案例 JSON。

## 字段与定位

| 字段 | 写法 |
|---|---|
| `case_id` | 与案例输入一致。 |
| `required_fields` | 在阅读前依据案例填写覆盖检查使用的字段名，允许自定义。 |
| `id`、`field`、`section` | 稳定条目 ID、所属字段、原论文可见章节。可选增加检索词。 |
| `statement`、`boundary` | 一条可引用的笔记及它的范围、假设或证据限制。 |
| `status` | `reported` 为有据的作者报告，`inferred` 为有前提的整理者推断，`conflicting` 为有两处依据的冲突。另有 `not_reported`、`unreadable` 和 `not_applicable`，须说明理由。 |
| `source`、`page`、`start`、`end`、`quote` | 索引的来源 ID、物理页或文本分段编号、起止行和该范围内的逐字引句。行号从 1 开始。引句匹配折叠空白及 Unicode 表现形式后检查。 |

可给补充材料独立建索引并将多个索引传给 `audit`。对于普通 TXT 或 Markdown，`page` 指文本部分，默认全部在第 1 部分，换页符分隔多个部分。记录来源文件名和行号时说明这一口径。PDF 引用在最终结果同时保留章节、物理页和图表编号等可目视回查的标识。索引的行号由抽取工具确定，拿到原 PDF 的读者可以用页号和短引句复核。

## 异常和审查边界

- PDF 文本太少时，索引标记待看页面，用可用 OCR 或页图补查。扫描页、加密或受限文件、图中内容和公式图片需按实际可读性处理。把经人工核对的图片证据放在正式结果中，标明页和具体面板；文本审计报告只包含适合字面核验的条目。
- 长文先建立真实目录，按相关章节和图表收集证据。表格文字错序时回到原页核对行列。可用不同索引 ID 保留人工修订来源，避免同一 ID 指向不同版本。发现新版本后重新建索引，复查受影响锚点。
- 自动审计检查可定位性、重复 ID、必填字段与数字字面。对照同一数字所属的组别、统计口径和方向仍需经过语义核对。经说明的单位转换、数字缩写或推导可产生待查提示；在笔记中保存原值和计算。百分数与百分点单独检查。
