# ⚡ 电力系统仿真工作台（PFBench）

一套**独立、免费、可脚本化**的电力系统仿真平台，使用 [pandapower](https://www.pandapower.org/) 作为计算内核，
界面与工作流参考 DIgSILENT PowerFactory 的常用操作（工程 / 电网 / 算例 / 建模 / 计算 / 结果 / 单线图 / 报告）。

- 运行环境：Windows x64，Python 3.12（已随平台安装在 `.\Python`）
- 计算内核：pandapower 3.5.6（BSD-3 许可）
- 界面：Streamlit 本地网页，中文
- 完全离线运行，不依赖任何商业软件或其许可

---

## 界面预览

![工作台](docs/screenshots/dashboard.png)

界面采用柔和日光工作台主题：低饱和浅色背景、清晰层次和高对比文字，适合长时间阅读；登录后先进入欢迎页，**一键体验**会打开 IEEE 9 示例并运行潮流；随后进入带项目状态、运行控制台、工程快照和功能地图的「工作台」。结果页提供越限清单、明细表与电压/负载率图表。

首次使用请阅读 [用户指南](docs/USER_GUIDE.md)；当前登录账号由管理员发放。

---

## 一、快速开始

1. 双击 **`启动平台.bat`**（或 `start.bat`）；
2. 浏览器打开 <http://127.0.0.1:8501>，输入管理员分配的本地账号（当前部署已启用多用户认证）；
3. 首次使用直接点击「⚡ 一键体验：打开 IEEE 9 并运行潮流」，或从侧栏打开示例/新建工程；
4. 在「计算」页调整算例并运行，在「结果」「单线图」「报告」页查看；
5. 在「高级分析」页做时序、N-1、保护配合、方案对比；在「新能源接入」页建模光伏/风电/储能/充电站并评估接入。

命令行方式：

```powershell
cd <PFBench 仓库目录>
.\.venv\Scripts\python.exe -m pfbench.cli info
.\.venv\Scripts\python.exe -m pfbench.cli demo --template "IEEE 9 节点"
```

运行自动化回归测试（覆盖潮流/短路/时序/N-1/保护、SOCP/SDP/MISOCP、检修/AVC、界面流程、策略迁移与工程化接口/校验/日志）：

```powershell
.\.venv\Scripts\python.exe ci_tests.py                 # 全量
.\.venv\Scripts\python.exe ci_tests.py --group core    # 核心计算
.\.venv\Scripts\python.exe ci_tests.py --group ui      # 界面流程
.\.venv\Scripts\python.exe ci_tests.py --group policy  # 策略迁移
.\.venv\Scripts\python.exe ci_tests.py --group engineering  # 工程化接口/校验/日志
.\.venv\Scripts\python.exe ci_verify.py                 # 本地矩阵验证（读取工作流并运行全部组）
```

当前全量回归共 176 个测试；覆盖率门禁为 75%，本版本实测约 78%。本地质量检查：

```powershell
.\.venv\Scripts\python.exe -m pip install ruff mypy pre-commit
.\.venv\Scripts\python.exe -m coverage run ci_tests.py
.\.venv\Scripts\python.exe -m coverage report
pre-commit run --all-files
```

CI 工作流在 Windows/Linux 上按 `core`、`ui`、`policy`、`engineering` 四组并行执行，并包含覆盖率门禁、质量检查（ruff/mypy）、依赖审计、Bandit 和秘密扫描任务。仓库已公开，并对 `main` 启用了必需检查、管理员同样受约束的分支保护和 PR 流程。

启动时日志同时写入文本文件 `output/logs/pfbench.log` 与 JSONL 结构化日志 `output/logs/pfbench.jsonl`。结构化日志支持检索：

```powershell
.\.venv\Scripts\python.exe -m pfbench.cli logs --level ERROR --event calc_failed --limit 20
.\.venv\Scripts\python.exe -m pfbench.cli logs --query 检修 --logger pfbench.maintenance
.\.venv\Scripts\python.exe -m pfbench.cli logs --request-id ui-xxxxxxxx
```

日志记录包含 `request_id` 字段（从界面、CLI 或 API 调用自动生成并贯穿一次操作），检索时支持 `--request-id`，并会自动读取 `.jsonl.1/.jsonl.2/.jsonl.3` 轮转备份。界面新增「日志」标签页，可按关键字、级别、事件、请求 ID、轮转备份进行检索。

远程集中采集通过环境变量配置（异步 HTTPS POST JSON）：

```powershell
$env:PFBENCH_REMOTE_LOG_URL = "https://logs.example.com/ingest"
$env:PFBENCH_REMOTE_LOG_TOKEN = "your-access-token"
$env:PFBENCH_REMOTE_LOG_CA = "C:\path\to\ca.crt"
.\.venv\Scripts\python.exe -m streamlit run ui\app.py
```

每条远程日志包含 `time`、`level`、`logger`、`message`、`request_id` 及 `event` 等业务字段；配置令牌时自动附加 `Authorization: Bearer <token>`；未配置地址时仅写本地文件。

仓库还提供一个仅依赖 Python 标准库的接收端 [tools/log_receiver.py](tools/log_receiver.py)，默认仅监听本机，使用 `--certfile/--keyfile` 时启用 HTTPS，支持 Bearer token 校验、`/health` 健康检查和 JSONL 轮转落盘。由 `tools/service_watchdog.ps1` 守护接收端与界面（受控私有网络中监听 0.0.0.0 并加载 CA 签发的服务器证书）；当前部署通过 SYSTEM 开机计划任务启动：

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\tools\start_log_receiver.ps1
```

运行配置的 token 与 CA 路径保存在 `output\remote_log_token.txt` 和 `output\remote_logs\tls\ca.crt`，这些文件均不应提交到仓库。客户端必须信任 CA；远程接收端建议保持私有网络和防火墙限制。运维细节见 [docs/OPERATIONS.md](docs/OPERATIONS.md)。

服务守护与指标：`tools/service_watchdog.ps1` 由 SYSTEM 开机计划任务启动，检查 8501/9500 端口与健康状态，并在服务退出或连续健康检查失败时重启；它每轮调用 `tools/health_monitor.py` 写入 `output/logs/ops_health.jsonl`，异常写入 `ops_alerts.jsonl` 并可配置 `PFBENCH_ALERT_WEBHOOK`。日志敏感字段会脱敏，轮转日志默认保留 30 天（`PFBENCH_LOG_RETENTION_DAYS`）。需要临时对外暴露界面时，可设置 `PFBENCH_UI_ACCESS_TOKEN` 启用访问令牌门禁。

多用户访问：设置 `PFBENCH_AUTH_REQUIRED=1`（或由启动脚本读取 `output/auth_config.json`）后，界面要求本地用户名/密码；用户与角色保存在 `output/users.json`，密码使用加盐 PBKDF2-HMAC-SHA256。角色为 `admin` / `operator` / `viewer`，`viewer` 为只读。管理员可在侧栏创建用户，也可用 [tools/manage_users.py](tools/manage_users.py) 管理。当前本机已启用认证；初始账号由管理员创建，登录后可在侧栏修改密码，也可用上述 CLI 管理账户。

安全防护：Pillow 13.0.0 的 ImageMath CVE-2026-137940 上游已合并但尚未发布；PFBench 在包导入时禁用未使用的 ImageMath 求值入口。上游发布修复版后升级 Pillow 并移除该防护。24/7 运行可由管理员执行 `tools/install_service_task.ps1` 注册 SYSTEM 开机计划任务，替代用户登录会话中的 watchdog；本机已安装并验证平台和接收端运行在 SYSTEM 会话中。

---

## 二、目录结构

```
<PFBench>\
├─ Python\                自带 Python 3.12.10 解释器
├─ .venv\                 虚拟环境（pandapower / streamlit / openpyxl / lxml …）
├─ pfbench\               平台核心包
│  ├─ core.py             工程、电网、算例数据层；表格 ⇄ pandapower 网络
│  ├─ engine.py           潮流 / 短路 / 最优潮流；结果与越限
│  ├─ timeseries.py       8760h 时序仿真（负荷/光伏/风电曲线）
│  ├─ n1.py               N-1 静态安全扫描
│  ├─ protection.py       过流保护配合校核（IEC 60255）
│  ├─ compare.py          两次计算/两个工程的差异对比
│  ├─ geo.py              地理接线图、坐标导入、GeoJSON 导出
│  ├─ io_formats.py       CSV 工程包、pandapower JSON、CGMES 导入
│  ├─ report.py           Excel、HTML 报告导出
│  ├─ diagram.py          单线图绘制（电压着色、中文标注）
│  ├─ templates.py        标准算例模板（IEEE 5/9/14/30/39/57/118）
│  ├─ labels.py           中文标签与元件表结构
│  ├─ network.py          网络可行性：储能注入裕度与调度校核
│  ├─ renewable.py        新能源统计与出力/电量指标
│  ├─ maintenance.py      检修排程、操作票与班组/人员分配
│  ├─ maintenance_basic.py 基础检修排程
│  ├─ maintenance_skills.py 技能解析与班组/个人技能继承
│  ├─ maintenance_individuals.py 个人级排班与交接协助
│  ├─ maintenance_multi.py 跨班组多技能操作票
│  ├─ maintenance_slots.py 分时人数操作票与交接排程
│  ├─ maintenance_two_stage.py 两阶段个人级排程
│  ├─ maintenance_inputs.py 检修排班输入与高级参数校验接口
│  ├─ optimize.py         储能优化调度（LP/滚动/随机/MPC）与策略对比
│  ├─ optimize_scenarios.py 场景生成/削减与价格辅助
│  ├─ renewable_integration.py 新能源接入容量、场景影响与资产汇总
│  ├─ avc.py              多场站无功电压协调（灵敏度+最小二乘）
│  ├─ socp.py             多场景/联合/最小峰值等通用 SOCP 接口
│  ├─ socp_distflow.py    DistFlow SOCP 求解器
│  ├─ socp_sdp.py         SDP 环网求解器
│  ├─ socp_misocp.py      机会约束/共享储能/峰值割/PWL MISOCP
│  ├─ solver_adapter.py   求解器适配、三级策略、密钥与证书校验
│  ├─ certificates.py     证书/KKT 残差辅助接口
│  ├─ peaks.py            峰值曲线、容量灵敏度和自适应误差界
│  ├─ cut_pool.py         PWL 割平面池持久化与版本迁移
│  ├─ paths.py            输出/工作区路径与环境变量配置
│  ├─ auth.py             本地多用户/角色存储（PBKDF2）
│  ├─ runtime_guard.py    Pillow ImageMath 运行时防护
│  ├─ logging_utils.py    统一日志配置（文本/JSONL、请求 ID 与集中检索）
│  └─ cli.py              命令行入口
├─ ui\app.py              Streamlit 主界面
├─ ui\dashboard.py        工作台与欢迎页
├─ ui\theme.py            柔和日光主题与视觉组件
├─ ui\renewable_panel.py  光伏/风电/储能/充电站建模与接入分析
├─ ui\parsers.py          界面文本解析辅助函数
├─ ui\session.py          界面会话与工程打开/创建/保存
├─ ui\advanced_panel.py   高级分析面板（时序/N-1/保护/对比/优化/AVC）
├─ ui\maintenance_panel.py 高级分析中的检修排班控件
├─ ui\formatting.py       界面表格数字格式辅助
├─ ui\io_panel.py         界面导入/导出面板
├─ ui\log_panel.py        界面日志检索面板
├─ workspace\             工程库（每个工程一个文件夹：project.json + net.json）
├─ output\                导出的报告、图片、CSV/GeoJSON
├─ examples\脚本示例.py    Python 脚本接口示例
├─ start.bat / start.ps1  启动界面
├─ setup.ps1              重建虚拟环境
├─ requirements.txt       运行时依赖清单（pip freeze）
├─ requirements-ci.txt    CI 依赖清单
├─ constraints-ci.txt     CI 依赖版本约束
├─ LICENSE                MIT 许可证
├─ .pre-commit-config.yaml 本地代码规范钩子
├─ pyproject.toml         Python 打包元数据
├─ CHANGELOG.md            版本变更记录
├─ CONTRIBUTING.md         贡献指南
├─ SECURITY.md             安全策略
├─ THIRD_PARTY_NOTICES.md  第三方许可说明
├─ docs\                  架构、运维、已知限制和交付检查清单
├─ tests\                 策略、核心数值、优化、界面与工程化回归测试
├─ ci_tests.py            全量回归测试入口
├─ ci_verify.py           本地 CI 矩阵验证入口
├─ ci_policy_regression.py 策略专项回归入口
├─ tools\
│  ├─ log_receiver.py     集中日志接收端（Bearer token/TLS/JSONL）
│  ├─ start_log_receiver.ps1 日志接收端启动脚本
│  ├─ start_platform.ps1  界面后台启动脚本
│  ├─ service_watchdog.ps1 服务守护（SYSTEM 任务/健康检查）
│  ├─ health_monitor.py   健康指标与告警
│  ├─ secret_scan.py      仓库密钥扫描
│  ├─ manage_users.py     本地用户管理 CLI
│  ├─ harden_acls.ps1      收紧本机目录/密钥文件 ACL
│  └─ install_service_task.ps1 注册 SYSTEM 开机计划任务（需管理员）
└─ .github\
   ├─ workflows\regression.yml  GitHub Actions 自动回归
   ├─ workflows\release.yml    标签触发的构建与发布
   └─ dependabot.yml            依赖与 Action 更新
```

---

## 三、基础功能

### 1. 建模
母线、线路、变压器、负荷、发电机、新能源、**储能**、**充电站**、外部电网（含短路容量、R/X）、并联补偿、开关。
表格可直接编辑、增删行；点「应用修改并重建电网」后写入工程并保存。

### 2. 储能与逆变器无功控制
- **储能**：功率、容量（MVA）、电量（MWh）、初始 SOC、**充/放电效率**；单线图以紫色 `ESS` 方块显示；
- **时序调度**：低负荷充电、高负荷放电，按功率/电量/SOC/效率约束，输出充放电量、损耗与 SOC 曲线；
- **无功控制**（新能源场站）：定无功、定功率因数、**Q(U) 下垂**（参考电压、下垂系数、无功上下限、
  **电压死区**、**无功爬坡**）；
- Q(U) 在潮流、N-1、对比与时序中逐时段迭代生效，时序中受爬坡速率约束；
- 报告新增「储能结果」「储能统计」工作表/章节。

### 3. 计算
- **潮流**：牛顿-拉夫逊（nr）、前推回代（bfsw）、高斯-赛德尔（gs）、快速解耦（fdbx）；
- **短路**：IEC 60909，三相/两相/单相，最大/最小，可选冲击电流 ip、热稳定 ith；
- **最优潮流**：发电成本最小。

### 4. 结果与报告
母线电压/相角、支路负载率、电流、损耗；电压越限/过载清单；
单线图（电压红绿着色）；Excel（多工作表）与 HTML（内嵌单线图）报告。

---

## 四、新能源与充电站接入

顶部「新能源接入」标签页提供：

1. **资产建模**：集中管理光伏/风电（PV/WP）、储能和充电站；支持表格编辑和快速添加表单。
2. **接入容量**：对选定母线增加 PV/风电/充电负荷，二分搜索满足电压、设备负载率和可选反向送电限制的最大接入容量；支持全母线扫描。
3. **接入影响**：按倍数缩放光伏、风电、充电站和常规负荷，评估最低/最高电压、最大负载率、反向送电和越限项。

充电站按 `单桩功率 × 充电桩数 × 同时率` 计算接入负荷，并据此生成无功和 pandapower 负荷；模型会随工程保存，并参与常规潮流和其他分析。

![新能源接入](docs/screenshots/renewable.png)

## 五、高级分析

### 1. 时序仿真（8760h）
- 生成典型年曲线：日双峰负荷、周末降低、光伏正弦、风电平滑随机；
- 可选 24h / 168h / 8760h，步长 1/2/4/6 h（全年逐时约 5 分钟，建议步长 4~6）；
- 输出：总用电量、总网损、网损率、电压包络、负载率持续曲线、越限时段数；
- 光伏/风电按 `sgen` 的 `type` 或名称识别，其余新能源按负荷系数缩放。

### 2. N-1 扫描
逐个停运线路/变压器（可选发电机、可选**新能源脱网**），记录是否收敛、最低电压、越限母线数、
最大负载率、过载支路数；新能源脱网还会记录**损失出力(MW)**，按严重度排序并导出 CSV。

### 3. 保护配合
- IEC 60255 反时限（SI/VI/EI/LTI）；
- 定值 `Is = 倍数 × 额定载流`，短路电流取自三相短路支路结果；
- 按距电源层级自动分级 TMS（靠近电源延时更长），校核上下级时间级差；
- 输出线路整定表与配合校核表，标出不满足项。

> 说明：这是**过流保护整定的简化校核**，不含方向元件、距离保护、重合闸与 CT 饱和等因素。

### 4. 新能源统计
- 单时刻（潮流）：场站数、光伏/风电装机、出力、无功、瞬时渗透率；
- 时序（8760h/168h/24h）：理论发电量、实际发电量、利用小时、弃电、电量渗透率；
- 自动写入 Excel/HTML 报告的「新能源统计」「新能源时序统计」工作表/章节。

### 5. 优化调度与经济性
- 储能线性规划调度（HiGHS）：电价套利、削峰或**多目标**（套利 + 削峰权重 + 循环寿命惩罚），
  约束 SOC/功率/效率，可选上网功率上限；
- **滚动优化**：每 6 小时用未来 24 小时重新优化，只执行前 6 小时，贴近日前滚动调度；
- **预测误差场景**：AR(1) 乘性扰动生成 N 个负荷/光伏/风电场景，鲁棒模式按最坏场景约束峰值；
- **场景 MPC**：每个滚动窗口用 N 个场景做鲁棒决策，只执行前 step 小时，并给出最坏/平均峰值评估；
- **风险度量**：MPC 可选最坏场景、**CVaR（β 可调）**、**机会约束（ε 可调）**；
- **两阶段随机优化（多储能）**：第一阶段各储能充放电计划 + 各场景第二阶段再调度（recourse），
  **购/售电价分段**（上网电价可设），可选**网络裕度约束**（逐时段二分搜索储能注入上限）或
  **直流潮流联合约束**（PTDF 灵敏度，含变压器变比、逐场景基态潮流，多母线多储能、支路潮流限值）
  或**交流可行性割**（逐时段 AC 潮流校核 + 有限差分电压/负载率割，迭代重解），
  并新增**逐时段 AC-OPF 参考解**、**跨时段 AC-OPF（SOC 耦合）**、**滚动 SOC-OPF**，
  以及**多时段 DistFlow SOCP 松弛**（辐射网）与**环网 SDP 松弛**（W=VV^H Hermitian PSD，含储能 SOC、
  末端 SOC、支路热稳/电压约束、并联补偿、**变压器双侧变比/相移与线路充电电容**，
  cvxpy（CLARABEL，失败时回退 SCS）），
  支持**多场景 SOCP 机会约束**（逐场景购电上限 + ε 满足比例）、**MISOCP 机会约束**
  （0-1 场景选择主问题 + SOCP 子问题 + 割平面）、**共享第一阶段储能的联合 SOCP/MISOCP**，
  与**AC 潮流校核**（含 AC 成本、**SDP 对偶下界**、**对偶证书**与严格间隙），MISOCP 主问题用**最小峰值 SOCP**
  评估场景严重度，并支持**峰值灵敏度割**（储能容量比例 + 有限差分斜率）与**多点分段线性峰值割**
  （SOS2 分段 + 割平面池 + **功率+能量容量同时缩放、对偶分量区间界 + Lipschitz 界（取切线/Lipschitz 较小值）+ 1/4、1/2、3/4 多点细探分割的自适应误差上界 + 对偶可行性证书（非负/互补松弛/求解间隙（CLARABEL 由 KKT 相对间隙补齐）/SOC 对偶锥/锥残差/统一 KKT 残差与 full_kkt 摘要（原始/对偶残差、对偶间隙、锥残差；SDP 同步；MISOCP 主问题连续松弛 KKT（平稳性 + 原始残差 + 锥残差）+ 积分间隙（机会约束/共享储能/峰值割/PWL/自适应均支持））/对偶不可行标记）+ 一致性校验/数值余量/预算证书** + 全局误差预算 + **网络指纹持久化割池/版本迁移**），输出期望成本、CVaR、购售电量；
- **机会约束 MILP**：0-1 变量 + big-M，严格限制违约场景数 ≤ ε·S；支持 **k-means 场景削减**（K 可调），
  削减后按簇权重形成**加权机会约束**并给出**有效样本数 ESS**；支持按 **ESS + 均值偏差目标**
自动确定 K，并输出削减前沿（K-ESS-偏差-**CVaR 尾部偏差**）；支持**尾部场景保留削减**（最差 (1-β) 场景原样保留，其余聚类）、
  **尾部权重校准**（对齐全场景 CVaR）及**CVaR 校准与加权重聚类联合迭代**；
- **Pareto 前沿**：削峰权重扫描 + **ε-约束扫描**，自动识别拐点并给出推荐峰值上限；
- 与"无储能""阈值策略"同口径对比电费，输出调度曲线、SOC 与节省金额；
- 经济性台账：投资（元/kWh、元/kW）、运维费率、寿命，计算年收益、静态回收期、等效循环、LCOS。

### 6. 多场站电压协调（AVC）
- 对无功控制方式为 AVC 的场站，用灵敏度矩阵（∂V/∂Q）+ 最小二乘分配无功；
- **联合调节**：同时纳入变压器分接头（OLTC）与并联补偿档位，离散量用"连续累积 + 取整"处理，
  最终用连续无功微调消除档位残差；
- 可设目标电压、正则权重、单步上限、迭代次数与分接头最大档位；
- **电压死区**、**每步最多调档数**、**逐台分接头动作延时与次数上限**、**无功裕度公平分配**；
- 输出各场站**无功裕度利用率**、总无功出力、分接头动作次数；
- **分接头磨损成本**（元/次 + 二次项）与**无功考核成本**（元/Mvar），给出考核总成本；
- **时域 AVC 仿真**：24 小时逐时段、**多轮收敛**调节，分接头按时间步延时动作，受单台次数与
  **检修动作预算**约束，支持**日历检修周期**与**检修窗口**（窗口内禁调）、按周期结算磨损并
  **重置动作计数**；磨损成本支持**二次型/指数型**并跨周期累计；
- 输出各场站调整前后无功、电压范围与逐次迭代偏差。

### 7. 结果对比
选择另一个工程/算例与当前工程对比，逐母线给出电压/相角差，逐支路给出负载率差，
并汇总网损、最低电压、最大负载率等指标差异，附差异柱状图。

---

## 六、地理接线图与数据交换

### 1. 地理接线图
- 自动使用母线经纬度坐标；没有坐标时生成示意布局并标注「示意坐标」；
- 支持导入坐标 CSV（列：`母线编号, 纬度, 经度`）；
- 光伏场站为黄色 `PV` 方块、风电场为蓝色 `W` 圆点；
- 可导出 PNG 与 GeoJSON（母线点位 + 线路路径）。

### 2. CSV 工程包
导出为 zip：每个元件表一个 CSV + `meta.json`；可在 Excel 中批量编辑后再导入为新工程。

### 3. pandapower JSON
导出/导入 `net.json`，适合与 Python 生态交换。

### 4. CGMES / CIM
- **导入**：支持 CIM XML（可多文件），使用 pandapower 的 `from_cim`，版本参数默认 2.4.15；
- **导出**：当前 pandapower 3.5.6 未提供 `to_cim`，界面中会明确提示，请改用 CSV/JSON。

---

## 七、与 PowerFactory 的概念对照

| PowerFactory | 本平台 |
|---|---|
| Project（工程） | 工程（`workspace\<名称>\`） |
| Grid（电网） | 工程内的 `net`（pandapower 网络） |
| Study Case（研究案例/算例） | 算例（一个工程可建多个，含各自计算设置） |
| Load Flow / Short-Circuit / OPF | 潮流 / 短路 / 最优潮流 |
| Time Series Simulation | 时序仿真 |
| Contingency Analysis（N-1） | N-1 扫描 |
| Protection Coordination | 保护配合 |
| Single Line Diagram | 单线图 |
| Geographical Diagram | 地理接线图 |
| Report | Excel / HTML 报告 |
| DPL / Python 脚本 | Python API |

---

## 八、Python 脚本接口

```python
import sys
sys.path.insert(0, ".")

from pfbench.core import Project, build_net
from pfbench import engine, timeseries, n1, protection, compare, geo, report

p = Project.load("workspace/示例工程 - IEEE 9 节点")
tables = p.tables()
tables["load"].loc[0, "p_mw"] *= 1.1
p.net = build_net(tables, p.name)

engine.run_calculation(p.net, {**p.case, "calc": "loadflow"})
prof = timeseries.synthetic_profiles(168)
ts = timeseries.run_timeseries(p.net, prof, p.case, step_hours=4)
print(ts["stats"])

print(n1.n1_scan(p.net, p.case)["table"].head())
print(protection.check_coordination(p.net, p.case)["pairs"].head())
geo.render(p.net, "geo.png", "地理接线图")
```

完整示例见 `examples\脚本示例.py`。

---

## 九、常见问题

**Q：双击后窗口一闪而过？**
右键 `start.bat` → 编辑，保留最后的 `if errorlevel 1 pause`；或在 PowerShell 中运行 `.\start.ps1` 看报错。

**Q：端口 8501 被占用？**
请同时修改 `start.ps1`、`tools/start_platform.ps1`、`tools/service_watchdog.ps1` 与 `tools/health_monitor.py` 中的端口配置，并重启服务。

**Q：控制台出现 `numba cannot be imported`？**
pandapower 的性能提示，不影响结果；如需加速可安装兼容版本的 numba。

**Q：全年时序太慢？**
把步长改为 4 或 6 小时（电量按步长折算），或在脚本中用更大步长批量计算。

**Q：结果与 PowerFactory 有差异？**
模型细节（分接头、负荷特性、短路修正系数）不完全一致。本平台定位为学习、教学与快速验证，
不作为正式工程出版级计算依据。

**Q：CGMES 为什么不能导出？**
当前计算内核版本只提供导入接口，界面已给出提示；可用 CSV 工程包或 pandapower JSON 交换。

---

## 十、许可与致谢

- PFBench 自身以 **MIT License** 发布，详见 [LICENSE](LICENSE)。
- 第三方依赖许可与归属见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)；其中 pandapower 为 BSD-3-Clause，Streamlit 为 Apache-2.0，openpyxl 为 MIT。
- 交付、架构、运维、首次使用、已知限制、PowerFactory 能力边界与检查清单见 [docs/USER_GUIDE.md](docs/USER_GUIDE.md)、[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)、[docs/OPERATIONS.md](docs/OPERATIONS.md)、[docs/ADMIN_TASKS.md](docs/ADMIN_TASKS.md)、[docs/KNOWN_LIMITATIONS.md](docs/KNOWN_LIMITATIONS.md)、[docs/POWERFACTORY_PARITY.md](docs/POWERFACTORY_PARITY.md)、[docs/DELIVERY_CHECKLIST.md](docs/DELIVERY_CHECKLIST.md)。

---

版本 5.19.0 · 2026-12-27
