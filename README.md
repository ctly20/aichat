# 世界系统（World System）

**Windows 本地单机 AI 角色扮演桌面软件**。全中文界面，采用 SQLite 保存本地世界数据，支持 OpenAI 兼容 Chat Completions API。项目仍在持续完善，当前交付的是开发版源代码，不是最终 EXE。

## 当前开发版包含

### 主界面与世界管理
- PySide6 桌面主窗口、聊天区、输入框。
- 左侧世界/对话面板、右侧角色信息面板，可分别折叠。
- 当前世界名常驻显示。
- 世界创建、切换、双击改名；Enter/失焦提交，Esc 取消。
- 新建世界继承当前世界的世界观条目、角色核心设定和已应用插件；聊天、事件、角色动态、关系、好感度、伤势、物品和伏笔重置。
- 白天/黑夜主题并保存选择。

### AI 模型
- OpenAI 兼容 Chat Completions 接口。
- API Key、Base URL、模型 ID、显示名称、温度、最大输出长度、上下文窗口、模型专属系统提示词。
- 多模型启用/禁用、默认模型、聊天界面快速切换。
- JSON 模型配置导入。
- 本地服务预设覆盖 llama.cpp、Ollama、LM Studio、LocalAI、Jan、GPT4All、KoboldCpp、Text Generation WebUI、vLLM、SGLang、llama-box，以及自定义 OpenAI 兼容服务。
- 本地 GGUF 模型文件库：首次使用自动创建 `%LOCALAPPDATA%\\WorldSystem\\models`，也可在设置中自行选择模型文件夹；支持递归扫描 `.gguf` 文件、显示文件大小并将选中文件信息载入模型配置。
- API Key 使用系统凭据库 keyring 保存，不写入 SQLite 明文。
- 连接测试与聊天请求在后台线程运行。

### 角色系统
- 当前世界角色自动结构化提取，低置信度不自动建档。
- 角色核心设定与世界动态分开保存。
- 姓名、分组、年龄、天赋、性格、身份、关系、其他设定。
- 好感度、对主角的看法、关系进度、人设档位、位置、状态、伤势、物品、经历。
- 手动设定优先级高于插件人物卡和自动提取；手动动态字段有锁定标记。
- 角色搜索、分组、最近出现、活跃标记、忽略、删除、合并。
- 双击详情图标编辑；保存只写入当前世界并显示系统同步提示；可手动同步到全局角色库。

### 世界观与事件
- TXT / MD 导入、手动创建、修改世界观条目。
- 硬规则与软背景分开保存。
- 待学 / 已学、单条学习 / 全部学习、已学字数统计（默认 10000 字上限）。
- AI 辅助创作世界观条目。
- 世界状态、事件日志、地点、势力、未解伏笔。
- 世界事件时间线窗口。

### 插件人物卡
- 全局深度定制人物卡模板。
- 角色名、身份、称呼、标题、简介、详细介绍。
- 人设档位列表及各档位详细 JSON 设定。
- 人物卡 JSON 导入、编辑、删除、应用到当前世界。
- 对话测试使用独立测试上下文，不写入正式世界。
- 当前世界的人设档位、好感度和心理状态单独保存。

### 记忆与压缩
- 硬规则、软背景、世界状态、角色动态、插件人设、长期摘要、近期原文分层构建上下文。
- 默认保留最近 12 轮原文；极端上下文压力时缩减为最近 6 轮，完整历史仍保存在数据库。
- 按当前模型上下文窗口估算 Token 和字符数；无专用 Tokenizer 时显示为估算值。
- 75% 起尝试自动压缩；每 20 轮检查一次；旧事件分批压缩，每批最多 8 个。
- 额外压缩先预览再确认；保留原始事件日志和撤销快照。
- 最近 3 个事件、未结束场景、硬规则、角色核心档案和聊天原文不会被事件压缩覆盖。

### 备份
- SQLite 全库备份与恢复。
- 单世界 JSON 导出与导入；导入会创建新世界，不覆盖现有世界。

## 本地模型自动运行
- 首次启动时自动创建 `%LOCALAPPDATA%\\WorldSystem\\models`；也可以在「设置 → 本地 AI 管理」选择已有模型目录。
- 首次启动且尚未配置模型时，软件会提示玩家选择已有模型文件夹；若默认目录内只有一个 GGUF 文件则自动将其设为默认模型，有多个模型时让玩家选择。
- 选择 GGUF 并保存后，软件启动时会自动准备官方 llama.cpp Windows 运行组件、启动本地推理服务，并连接到本机 API；关闭软件时会停止由软件自己启动的服务。
- NVIDIA 电脑会同时下载 CUDA 12.4 服务端和配套 CUDA DLL，优先尝试 CUDA；若 CUDA 不兼容则尝试 Vulkan，最后回退 CPU。支持 Vulkan 的 AMD 或较旧 NVIDIA 显卡也会尝试 Vulkan；没有可用 GPU 后端时使用 CPU。
- 推理运行包在首次使用时从 llama.cpp 官方 GitHub Releases 下载，模型文件不会捆绑进 EXE，也不会自动下载大型模型。玩家需先将 GGUF 放入模型目录，或选择已有模型文件夹。
- llama.cpp 以外的 Ollama、LM Studio、LocalAI、Jan、GPT4All、KoboldCpp、Text Generation WebUI、vLLM、SGLang、llama-box 等服务仍可按预设连接已有实例；这些服务本身不会被软件自动安装。

## 尚需继续完善与验证
- 当前自动状态提取依赖所选模型按 JSON 指令返回；不同模型的结构化遵循能力可能不同。
- 当前 Token 数为通用字符估算，不是每个供应商的精确 Tokenizer 结果。
- 仍需在真实 Windows 环境安装依赖、完成 GUI 实机测试、API 联调、长对话压力测试和 EXE 打包验收。
- 最终交付前还会继续完善错误恢复、模型兼容性、界面细节和数据迁移测试。

## Windows 开发运行
建议 Python 3.11 或 3.12。

```powershell
py -3.11 -m venv .venv
.venv\\Scripts\\activate
python -m pip install --upgrade pip
pip install -r requirements.txt
python main.py
```

## Windows EXE 构建
在 Windows 安装 Python 3.11 或 3.12 后，双击 `build_windows.bat`。脚本会安装依赖和 PyInstaller，并构建：

`dist\\WorldSystem\\WorldSystem.exe`

## 本地数据位置
`%LOCALAPPDATA%\\WorldSystem\\worldsystem.db`

程序本身不要求服务器或账号。调用 AI 时，当前世界的上下文与对话会发送到用户配置的 API 服务商；未配置模型时可离线管理本地世界、角色和世界观。
