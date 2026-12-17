# computer_use

让 AstrBot 在日常聊天中查看或操作它所在的 Windows 桌面。将「AI 在私聊中的使用方式」设为「自动观察」或「自动操作」后，机器人可以根据对话需要自行调用技能。可以直接这样说：

> 看一下主屏幕上打开了哪些窗口。
>
> 帮我把记事本打开，把「今天的笔记」写进去。
>
> 刚才说的播放器窗口，你帮我切过去。

对话需要看屏幕或操作时，机器人会使用自己的电脑能力，像平常一样用第一人称说她实际看见了什么、做到了哪一步。可在 WebUI 为电脑能力单独配置视觉模型。

## 安装

1. 从 [GitHub Releases](https://github.com/1972124398/astrbot_plugin_computer_use/releases) 下载 ZIP，在 AstrBot WebUI 的插件页面上传。也可将本项目目录 `astrbot_plugin_computer_use` 放到 AstrBot 的 `data/plugins/` 后重载插件。手动安装时可在 AstrBot 的 Python 环境执行 `python -m pip install -r requirements.txt`。
2. 在 AstrBot 的访问控制里设置管理员。在同一账号的私聊里发送 `/cu status`，可以查看电脑模型、桌面状态、显示器编号和会话 ID。
3. 打开 **插件 → computer_use → 配置**，将「AI 在私聊中的使用方式」设为「自动观察」或「自动操作」，并按需要选择「电脑操作模型」。保存并重载插件后，在管理员私聊里直接交代。
4. 如果当前人格限制了工具，开放 `computer_use_task`，并在人格能力中选用插件附带的 `computer-use` Skill。主聊天模型需要支持函数调用，电脑操作模型需要同时支持图像输入和函数调用。电脑模型留空时，由当前会话的聊天模型处理两部分工作。

需要 **Windows 10 1703 或更新版本、AstrBot 4.29.4+（4.x）和 Python 3.12+**。AstrBot 跑在登录桌面时可以直接操作；同机 Windows 服务或「不管用户是否登录都运行」的计划任务，通过桌面助手连接。桌面需要已登录并解锁。Windows UAC 界面和更高权限窗口仍受系统限制。

### AstrBot 在 Windows 后台运行时

用运行 AstrBot 的同一 Windows 账户登录，从解压后的安装包目录执行一次。将示例路径改为 AstrBot 使用的 Python。

```powershell
pwsh -NoProfile -ExecutionPolicy Bypass -File .\install-desktop-helper.ps1 -Python "C:\AstrBot\.venv\Scripts\python.exe"
```

脚本会启动助手，并让它在该账户登录后自启。它通过本机命名管道连接 AstrBot。安装后在私聊发 `/cu status` 或直接请她看看屏幕。宿主是 Docker、Linux 或异机时，本地助手模式不适用。

## 私聊命令

以下示例使用 `/` 作为 AstrBot 的指令前缀。命令名 `cu` 也可写成 `computer_use`。

| 命令 | 作用 |
| --- | --- |
| `/cu` | 显示帮助 |
| `/cu status` | 查自动模式、电脑模型、桌面状态、显示器和会话 ID |
| `/cu start` | 开启鼠标键盘控制，或续期 |
| `/cu start view` | 开启或切换到只读截图 |
| `/cu shot [屏幕编号]` | 将截图发到当前私聊。自动模式可以直接截图，省略编号时截主屏 |
| `/cu stop` 或「停止操作电脑」 | 结束当前桌面会话并暂停自动使用 |
| `/cu resume` | 恢复设置中的自动使用 |

自动模式只在允许的管理员私聊中按需运行，可以连续看图和操作，结束即释放桌面。手动会话默认有效 5 分钟，也可在「自动观察」模式中临时用 `/cu start` 开启控制。桌面同时只接受一项协助。`/cu stop` 会停止当前协助，并暂停自动使用到 `/cu resume` 或插件重载。已提交的输入由 Windows 和当前应用继续处理。

## 插件配置

| 配置 | 默认值 | 用途 |
| --- | --- | --- |
| `enabled` | `true` | 启用桌面技能 |
| `access_mode` | 手动授权 | 可选手动授权、自动观察、自动操作。升级后默认为手动授权 |
| `operator_provider` | 跟随当前会话 | 从 AstrBot 已配置的模型中选择专门看屏幕和操作的模型 |
| `progress_messages` | `true` | 较长操作会把已完成的步骤交给当前聊天模型，由她按原人格发简短进度 |
| `operator_timeout_seconds` | `75` | 单次协助最长时间，也受 AstrBot 主聊天工具超时设置约束 |
| `allow_input` | `true` | 设为 `false` 时仅允许截图 |
| `allowed_sessions` | 空列表 | 可填写一个或多个 `/cu status` 显示的完整会话 ID。留空时接受所有 AstrBot 管理员私聊 |
| `session_minutes` | `5` | 手动授权的有效期，单位为分钟 |
| `preferred_monitor` | `0` | 技能默认使用的显示器，0 为主屏。所选显示器断开时回到主屏 |
| `image_max_side` | `1600` | 返回截图的最长边，单位为像素 |

套用新配置后重载插件。电脑模型会收到桌面目标、本轮用户文字和作为图片附件发送的最新截图。指定独立模型时，主聊天模型收到结果摘要。手动使用底层工具时，AstrBot 可能缓存截图并将输入参数写入工具日志。`/cu shot` 会把截图发到当前私聊。

## 函数工具

`computer_use_task` 接受日常目标，并返回实际截图和输入状态的摘要。默认由模型依照当前授权决定如何看屏幕或操作。也可以指定 `view` 仅查看，或指定 `control` 明确要求键鼠权限。输入后未能核对画面时，机器人会说明当前结果待确认。配置独立电脑模型后，下面两项底层工具在技能内部使用。

`computer_use_observe` 返回显示器列表、截图实际宽高、光标在图中的位置和 `frame_id`。从 `monitor: 1` 开始编号，`0` 代表主屏。`region` 的格式为 `[左, 上, 宽, 高]`，按所选屏幕的原始像素填写。`/cu shot` 的截图只发给当前私聊，可以在模型操作之间独立使用。

`computer_use_act` 每次执行一个动作，使用最新截图。模型在桌面任务中可以省略 `frame_id`，直接调用底层工具时需要传入它。鼠标坐标以返回图片的左上角为原点，插件会处理缩放和裁剪。窗口位置、键盘焦点或显示器布局发生变化时，需要获取新截图。

动作成功后默认返回新截图和新 `frame_id`。可用 `observe_after=false` 只取操作回执。如果输入已经提交但截图失败，工具会提示先重新观察，便于核对结果。长文本分段发送，控件失去焦点时中断并报告已提交的字符数。

自然语言任务中，点击或按键后默认回到同一显示器的全屏截图，模型可以看到界面切换后的结果。耗时任务中，主对话模型会根据已完成的动作和确认过的发现发送进度。超时后，已记录的发现会随结果返回。

| `action` | 参数 |
| --- | --- |
| `move` | `x`, `y` |
| `click`, `double_click` | `x`, `y`，可选 `button`（`left`, `right`, `middle`） |
| `drag` | `x`, `y`, `to_x`, `to_y`，可选 `button` |
| `scroll` | `x`, `y`, `direction`（`up`, `down`, `left`, `right`），可选 `steps`（默认 3） |
| `type` | `text`，换行和制表符会发送 Enter 和 Tab |
| `press` | `keys`，例如 `["ctrl", "a"]`、`["ctrl", "shift", "s"]` 或 `["esc"]` |

[AstrBot 插件开发指南](https://docs.astrbot.app/dev/star/plugin-new.html) · [AstrBot 函数工具](https://docs.astrbot.app/dev/star/guides/ai/tools.html)

## 源码和许可

完整源码采用 [0BSD 许可证](LICENSE)，可自由使用、修改、再分发和商用。可通过 `git archive --format=zip --output=astrbot_plugin_computer_use.zip HEAD` 从任意提交生成本地安装包。
