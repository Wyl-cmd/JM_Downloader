"""JM 下载器应用包。

模块划分：
- paths     运行目录与可写性探测
- config    config.json 读写与默认值
- updater   jmcomic 版本检查、wheel 下载/校验/切换
- bootstrap 运行时种子安装、外置库导入与回滚、日志初始化
- jm_service jmcomic 选项构建、下载执行与异常分级
- pdf_service 图片转 PDF
- ui        CustomTkinter 界面
"""

APP_TITLE = "JM下载器"
APP_VERSION = "1.1.0"
