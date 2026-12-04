# JM下载器

一个简单易用的漫画下载和 PDF 转换工具，支持批量下载并自动转换为 PDF。

## 功能

- 输入漫画 ID 下载，多个 ID 用 `/` 分隔（如 `123/456/789`）
- 下载后自动把图片合成为 PDF
- PDF 管理：查看、双击打开、删除 PDF 及原始图片文件夹
- 自动记录日志，下载失败时给出可操作的错误提示
- 支持 jmcomic 上游在线更新，无需重新打包 exe
- 中文/非 ASCII 安装路径下自动修复证书加载问题

## 本次改造要点

1. **jmcomic 外置**：库不再打进 exe，而是放在可写的 `libs/` 目录，每个版本一个子目录。
   首次运行会从内置种子 wheel 离线安装；以后只需下载新的纯 Python wheel 即可升级。
2. **在线更新**：启动后台检查 PyPI/镜像版本，发现新版本显示提示条，点击下载、校验 sha256、
   解压并切换，重启后生效。加载失败会自动回滚到上一版。
3. **修复中文路径下载全失败**：curl_cffi 使用的 libcurl 在 Windows 上无法打开含中文的
   certifi 证书路径（curl error 77）。程序会自动把证书复制到纯 ASCII 目录，并设置
   `CURL_CA_BUNDLE`。
4. **下载可靠性**：请求超时、重试次数、代理、域名覆盖均可配置；API 模式失败可自动回退到
   网页端；部分章节失败会如实提示并继续转 PDF；界面线程安全、下载按钮防连点。
5. **日志**：`logs/app.log`、`logs/jmcomic.log`（滚动保存），并保留 `download_log.txt` 摘要。

## 目录结构

```
main.py              入口（正常启动 + 自检参数）
app/
  paths.py           可写目录、下载目录解析
  config.py          config.json 读写与校验
  ca.py              非 ASCII 路径下的 CA 证书修复
  bootstrap.py       种子安装、外置 jmcomic 加载、回滚、日志
  updater.py         版本检查、wheel 下载/校验/解压/切换
  jm_service.py      JmOption 构建、下载执行、异常分级、网页端回退
  pdf_service.py     图片转 PDF
  ui.py              CustomTkinter 界面
scripts/fetch_vendor.py   构建前下载种子 wheel
tests/                    单元测试与本地假索引工具
vendor/                   种子 wheel（构建产物，已被 gitignore）
libs/                     运行时外置库（已被 gitignore）
logs/                     日志（已被 gitignore）
config.json               运行时配置（已被 gitignore）
```

## 源码运行

要求 Python >= 3.9（开发验证使用 3.10.6）。

```bash
git clone https://github.com/Wyl-cmd/JM_Downloader.git
cd JM_Downloader
python -m venv .venv
# Windows
.venv\Scripts\activate
pip install -r requirements.txt
python main.py
```

首次启动会从 `vendor/` 的种子 wheel 安装 `libs/jmcomic-<版本>/`；没有种子时会提示联网更新。

## 配置

首次运行在程序目录（不可写时为 `%LOCALAPPDATA%\JM_Downloader`）生成 `config.json`：

```json
{
  "update": {
    "auto_check": true,
    "index_urls": [
      "https://mirrors.aliyun.com/pypi/simple/jmcomic/",
      "https://pypi.org/simple/jmcomic/"
    ]
  },
  "client": {
    "impl": "api",
    "retry_times": 5,
    "timeout": 30,
    "proxies": null,
    "auto_fallback_html": true,
    "domains": {"api": [], "html": []}
  },
  "download": {"dir": null}
}
```

- `client.impl`：`api`（推荐）或 `html`。
- `client.retry_times`：单个请求总尝试次数为 `1 + retry_times`。
- `client.timeout`：同步请求超时（秒），同时约束启动时的域名探测。
- `client.proxies`：`null` 使用系统代理；也可填 `127.0.0.1:7890` 或 `{"http": "...", "https": "..."}`。
- `client.domains`：非空时直接使用这些域名，跳过在线域名发现（网络受限时很有用）。
- `download.dir`：下载目录；`null` 表示程序目录，不可写时回退用户目录。

## 更新 jmcomic（无需重新打包）

- 启动后台检查 + 界面提示条；也可在帮助窗口点“检查更新”。
- 只从配置的 HTTPS/HTTP 索引下载 `jmcomic-*-py3-none-any.whl`，校验索引提供的 sha256，
  解压时拒绝绝对路径与 `..`，校验包内版本号后再切换。
- 新版本加载失败会自动回退，并在状态栏与 `logs/app.log` 说明。
- 若未来 jmcomic 新增了二进制依赖（例如 curl-cffi 大版本变更），仅替换 wheel 不够，
  更新会回滚；此时需要执行一次重新打包。

## 打包 exe

```bash
.venv\Scripts\activate
python scripts/fetch_vendor.py          # 下载种子 wheel 到 vendor/
pip install -r requirements-dev.txt
pyinstaller --noconfirm main.spec
```

产物为 `dist/main.exe`。首次运行会在 exe 旁创建 `libs/`、`logs/`、`config.json`，
并从内置种子安装 jmcomic；exe 目录不可写时自动改用 `%LOCALAPPDATA%\JM_Downloader`。

## 自检参数

```bash
main.exe --print-runtime-info info.json   # 写出加载的 jmcomic 版本与路径
main.exe --check-update check.json        # 检查上游版本
main.exe --apply-update update.json       # 检查并安装更新（不启动界面）
main.exe --download-test 422866 DIR out.json  # 实际下载并转 PDF，写出结果
```

## 常见问题

- **所有漫画都下载失败**：先用 `--download-test` 或查看 `logs/jmcomic.log`。
  常见原因是代理/DNS 不可达、地区限制；可配置 `client.proxies`，或把 `client.impl` 改为 `html`。
- **只有部分章节失败**：属于上游/网络抖动，程序会提示失败数量，已下载内容仍会生成 PDF。
- **更新后仍失败**：检查 `logs/jmcomic.log`；如提示缺少模块，说明上游新增了二进制依赖，需要重新打包。
- **想完全离线**：保留 `vendor/` 种子即可首次安装；在线更新失败不影响现有版本运行。

## 致谢

- [jmcomic](https://github.com/hect0x7/JMComic-Crawler-Python) 提供下载能力
- [Pillow](https://python-pillow.org/) 提供图片/PDF 处理
- [CustomTkinter](https://github.com/TomSchimansky/CustomTkinter) 提供界面

## 联系方式

- QQ群：1154539255
- 二群：521292550
- B站主页：<https://space.bilibili.com/397706571>
