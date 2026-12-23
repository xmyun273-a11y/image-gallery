# image-gallery · 图片库

给 ComfyUI（特别是跑 Krea2 工作流链的玩家）用的**多工作流选片台**：同一个提示词跑了多条链 / 多个 LoRA / 多个超分版本时，把图按「主题 × 工作流」归组对比；挑中的收藏保存，不满意的标错误原因，最后再清 output。

- 单文件前端（`web/gallery.html`）：无构建、无 CDN、离线可用
- 三种打开方式：**Windows 桌面窗口 exe**、**ComfyUI 自定义节点**、**独立 HTTP 服务**；共用同一套核心逻辑
- 设置页 + 网页目录选择器；配置和状态都是普通 JSON

> 适合谁：一题多链对比、批量出图后要筛图/返工/管理成品的人。
> 不适合谁：一次只跑一条工作流、出图直接下载的人 —— 普通看图用 ComfyUI 自带输出列表就够了。

---

## 界面预览

截图使用演示数据；实际界面颜色来自你的图片本身。

**亮色**

![亮色界面](docs/screenshots/gallery-light.jpg)

**暗色**

![暗色界面](docs/screenshots/gallery-dark.jpg)

---

## 三种打开方式

### 方式 A：Windows 桌面窗口（推荐，双击即用）

双击：

```
app\图片库.exe
```

- 无边框窗口，沿用定制图标；启动时检查 `127.0.0.1:8199`，没服务会自动拉起仓库里的 `gallery_server.py`
- 需要本机有 Python（在 PATH 里，或便携版 ComfyUI 自带的 `python_embeded`）；也可以用环境变量 `IMAGE_GALLERY_PYTHON` 指定 `pythonw.exe`
- 快捷操作：顶部空白拖动、四边/四角缩放、右上按钮最小化/最大化/关闭；`F5`/`Ctrl+R` 刷新页面；`F11` 最大化
- **不要单独把 `app\图片库.exe` 拷走**：旁边的 3 个 DLL 是它的零件，图标也在同目录

### 方式 B：ComfyUI 自定义节点

把整个仓库放到：

```
ComfyUI/custom_nodes/image-gallery/
```

重启 ComfyUI 后打开：

```
http://127.0.0.1:8188/image-gallery
```

`output_dir` 留空时会自动使用 ComfyUI 的 `folder_paths.get_output_directory()`（支持 `--output-directory`）。无需安装依赖。

### 方式 C：独立服务（不启动 ComfyUI 也能看图）

需要 Python 3.8+（Pillow 不是必须；没有 Pillow 时 PNG 尺寸也能读，其它格式档位可能为空）。

```bash
python gallery_server.py
python gallery_server.py --output "D:\ComfyUI\output" --port 8199
python gallery_server.py --config "D:\my-config.json"
```

打开 `http://127.0.0.1:8199/image-gallery`。命令行参数会覆盖配置文件：

| 参数 | 说明 |
|---|---|
| `--config <path>` | 指定 config.json |
| `--output <dir>` | ComfyUI output 目录 |
| `--saved-dir <dir>` | 收藏保存地址 |
| `--save-mode favorites\|copy\|move` | 收藏模式 |
| `--group-by filename\|metadata` | 分组方式 |
| `--state-dir <dir>` | 状态目录（state.json / trash） |
| `--host` / `--port` | 监听地址与端口 |

---

## 首次打开 & 设置页

1. **首次打开**会自动探测 `output` 目录（ComfyUI 插件用 `folder_paths`；独立服务查环境变量 / 相邻目录），并弹出「先选一个收藏保存地址」：
   - 点「选择文件夹…」用网页目录选择器选一个文件夹 → 点「用这个地址」：进入 **复制模式**（`save_mode=copy`），收藏时把图复制到这里
   - 或点「暂不设置（仅收藏标记）」：只记收藏状态，不复制文件（`favorites`）
2. 之后点顶栏筛选旁边的**齿轮（设置）**进入 `/image-gallery/settings`，分三块：
   - **外观**：暗色 / 亮色模式（切换即时生效并写入配置）
   - **图片库路径**：修改图片库显示的文件夹范围（`output_dir`），可网页选择文件夹 / 一键填入自动探测结果
   - **收藏保存地址**：切换 复制 / 移动 / 仅标记，修改保存文件夹；**改了地址且旧地址里还有图时，会弹出「迁移原来的图片？」**，确认后把旧地址图片搬到新地址（保留子目录、重名加 `_N`、相同内容跳过）
3. 顶栏默认视图为**瀑布**（筛选抽屉里顺序：瀑布 / 堆叠 / 拼图）

---

## 功能

- **瀑布视图（默认）/ 堆叠视图 / 拼图视图**：堆叠一个主题一叠（封面向右错开），点开变成整行横幅，所有工作流并排对比；横竖比例自动适配
- **灯箱**：滚轮缩放、拖动平移、←/→ 或 A/D 切图、切图保留缩放与平移、`0/Home` 复位
- **筛选 / 排序**：档位 1k/2k/4k/8k、收藏状态、时间、搜索；最新/最早/名称排序
- **收藏**：卡片悬停 `＋`（已收藏显示 `✓`）、灯箱底栏「收藏」、展开横幅「收藏整组」；已收藏可点击取消（复制模式会把收藏目录里的副本移到回收站，可还原）
- **错误标记**：选原因（多手 / 少手 / 多脚 / 少脚 / 错位 / 其他自填），卡片红色胶囊提示；可选导出 `marks_file` 给外部工具
- **元数据归组**：不改文件名也能按 PNG 里的 ComfyUI `prompt` 自动归组
- **双主题**（暗/亮）、触屏适配、手机下载（`host` 改 `0.0.0.0` 后）
- **删除**：Windows 进系统回收站；macOS/Linux 移到 `state_dir/trash/`

### 界面与动效

- **照片优先的瀑布网格**：默认瀑布视图（也可切堆叠 / 拼图）；卡片 16px 圆角、窄间距；悬停时底部浮出透明渐变操作条（SVG 线性图标）
- **悬浮渐变玻璃顶栏**：54px 高、16px 圆角（与卡片同级曲率）；多层渐变 + `backdrop-filter` 模糊/增饱和 + 内侧高光 + 细描边；暗色纯黑、亮色 `#f5f5f7`，叠加极淡蓝/粉 ambient 光晕
- **抽屉与灯箱**：筛选抽屉弹簧滑入、桌面端网格顺势让位；灯箱滚轮缩放 / 拖动平移 / 切图保留缩放；毛玻璃操作条贴底
- **骨架屏与细节**：缩略图 shimmer 骨架 + 图片淡入；错误标记红色胶囊；iOS 风格确认弹窗
- **页面切换（View Transitions）**：图库 ↔ 设置页走浏览器原生跨文档过渡 —— 两页顶栏共享 `view-transition-name: topbar` 做位置 morph，旧页轻微缩淡出、新页放大淡入（`--ease-out` 曲线）；点击后立即跳转，不再等待手动延迟
- **可访问性**：`prefers-reduced-motion: reduce` 时全局降级/禁用过渡；不支持 View Transitions 的旧浏览器自动退回淡入滑入；表单与按钮保留 `focus-visible` 描边

### 收藏保存模式

| 模式 | 行为 | 适合 |
|---|---|---|
| `copy`（首次选择文件夹后的默认） | 点「收藏」把最高档复制到 `saved_dir`，重名自动加 `_1` | 大多数人：原图留在 output，收藏单独归档 |
| `move` | 把图从 output 移到 `saved_dir` | 想让 output 保持空、收藏直接整理到成品目录 |
| `favorites` | 只在 `state.json` 记收藏状态，不复制不移动 | 只想要收藏筛选、不想多占磁盘 |

- `copy/move` 的「已收藏」按**文件内容**（大小 + SHA1）判定：旧图改名成 `_旧版1` 仍算已收藏；同名新图内容变了不会冒领；取消收藏后变回未收藏
- `favorites` 的「已收藏」按文件身份（文件名 + 大小 + 修改时间）判定：同名被覆盖或旧版改名后旧收藏自动失效
- 状态文件在 `state_dir/state.json`，不会写进 output
- `saved_dir` 不能和 `output_dir` 相同或互相包含（保存设置时会拦截）

### 分组模式

**`filename`（默认）**：按文件名约定分组，推荐命名：

```
{主题}_{工作流}.png        例：走廊回音_L0.png / 走廊回音_L10.png
{主题}_{工作流}_1k.png     同组的不同档位（自动取比例、不重复算张数）
```

内置支持 `L0/L1/L2/L3/S1/S2/S3/23` 与数字旧号（00/13/14/26/11/01/09）映射；`_旧版1` 等后缀保留为独立组。

**`metadata`（适合不改名的 ComfyUI 用户）**：读取 ComfyUI 写入 PNG 的 `prompt` 元数据：

- 主题 = 采样器 `positive` 连线追到的正向提示词（归一化空白；超过 36 字截断并附短哈希防撞）
- 工作流标号 = 模型/LoRA/CLIP/VAE + 采样参数的短哈希（`W` + 4 位十六进制），不同 LoRA 链得到不同标号
- 可用 `workflow_labels` 把标号映射成你习惯的名字
- 没有元数据（非 PNG 或自定义保存节点没写）自动退回文件名解析

---

## 配置 `config.json`

查找顺序（找到第一个就用）：

1. `--config` 参数（独立服务）
2. 环境变量 `IMAGE_GALLERY_CONFIG`
3. 仓库根目录 `config.json`（可把 `config.example.json` 复制改名）
4. 仓库内 `data/config.json`（桌面 exe 写不了用户目录时自动回退到这里）
5. 用户配置目录：Windows `%APPDATA%\image-gallery\config.json`、macOS `~/Library/Application Support/image-gallery/config.json`、Linux `~/.config/image-gallery/config.json`

都找不到时会生成默认配置（并把自动探测到的 output 目录填进去）：优先写用户配置目录；若该目录不可写（如受限环境、便携盘），自动回退写到仓库内 `data/config.json`。设置页的修改也会写回当前生效的配置文件。

`state_dir` 留空时默认用用户配置目录；同样会在不可写时回退到仓库内 `data/`（`state.json`、`trash/` 都放在那里）。

| 字段 | 默认 | 说明 |
|---|---|---|
| `title` | `"图片库"` | 页面标题与左上角名字 |
| `host` | `"127.0.0.1"` | 仅独立服务生效；改 `0.0.0.0` 可供同 Wi-Fi 手机访问（无鉴权，见安全说明） |
| `port` | `8199` | 仅独立服务生效（桌面 exe 固定连接 8199） |
| `theme` | `""` | `""` 跟随系统 / `dark` / `light`；设置页外观会改它 |
| `output_dir` | `""` | 图片库显示的文件夹（ComfyUI output）；留空自动探测；设置页可改 |
| `saved_dir` | `""` | 收藏保存地址；`copy/move` 必填；设置页可改，可触发迁移 |
| `save_mode` | `"favorites"` | `favorites` / `copy` / `move`；首次选择地址后自动设为 `copy` |
| `state_dir` | `""` | 留空 = 用户配置目录（不可写时回退仓库 `data/`）；`state.json` 与 `trash/` 放这里 |
| `group_by` | `"filename"` | `filename` 按文件名约定 / `metadata` 按 PNG 内嵌 prompt |
| `marks_file` | `""` | 可选：把错误标记额外导出成 JSON，给外部工具 / agent 读 |
| `engine_order` | `[]` | 卡片/对比排序优先级，如 `["L0", "L10", "L1"]` |
| `workflow_labels` | `{}` | 工作流标号显示名映射，如 `{"L0": "盲盒", "W1A2": "测试链"}` |
| `setup_done` | `false` | 内部标记：首次打开是否已经问过收藏地址 |

### 错误标记与外部路由

点卡片悬停条 `⚑` 或灯箱「标记」→ 选原因 → 写进 `state.json`。若配置了 `marks_file`，同时导出：

```json
{
  "schema": "gallery-wrong-marks-v1",
  "updatedAt": "2026-12-23T12:00:00+08:00",
  "marks": [
    {
      "key": "l0|走廊回音",
      "theme": "走廊回音",
      "engine": "L0",
      "name": "走廊回音_L0.png",
      "subfolder": "",
      "size": 6065530,
      "mtime": 1797865313,
      "reason": "多手",
      "markedAt": "2026-12-23T12:00:00+08:00"
    }
  ]
}
```

`name + subfolder + size + mtime` 锁定被标记的原图；原图被删除、改名或同名覆盖后标记自动失效并从文件里剔除。

---

## 接口（页面内全部用相对路径，三个入口通用）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/image-gallery` | 主页面 |
| GET | `/image-gallery/settings` | 设置页 |
| GET | `/image-gallery/config` | 前端配置（title / save_mode / group_by / theme / setup_done / engine_order / workflow_labels） |
| GET | `/image-gallery/settings/data` | 设置页数据（路径、是否存在、收藏数量、自动探测结果等） |
| GET | `/image-gallery/browse?path=` | 网页目录选择器：列出子文件夹 / 盘符 |
| GET | `/image-gallery/list?limit=800` | `{ok, files, total, output_dir, saved_dir, save_mode, marks}` |
| GET | `/view?filename=&subfolder=&type=output` | 取图；加 `download=1` 作为附件下载（独立服务 / 桌面壳） |
| POST | `/image-gallery/copy` | `{name, subfolder}`：收藏（按 `save_mode` 复制 / 移动 / 记状态） |
| POST | `/image-gallery/unsave` | `{name, subfolder}`：取消收藏（复制模式把副本移到回收站） |
| POST | `/image-gallery/delete` | `{name, subfolder}`：进回收站 / `state_dir/trash` |
| POST | `/image-gallery/mark` | `{action:"add"\|"remove", key, theme, engine, name, subfolder, reason}` |
| POST | `/image-gallery/setup` | 首次弹窗：`{saved_dir}` 或 `{skip:true}` |
| POST | `/image-gallery/settings` | 保存设置：`{title?, theme?, output_dir?, saved_dir?, save_mode?}`；改收藏地址会返回 `need_migrate/old_saved_dir/new_saved_dir/old_count` |
| POST | `/image-gallery/settings/migrate` | `{from, to}`：把旧收藏地址图片迁移到当前收藏地址 |

`files[]` 字段：`name, subfolder, size, mtime, base, upscaled, saved, w, h, tier, engine`（`metadata` 模式额外带 `theme, theme_id`）。

---

## 桌面窗口（`app/`）

- `app\图片库.exe`：无边框窗口壳（.NET Framework 4.8 + WebView2），沿用定制图标；已用 Amidor 自签名证书签名（公钥在 `app/Amidor-CodeSigning.cer`，本机已导入受信任根/发布者；其它电脑若 SmartScreen 提示未知发布者，可右键 exe → 属性 → 解除锁定，或改用另两种打开方式）
- 自动定位仓库根的 `gallery_server.py`，自动找 Python（`IMAGE_GALLERY_PYTHON` → 便携 ComfyUI / venv 相邻目录 → PATH）
- output 自动探测：`folder_paths` / 环境变量 / 相邻目录 / 固定磁盘浅层扫描 `*\ComfyUI\output`（如 `D:\krea\ComfyUI\output`）
- 页面 -> 窗口消息：拖动 / 缩放 / 最小化 / 最大化 / 关闭 / 跟随主题 / 资源管理器定位
- WebView2 数据目录：默认 `%LOCALAPPDATA%\ImageGallery\WebView2`，没权限时退回 `app\webview-data`
- 重新编译（Windows 自带 .NET 4.8 编译器）：

```bat
cd app
C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe ^
  /target:winexe /platform:x64 /optimize+ ^
  /out:图片库.exe /win32icon:icon.ico ^
  /r:System.dll /r:System.Drawing.dll /r:System.Windows.Forms.dll ^
  /r:Microsoft.Web.WebView2.Core.dll /r:Microsoft.Web.WebView2.WinForms.dll ^
  GalleryApp.cs
```

WebView2 SDK 若丢失，可从 NuGet 下载 `Microsoft.Web.WebView2`，取 `lib/net462` 两个 DLL 与 `runtimes/win-x64/native/WebView2Loader.dll`。

---

## 安全说明

- 默认只监听 `127.0.0.1`，没有登录/鉴权；**不要暴露到公网**。
- 需要手机同一 Wi-Fi 浏览时，把 `host` 改成 `0.0.0.0`；只在可信局域网使用。设置页的目录浏览接口会列出本机文件夹，公网/不可信网络千万不要开放。
- `/view` 与文件操作限制在 `output_dir` / `saved_dir` 内，拒绝 `..` 与绝对路径。
- 删除在 Windows 走资源管理器回收站；其它平台移到 `state_dir/trash/`，不会直接抹掉。

## 已知限制

- 元数据解析按 ComfyUI 默认 `SaveImage` 写入的 `prompt` 结构做启发式提取；自定义节点/外部脚本存的图可能拿不到正向提示词，会退回文件名分组。
- 页面一次最多拉 `limit=800` 张（按修改时间倒序）。
- `copy/move` 内容判重只对「体积撞上」的文件算 SHA1；`saved_dir` 里的收藏副本请保持原样，不要二次压缩/重编码。
- 独立服务与桌面壳默认端口 8199；改 `port` 后请用浏览器访问，桌面 exe 仍连 8199。
- 不含手机网关口令、远程关机等附加件。

## 目录结构

```
image-gallery/
├─ __init__.py           ComfyUI 自定义节点入口（只挂路由）
├─ gallery_server.py     独立 HTTP 服务（默认 8199）
├─ gallery_core.py       共享核心（配置/扫描/收藏/标记/元数据/回收站/设置/迁移/目录浏览）
├─ web/gallery.html      单文件主页面
├─ web/settings.html     设置页
├─ app/                  桌面窗口 exe + DLL + icon.ico + GalleryApp.cs
├─ assets/               定制图标（png / ico）
├─ docs/screenshots/     README 界面截图
├─ config.example.json   配置示例
├─ LICENSE               MIT
└─ README.md
```

## License

MIT © 2026 Amidor（见 [LICENSE](LICENSE)）
