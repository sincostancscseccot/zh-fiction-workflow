# 中文小说协作 Skill

`zh-fiction-workflow` 用于在 Codex 中协作写中文小说。它涵盖项目初始化、卷与事件大纲、写章和重写、缓冲区交稿、IF 线改写、作者修订稿拆章，以及网文校订和 AI 导出稿归档。

## 安装到 Codex

把仓库克隆到 Codex 用户技能目录下的 `zh-fiction-workflow` 文件夹。Windows PowerShell 的默认路径如下。

```powershell
git clone https://github.com/sincostancscseccot/zh-fiction-workflow.git "$env:USERPROFILE/.codex/skills/zh-fiction-workflow"
```

macOS 和 Linux 可用以下命令。若设置了 `CODEX_HOME`，使用其下的 `skills` 目录。

```bash
git clone https://github.com/sincostancscseccot/zh-fiction-workflow.git "${CODEX_HOME:-$HOME/.codex}/skills/zh-fiction-workflow"
```

在小说项目里调用 `$zh-fiction-workflow`。例如，发送「用 `$zh-fiction-workflow` 按当前事件纲写下一章，保存版本稿，并把全文副本交到缓冲区」。

## 草稿、缓冲区和定稿

| 目录 | 协作约定 |
| --- | --- |
| 草稿 | AI 负责起草、修订和版本管理。 |
| 缓冲区 | AI 放入与版本稿字节一致的审阅副本。作者在此审阅和修订。AI 对已有稿件的改动、拆章和清理按作者授权执行。 |
| 定稿 | 作者写入和维护。AI 只读核对，并据实际定稿更新进度。 |

已有小说项目使用自己的目录和命名。完整权限表、工作流程和各阶段参考材料从技能入口读取。[查看 SKILL.md](SKILL.md)

## 在浏览器审稿

审稿页是可选的。可以继续直接改 TXT，也可以用 Python 3.9 或更新版本在仓库根目录启动本地审稿页，无需安装第三方依赖。

```text
python scripts/review_buffer.py "<作品目录>"
python scripts/review_buffer.py "<作品目录>" --file "V2-B_听风_v02.txt"
```

第一条命令打开作品的审稿页，第二条直接打开指定的缓冲稿。Agent 改稿交付后默认打开新稿并附上网址，作者可要求跳过。

在「通读」或「看改动」中划选文字、保存批注。审完后点「标记本版已审」，同一事件或章节的新稿就能自动对照这版。每份稿件的批注独立显示，查看旧意见时用右栏「查看历史批注」选原稿。清空缓冲区后，已保存的批注和快照仍保留在作品的审校目录里。[查看审稿页用法与存储位置](references/review-browser.md)

## 拆分修订合稿

脚本需要 Python 3.9 或更新版本。合稿使用 UTF-8 TXT，章节标题形如 `第1章 开篇`。在仓库根目录预检第 1 到第 2 章的合稿可用下面的命令。

```bash
python scripts/split_author_batch.py "修订合稿.txt" --chapters 1-2
```

脚本还可写入新的暂存目录，或逐字节核对已有拆章。[查看拆分用法](references/if-and-split.md)

## 许可证

本仓库以 MIT 许可证发布。[查看许可证](LICENSE)
