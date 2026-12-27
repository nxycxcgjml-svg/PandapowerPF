# PowerFactory Parity Assessment

PFBench is an independent pandapower-based workbench. It targets common study
workflows and reproducible engineering checks; it is not a drop-in or
numerically equivalent replacement for DIgSILENT PowerFactory. This matrix
records the current boundary so scope decisions are explicit.

| Capability area | PFBench status | Boundary / notes |
|---|---|---|
| Bus/branch/transformer/load/generator/shunt/storage modeling | Implemented subset | pandapower element set; PowerFactory-specific types, controller models and state machines are not mapped one-to-one |
| AC load flow | Implemented | pandapower solvers; compare against PowerFactory results requires model and tolerance alignment |
| IEC 60909 short circuit | Implemented subset | via pandapower; PowerFactory study cases and protection options may differ |
| Time-series simulation | Implemented subset | profile-driven studies; no full PowerFactory DSL/event scheduler |
| N-1 contingency analysis | Implemented subset | screening and reporting; not a full PowerFactory contingency/study-case manager |
| Protection | Partial | simplified protection and coordination checks; no manufacturer relay library |
| Optimization | Implemented subset | SOCP/SDP/MISOCP/OPF and storage/maintenance workflows; model assumptions must be reviewed per case |
| AVC and maintenance scheduling | Implemented subset | research-oriented sensitivity/MILP workflows |
| Dynamic/RMS/EMT simulation | Not in scope | no PowerFactory-compatible dynamic engine or controller library |
| DPL/DSL scripting and study objects | Not in scope | Python API/CLI replaces this layer; no DPL compatibility |
| PowerFactory native project import | Not in scope | supported exchange paths are pandapower JSON/CSV and CIM/CGMES subsets |
| CIM/CGMES exchange | Partial | depends on pandapower CIM support and supplied profile; all versions not guaranteed |
| Result manager/reporting | Implemented workbench | project/case results, CSV/JSON/report/diagram exports; no PowerFactory result database compatibility |
| Localization/UI conventions | Partial | Chinese UI and engineering workflow labels; not a PowerFactory UI replica |
| Licensing | Independent | MIT-licensed project; no PowerFactory authorization/license is used or bypassed |

## Acceptance use

For a PowerFactory replacement decision, define the required study objects,
controllers, formats and numerical acceptance tolerances first, then mark each
row as required/optional/out of scope. Any required dynamic, DPL/DSL or native
PowerFactory project item is a gap by design, not a bug.
