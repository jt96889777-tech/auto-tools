# 本地验收记录

日期：2026-12-06。输入文档：根目录 `ozon-automation-pipeline.md` v3.0；原目录仅有该文档，无已有代码。用户补充：从当前 VS Code 窗口完成打包，使用 `Hjuntian/auto-tools`，修图统一 3:4。

## 已实现

核心数据模型与默认策略、CSV/XLSX 脏数据导入、多格式表头绑定记忆、规则过滤、多物流和双利润定价、文本增强与估重接口、OCR 分流与数字单位保护、俄文排版和尺寸卡、图片质检/重试/缓存、S3 与 Ozon 协议适配、完整报告与模板导出、可插拔阶段 DAG、目录监听、三页 PySide6 源码、常用参数表单与高级 JSON 同步、启动脚本和 Windows CI/安装器配置。

对原文的必要调整：

- 白名单只豁免所匹配文字；禁止一个通用“支架”放行其他带电、液体、侵权风险。
- 不用“14+”改标题替代真实资质核实。
- 缺数据保留未知；无模型时不编造重量、无尺寸时不编造尺寸图。
- 缺重量的估算必须发生在精确定价前；此时复用同一次增强结果，并强制人工实测。
- 离线图为示意，纯规则俄语标题为占位，演示工作簿不可直接上架。
- 西里尔字体使用本机已有的 DejaVu Sans，随附许可，替代文档的可选 Montserrat / PT Sans。
- 用户补充优先于原文的方图规格：成品图统一为 1728×2304（3:4），原图先等比补白后 OCR，生成和译制结果统一尺寸；不裁切或拉伸，旧方图缓存失效。
- 新增 VS Code 默认构建任务和仅用标准库的构建脚本，连接指定仓库，精确匹配源码提交及构建请求，验证成功任务后取回安装包并保存哈希回执。脚本不会把某个“最新构建”误当成本次结果。

## 本机环境限制

系统 `/usr/bin/python3` 为 3.9，低于项目要求。项目 `.venv` 使用本机 Miniconda Python 3.14 创建，复用现有 pydantic/httpx/Pillow，并从本机已安装运行时复制纯 Python 的 openpyxl/et_xmlfile 到虚拟环境，以完成核心测试；未修改原有环境。

终端无法解析 `pypi.org`，安装依赖失败；未获取 PySide6、pytest、boto3、watchdog 和 PyInstaller。S3 适配器在实际使用时延迟导入 boto3；文件夹监听使用标准库稳定性轮询，因此核心测试和离线演示可运行。完整桌面环境仍需在可访问 PyPI 的终端执行 `./setup.command`。

## 验证证据

- `python -m unittest discover -s tests -v`：95 项测试，92 项通过，3 项 GUI 冒烟测试因缺少 PySide6 明确跳过，不计为已通过；完整结果见同目录 `test-results.txt`。本机未执行 pytest 命令。首次连接和账号迁移用真实本地 Git 仓库验证远程与源码被保留；自动化 GitHub 服务测试仍为模拟。
- `python -m compileall -q app scripts tests`：源码编译检查。
- `zsh -n setup.command start.command demo.command`：Mac 启动脚本语法检查。
- 无网络、无依赖安装模式的 editable 安装与 wheel 构建通过；检查 wheel 包含默认策略、西里尔字体与许可。不代表依赖齐全或 Windows 桌面包已构建。
- 22 条生成样本完整离线运行：8 `review`、12 `rejected`、2 `pricing_fail`、0 `ready`、0 `error`。8 组本地图像各含主图、场景图、俄文尺寸图；零通过项符合演示不可上架的放行条件。
- 图片已目视检查：俄文标题、长宽高及包装重量可正常显示，数字未改变。
- 模拟完整云端链路：注入文本/视觉/图像/图床 Provider，仅正常商品成为 `ready` 并导出 HTTPS 图片 URL；非真实服务验收。
- Ozon/S3/图像/文本适配器通过 MockTransport 或注入客户端验证，无真实建品或云端付费调用。

## 尚未验收

PySide6 窗口实际运行及交互、3–5 个真实商品的云端完整链路、真实 Ozon 类目模板必填属性与账户建品结果、Windows 构建流水线和全新 Windows 安装/卸载均未验证。此版本不能宣称文档四阶段全部验收完成。

此前 GitHub 集成能读取仓库，但写入 Git Blob API 返回 `403 Resource not accessible by integration`。用户随后已通过 VS Code 终端完成 GitHub CLI 登录，并成功上传 main 提交 `1e9f3ad92a1fefccf00fa8602dd28708f43a9b53`。首次触发构建返回工作流 HTTP 404；远端内容核对确认文件存在，随后工作流读取返回 `active`，ID 为 `442839744`。证据符合首次上传后的注册延迟。

已修复工作流就绪检查、404 等待重试和失败后恢复：明确未接受的触发会继续触发，不会只等待不存在的产物；网络超时结果不确定时先按原提交和 request_id 查找，避免重复触发。新增六项回归测试。真实 Windows 构建和安装包下载仍待完成，不能把源码上传成功当作构建成功。

用户已成功触发提交 `d34b6be9ef4b72f97678d13ef8f3b9287fb9fbe5` 的真实任务，运行 ID `47633247967`，但 4 秒后失败，job 没有任何步骤或可下载日志。运行摘要 Annotations 明确提示：`The job was not started because your account is locked due to a billing issue.`，用户亦确认相同提示。因此 Windows runner 未启动，代码测试、打包和安装包验收均未进行。新增无日志时读取 check-run 注释的诊断、计费锁定状态及重复构建拦截；解除账户问题后需 `build --fresh` 重新验证。

用户选择改用账号 `jt96889777-tech`，随后已在 VS Code 终端完成浏览器授权、创建公开仓库 `jt96889777-tech/auto-tools` 并上传源码。新增独立构建远程，保留旧 origin 与代码历史，原配置/构建记录已备份；后续构建和下载改用新账号/仓库。已有非空目标仓库不覆盖。五项新增回归测试包含真实本地 Git 迁移检查。该流程使用现有 Google 登录等浏览器方式，无需在终端提供 GitHub 密码。

新账号的真实 Windows 任务 `47634889660`（提交 `ba336cf64bdbe1696291a4f4c2a809dda8d37ee1`）已启动 runner，依赖安装成功，pytest 为 89 项通过、6 项失败。六项失败均为测试文件读写未指定编码，在 Windows 默认 cp1252 下读取 UTF-8 中文或写入中文失败；三项 GUI 冒烟测试在该次 Windows 运行中通过。已为测试的文本文件读写显式指定 UTF-8，并在构建 job 设置 `PYTHONUTF8=1`、`PYTHONIOENCODING=utf-8`。本地将 `Path.open` 未指定编码时模拟为 cp1252，完整执行 95 项测试：92 项通过、3 项 GUI 测试因本机缺少 PySide6 跳过。修复后的 Windows 重跑、PyInstaller 和安装器生成仍待验证。

用户后续提供本地代理 `127.0.0.1:17891`。已写入仅项目使用、Git 忽略的 `.local-data/build-network.json`，并提供 `network` 诊断与 `--proxy` 临时覆盖；仅传递给打包进程及其子进程，不修改系统配置。已验证代理地址解析、环境继承和 DNS/连接拒绝/超时/证书/HTTP 限流诊断。代理的真实可达性尚未确认，需以用户 VS Code 终端诊断结果为准。

云接口、模型和 Ozon 属性存在账户/品类差异，实际接入需填入真实资料。像素质检与 OCR 检查不能证明商品形状、颜色及配件完全一致，正式批量使用前需做文档要求的真实商品验收。
