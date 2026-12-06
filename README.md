# OzonHelper 本地桌面客户端

按照 [v3.0 开发文档](ozon-automation-pipeline.md) 实现，Python 3.11+，支持 macOS 本地开发和 Windows 桌面打包。

## 在当前 VS Code 窗口生成安装包

选择 **终端 → 运行任务… → Ozon：生成 Windows 安装包（上传代码）**。快捷键 `Cmd+Shift+B`（Windows 为 `Ctrl+Shift+B`）也会运行该默认构建任务。

任务已连接 `Hjuntian/auto-tools`：首次使用自动安装项目内 GitHub CLI，并提示登录及授权上传工作流；随后连接 Git 元数据、提交并推送当前源码、启动 GitHub Windows 构建、在终端显示进度，成功后下载到 `dist/installer/OzonHelper_Setup.exe`。首次连接不会覆盖本地源码。此任务会提交并上传源码，不会强推远端。

Mac 无法直接使用 PyInstaller 生成 Windows 程序，实际编译运行在 GitHub 的 Windows 构建机。开发、发起构建、查看进度和取回产物均留在当前 VS Code 工作区；首次 GitHub 登录需根据终端提示完成账户授权。

终端等效命令：

```bash
python3 scripts/vscode_build.py build
```

其他任务包括环境检查、首次登录、取回上次安装包、启动客户端、运行离线演示和本地测试。构建中断后可运行“取回上次 Windows 安装包”继续，不必重新上传。失败构建不会被当作成功产物下载。构建记录和 SHA-256 在 `dist/installer/build-info.json`；相同源码成功产物可直接复用，如需强制重新构建，执行 `python3 scripts/vscode_build.py build --fresh`。

首次上传后，GitHub 可能尚未登记工作流。脚本会先检查工作流是否就绪，对注册期间的 HTTP 404 等待重试；明确未触发成功的请求，下次运行 `build` 会继续触发。若是请求超时而结果不确定，则先查找原请求，不盲目重发。尚未触发时不会直接进入下载等待。

构建失败时，脚本会读取 GitHub 的错误注释；runner 未启动也能显示账户锁定等原因。如果提示账号因计费问题被锁定，先在 [GitHub 计费设置](https://github.com/settings/billing) 查看提示，并参考[官方解锁说明](https://docs.github.com/en/billing/how-tos/troubleshooting/locked-account)。脚本会保留锁定状态，避免重复上传或发起无效构建；账户恢复后执行 `python3 scripts/vscode_build.py build --fresh`。脚本不会更改账单、付款方式或订阅。

切换为新账号 `jt96889777-tech` 并继续构建：

```bash
python3 scripts/vscode_build.py switch-account --account jt96889777-tech --build
```

首次在浏览器中用平时的 Google 登录等方式进入新 GitHub 账号，再填写终端生成的设备码并授权。无需在终端提供 GitHub 密码。脚本核对实际账号后，在其名下创建公开的 `auto-tools` 打包仓库，绑定独立的 Git 远程，保留旧 `origin`、代码历史和构建记录，然后继续构建。新仓库保持与原项目相同的公开可见性，标准公共仓库 runner 的使用规则见 [GitHub Actions 计费说明](https://docs.github.com/en/billing/concepts/product-billing/github-actions)。如果同名仓库已存在且非空，脚本停止并提示用 `--repository 新账号/其他空仓库`，不覆盖已有内容。

以后普通 `build` 会自动选回此项目配置的新账号，构建和下载均使用新仓库。VS Code 也提供“切换新账号并生成安装包”任务。账户切换在用户终端执行；本地模拟测试不代表新账号实际授权或 Windows 构建已经完成。

源码上传排除本地环境、凭据文件、运行数据、缓存和已有构建产物。GitHub CLI 使用自身的登录凭据管理，不把登录 Token 写进任务文件。更换仓库时编辑 `.vscode/windows-build.json`，并核实已有 `origin`；程序不会悄悄覆盖不同的远程地址。

代理只作用于本项目打包进程及其 GitHub CLI / Git 子进程，不修改系统设置。可在不上传 Git 的 `.local-data/build-network.json` 中设置 `{"proxy":"http://127.0.0.1:17891"}`，或用 `--proxy` 临时覆盖。诊断与打包命令：

```bash
python3 scripts/vscode_build.py network --proxy 127.0.0.1:17891
python3 scripts/vscode_build.py build --proxy 127.0.0.1:17891
```

端口应为代理客户端的 HTTP/混合端口。诊断会分别报告 DNS、连接拒绝、超时、证书或 GitHub HTTP 限制，不自动关闭证书验证。该本地配置文件无需发给使用软件的人。

流程参考：[VS Code Tasks](https://code.visualstudio.com/docs/debugtest/tasks)、[GitHub CLI workflow run](https://cli.github.com/manual/gh_workflow_run)、[GitHub CLI artifact download](https://cli.github.com/manual/gh_run_download)、[PyInstaller 平台限制](https://pyinstaller.org/en/stable/operating-mode.html)。

## 启动

Mac 首次双击 `setup.command` 安装依赖，再双击 `start.command`。Windows 安装 Python 3.12 后双击 `start.bat`，或使用 CI 构建的安装包。

终端方式：

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
python -m app.main
```

桌面端有工作台、终审与导出、策略与设置三页。默认开启离线演示；实际处理时关闭演示，先配置自己的模型、图床和密钥。

## 本地离线演示

Mac 双击 `demo.command`；也可以运行：

```bash
.venv/bin/python scripts/make_demo.py
.venv/bin/python -m app.main tests/fixtures/dirty_1688_sample.csv \
  --demo --data-dir .local-data --output outputs/demo
```

样本包含七大类目的正常项、关键词豁免、禁售项、重量与尺寸超限、缺重、体积重超限及过期商品。生成器将样本上架日期更新为当天，避免演示随时间失效。

输出 `outputs/demo/`：

- `run_report.xlsx` / `run_report.json`：保留全部商品的状态、过滤原因、提示和定价明细。
- `demo_preview.xlsx`：离线预览，明确标记不可上架。
- 图片位于 `.local-data/cache/images/`；每组含主图、场景图和俄文包装尺寸卡，全部为 **1728×2304（3:4）竖图**。

演示图片为代码绘制的示意图，与商品外观无关；规则模式俄语标题为类目占位文案。它们均不会被自动放行为真实商品。

## 真实服务配置

在“策略与设置”的常用设置直接填写利润、成本边界、服务地址与模型；高级 JSON 编辑完整规则和物流阶梯，二者同步。密钥在独立标签页填写。默认预装七类目、20–200 元、≤10kg、≤200cm、60 天新品时效以及三条示例物流线。费率、汇率和物流报价是开发文档示例值，运营前需按实际合同调整。

1. `providers.llm`：设置 OpenAI Compatible `base_url` / `model`，填写文本 API Key。
2. `providers.vision`：单独设置支持图片输入的模型与视觉 API Key，用于原图分类、文本块分流、图片文字检查。
3. `providers.image`：设置 `volc_ark` 或兼容图生图协议的网关，以及 `gen_model` / `edit_model` / `output_size`。请求使用 `/images/generations` + `image` 引用图字段；不支持该扩展的纯文生图网关需要新增 Adapter。
4. `providers.storage`：设置 S3 Endpoint、Bucket、公网 HTTPS 域名和 Access Key / Secret Key。对象上传后会通过无鉴权 HTTP 读取校验公开访问。
5. `export`：选择卖家后台下载的类目 XLSX 模板。表头自动识别不足时，设置 `column_mapping`、`sheet_name`、`header_row`、`data_start_row`；映射值可用原始表头或 Excel 列字母。程序保留其他工作表和未映射单元格，不推断所有类目的必填属性。
6. 如需 API 建品，设置 `description_category_id`、`type_id`、`attributes` 和独立的 Ozon 密钥。提交前可预检，回执保存在本机 `receipts/`。同一请求已有记录时阻止重复提交，包括超时后状态不明的请求；此时先检查卖家后台。

文本测试执行小型模型请求；视觉测试发送示意图；图像测试只检查鉴权，不产生收费图片；图床测试读取 Bucket 信息，具体写入和公开读权限在上传时校验。Ozon 测试读取类目树。所有测试返回的诊断仅代表对应操作通过。

接口依据：[Ark 图像 API](https://docs.volcengine.com/docs/ark/image-generation-api?lang=en)、[Ozon 自动导入说明](https://dev.ozon.ru/start/294-Avtomaticheskii-import-i-obnovlenie-tovarov-v-Seller-API)、[Ozon type_id 与属性说明](https://dev.ozon.ru/start/334-Ispolzovanie-polia-type-id-v-Seller-API/)。实际模型可用性和类目规则需用账户验证。

## 处理与审核

- 已知重量的商品先规则过滤、物流比价、反向利润验算，再调用 AI。缺重时可先做一次估重并乘安全系数，复用同一次文本增强结果；估重始终待核实，不能直接上架。没有文本模型时不凭空补重量。
- 正则白名单只移除其匹配的文字，不能因为标题含“支架”就豁免带电或 IP 词。独立的硬数值边界不受豁免影响。
- 不把“改写 14+”当作资质证明；积木、模型保留人工资质核实提示。缺日期、缺类目、语义风险及估重均留痕。
- OCR 保留规格数字和计量单位；原中文去除后用内置 DejaVu Sans 精确渲染俄文。缺原厂尺寸图时生成包装规格卡；缺尺寸数据时阻止编造。
- 每张 AI 图进行分辨率、纯色、主图白边及主体比例检查，失败最多重试一次。视觉模型另查文字残留。像素规则不能证明商品外观完全未被模型改变，实际商品需检查图像一致性。
- 按补充需求，主图、场景图、尺寸图与译制副图统一为 3:4。输出尺寸为 1728×2304；对尺寸不一致的原图与生成图等比适配并补白，保留商品和数字，不裁切、不拉伸。OCR 前先把原图规范到统一坐标系；低于最低分辨率的图片仍由质检拦截，不靠放大绕过。原来的正方形图片缓存已失效。
- 标准模式正常项默认勾选、异常置顶。人工确认可核实风险提示和俄语标题，并写入审核记录；演示图、未验证 OCR、估重及缺失图片/物理数据不能通过确认按钮绕过。
- 极速与监听模式仅导出 `ready` 项；没有通过项时仍保存完整复盘报表。没有官方模板时可生成通用列清单，不声称对所有类目均可直接上传。
- 主图、尺寸图、场景图必须都有公网 HTTPS 链接，尺寸图排在附加图首位。
- 缓存按商品规格、模型配置和图像角色保存，支持失败后复用已通过质检的图；切换模型、规格或手动重修使相关缓存失效。

## 目录监听

选择采集导出目录和独立输出目录，开启监听。软件每 0.5 秒检查一次，文件大小和修改时间稳定 2 秒后排队处理；成功生成报告/交付文件且未发生运行错误才归档源表至 `已处理/`。处理期间源表有改写则保留重新处理。单个失败文件不会无限自动重试，重新启用监听可重试。

1688 按钮打开对应类目与价格筛选入口；登录、选择新品排序、采集和导出由用户现有浏览器或插件完成。新品时效由导入的上架日期再次核对。

## 流水线扩展

商品阶段使用 `StageGraph` 做拓扑排序，启动时检查重复名称、缺失依赖和循环依赖。策略中的 `pipeline_switches.disabled_stages` 可以停用 `filter`、`estimate`、`pricing`、`enrich`、`images`、`upload`、`decision`；停用会留下提示，最终交付检查仍阻止缺少必要数据的自动上架。

开发时可注入四类 Provider 与 `TemplateMapper`，也可以在指定阶段前插入独立业务规则：

```python
from app.core.stages import Stage

def supplier_check(product, context):
    if "待查供应商" in product.title:
        product.status = "rejected"
        product.reasons.append("供应商尚未通过审核")

pipeline.insert_stage(Stage("supplier_check", supplier_check, ("pricing",)), before="enrich")
```

## 策略包和本机数据

`.ozonprofile` 为带 SHA-256 完整性校验的 JSON；可导入、拖拽切换和脱敏导出。校验用于发现损坏，不代表可信签名。模板路径是本地路径，分享策略时需同时提供模板并在目标机器重新选择。

运行数据目录：Windows `%LOCALAPPDATA%\OzonHelper\`，macOS `~/Library/Application Support/OzonHelper/`，Linux `~/.local/share/OzonHelper/`。可用 `OZON_HELPER_DATA` 或 `--data-dir` 指定。GUI 输出、配置、缓存均在用户数据目录，安装目录仅存资源。

凭据单独存入 `credentials.json`，不嵌入业务策略。当前采用本机文件隔离，**不是加密保险库**；macOS/Linux 设置为仅用户可读写。导出递归剥离常见密钥字段及 URL 内凭据。分享时仅分享 `.ozonprofile` 和模板，不分享整个数据目录。

## 测试和打包

```bash
python -m pytest -q
# 未安装 pytest 时，核心测试也可由标准库运行：
python -m unittest discover -s tests -v
```

GUI 冒烟测试依赖 PySide6；测试环境可设置 `QT_QPA_PLATFORM=offscreen`。真实云端用 httpx MockTransport 和注入式 Provider 验证协议与完整流水线，不消耗真实 API 配额。

Windows 构建：

```powershell
python -m pip install -e ".[dev]"
python -m pytest -q
python -m PyInstaller --clean --noconfirm packaging/ozon_helper.spec
& "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" packaging/installer.iss
```

构建环境需安装 Inno Setup 6 及简体中文语言文件。`.github/workflows/build-windows.yml` 提供测试、打包及 Artifact 上传，可由 VS Code 任务手动触发或推送版本标签运行。普通源码推送不会额外重复启动一次构建。远程仓库配置为 `Hjuntian/auto-tools`，实际验收记录见下方。

当前实测与未验收项见 [本地验收记录](docs/local-validation.md)。
