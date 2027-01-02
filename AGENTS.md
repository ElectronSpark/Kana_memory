# KanaMemory app

日语学习应用。Python 3.13 + Toga，用 Briefcase 打包到 Android，另有少量 Java/Kotlin。
三个仓库必须同级放置：`app`（本仓）、`corelib`（教学内容）、`builder`（联合构建与验证）。

## 开始前

1. 以用户当前的指令和 `main` 的代码为准。仓内文档里的旧状态描述不代表现状。
2. 先读 `builder/WORKFLOW.md` 的“当前阶段”，按它开工。任务在工作区里做，一次只做一件事。本仓同一时间只允许一个任务修改。开工前看 `git status`，不要覆盖别人未提交的改动。
3. 先读本页的代码地图，再搜索代码。不要从头通读 `docs/`。

## 命令

在 `builder` 目录运行。`$py` 是共用的解释器，缺少，或上次准备没有成功时，按 `builder/BUILD.md` 第 2 步重跑，不用先删除。

```powershell
$py = 'E:\KanaMemory-Build\.venv\Scripts\python.exe'
& $py -B -X utf8 verify.py            # 交付前必跑，三仓一起查，Windows 约 6 分钟，Linux 约 3 分钟
```

开发中可以只跑相关部分，在 `app` 目录运行：

```powershell
& $py -B -X utf8 -m pytest -q -p no:cacheprovider tests/test_kana_rating.py
& $py -B -X utf8 tools/check_architecture.py
```

Linux（云端 agent）的环境准备和命令见 `builder/AGENTS.md`，参数相同。

## 工作流

任务、认领和复核的规则只写在同级的 `builder/WORKFLOW.md`。不要自己找活干，没有明确的任务就先问用户。

**新建任何文件前，先看其中的“文件放哪里”。** 任务用 `workspace.py new` 建工作区，结束用 `workspace.py finish` 清理，不在别处留文件。

## 代码地图

源码在 `app/src/kanamemory/`。

| 要改什么 | 从哪里看起 |
|---|---|
| 启动与页面装配 | `app.py` 的 `KanaMemory` |
| 首页、“继续学习”选哪一步 | `home/`，入口 `study_path_runtime.py`，由 `continue_runtime.py` 的 `decide` 决定 |
| 排程规则（纯规则，无界面） | `arrangement/rules/`，取数在 `sources/`，编排在 `services/` |
| 课程出题 | `learning_questions.py`、`learning_practice_policy.py` |
| 课程判答 | `course_answer_runtime.py`、`course_line/answer.py`、`answer_policy/` |
| 课程进度写入 | `learning_store.py`：`submit` 记录首答，`finalize` 结算评分 |
| 假名进度与 FSRS | `domain.py` 的 `StudyStore`、`kana_practice/` |
| 备份、恢复与旧档转换 | `progress_backup.py`、`record_*.py`、`legacy_*.py` |
| 教材包读取与导入 | `content_pack.py`、`content_library_rules.py`、`content_library/` |
| Android 能力 | `platform_android.py`、仓根下的 `app/native/` |

同名的平铺文件和子包常常并存，例如 `content_library_service.py` 与 `content_library/`。改之前先查调用方，确认实际走的是哪一个。

## 结构规则（由 check_architecture.py 检查）

- 顶层导入不得成环。已有约 500 个模块靠函数内导入互相依赖，这个数字只许减少。
- `arrangement/rules/` 不得依赖界面。`domain.py`、`learning_store.py` 不得新增对界面或 `*_runtime` 的依赖。
- 超过 1,500 行的文件都有行数上限。新逻辑放进对应子包，需要的数据用参数传入。
- 检查失败时修代码，不要调高 `architecture_policy.json` 的上限。确需调整时按 `builder/WORKFLOW.md` 的“合并”一节处理。

## 风险分区

| 区 | 范围 | 做法 |
|---|---|---|
| 红 | 进度写入、备份恢复、旧档转换、排程、判答 | 任务单的“风险区”须写明红。先写能复现问题的失败测试，再改。改数据格式或已有进度的含义，还要单独得到用户同意 |
| 黄 | `app.py`、`learning_ui.py`、教材导入、Android 与原生代码 | 先补覆盖受影响行为的测试 |
| 绿 | 图示、图标、文案、纯展示模块 | 正常修改并跑验证 |

## 测试规则

- 测试用临时目录和合成数据，不读真实学习记录。
- 旧版有 448 个测试文件，能直接通过的 213 个已经恢复。其余的在分支 `archive/main-20261230` 的 `tests/` 下，分类见 builder 的 Issue #3。补测试前先去那里找：
  1. 先取回分支：`git fetch origin archive/main-20261230:refs/remotes/origin/archive/main-20261230`
  2. 再查看文件：`git show origin/archive/main-20261230:<路径>`
- 不得为了通过而删除、跳过或放宽已有测试。认为测试本身错了，单独说明理由，由复核者判断。涉及产品行为取舍时才问用户。
- 修 bug 的提交要包含一个修复前会失败的测试。
- 重构与行为改动分开提交。

## 现行决定

产品决定在 `docs/91-决定索引.md`，以 U22–U28 为最新。其余编号用到时再查。

- **已知冲突**：U25 已取消当天巩固 12 次的上限，但 `arrangement/rules/consolidation.py` 仍有 `MAX_CONSOLIDATION_ATTEMPTS = 12`。在修复前，不要为这个上限新增测试或依赖。

## 文档怎么用

- `docs/05A`–`05D` 讲架构和数据流，写于 1.0.50，与代码不符时以代码为准。
- `docs/00`–`07` 写于 1.0.50，是当时的手册和设计，不保证反映最新版本。
- `clean-source-manifest.json` 记录源码哈希，近期提交都会同步更新它，但仓内没有生成或校验它的工具。改了源码就在交付说明里写明它需要更新，不要手工填哈希。

## 容易踩的坑

- 源文件换行符有混用，Git 不做转换。编辑时保留原有换行符，否则整个文件都会显示为改动。
- 捕获宽泛异常后静默继续的写法已经很多，不要再加。需要降级时记录原因。

## 完成标准

`verify.py` 显示 PASS；说明改了什么、哪些行为变了、哪些没有验证。测试通过不等于真机通过。
可以推送自己的任务分支并开 PR。合并按 `builder/WORKFLOW.md` 的条件进行，不需要用户审代码。签名、装机和发布由用户决定。
