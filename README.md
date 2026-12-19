# 论文原版式中文翻译 · paper-pdf-zh

把英文论文翻成简体中文 PDF，正文可搜索、可复制，图表尽量留在原来的位置。适合读论文、准备组会和对照原文。

## 如何使用

安装后，在支持技能的 Codex 会话中附上英文 PDF，可以这样提出要求。

> 请用 $paper-pdf-zh 把这篇论文翻译成中文版 PDF，保留双栏和页码，图片也按原图翻译成中文。原件保留。

也可以指定一批文件、输出目录、期望术语，或让 Codex 先试译一篇。技能默认允许自动匹配，明确写 `$paper-pdf-zh` 可以区分其他翻译技能。

## 安装

将这个仓库直接克隆到 Codex 的技能目录。如果设置了 `CODEX_HOME`，用它替代下方的 `~/.codex`。依赖装在执行脚本所用的 Python 环境中，建议使用独立环境。已存在同名目录时先检查其中的本地修改。

**Windows PowerShell**

```powershell
git clone https://github.com/everynight31/paper-pdf-zh.git "$HOME/.codex/skills/paper-pdf-zh"
python -m pip install -r "$HOME/.codex/skills/paper-pdf-zh/requirements.txt"
```

**macOS / Linux**

```sh
git clone https://github.com/everynight31/paper-pdf-zh.git "$HOME/.codex/skills/paper-pdf-zh"
python3 -m pip install -r "$HOME/.codex/skills/paper-pdf-zh/requirements.txt"
```

建议使用 Python 3.10+。需要带中文字符的 TrueType 字体。推荐 Noto Serif SC 和 Noto Sans SC 的 TTF 版本，也可指定本地字体。安装后重新打开 Codex 或新建会话，在技能列表中查找“论文原版式中文翻译”。

## 工作方式

| 内容 | 处理方式 |
|---|---|
| 正文与脚注 | Codex 结合上下文翻译。排版脚本将嵌入字体的中文放回原位置，保留分栏和页面尺寸 |
| 流程图与示意图 | 根据原图使用可用的图像编辑工具汉化，核查框、连线、方向与标注 |
| 统计图与表格 | 保留数据、曲线、刻度和表格线，用中文替换说明与标签 |
| 公式与代码 | 优先保持原位，必要时从原页恢复图中精确片段 |
| 完稿检查 | 检查可搜索文字、渲染、页数、尺寸、疑似切字与重叠，根据原文复查后另存中文版 |

Python 脚本在本地排版，不会调用翻译接口或上传文件。翻译由运行技能的助手完成，复杂插图的编辑需要当前环境有可用的图像工具。处理敏感材料前，请确认所用服务适合该材料。扫描页和非常规版式需要人工核对坐标，中文换行和图中文字可能与原稿略有差异。

## 验证安装

在仓库目录运行 `python -X utf8 -B tests/test_workflow.py`。测试使用临时创建的论文样例，覆盖双栏排版、图表标签、公式和代码区域、旋转页、文件改动检测与防覆盖，不需要真实论文或生图额度。首次处理可变中文字体时需要等待字体实例化。同一任务后续试排将复用本地字体缓存。

[技能入口](SKILL.md) · [排版命令与样式](references/layout.md) · [插图汉化与核对方法](references/figures.md)
