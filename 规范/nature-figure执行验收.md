# nature-figure实际执行证据

本协议是内部关卡，不新增用户交付附件。只读既有聚合结果及文件，Python不绘图、不重做统计。用户已指定R，图形绘制、预览、导出都用R；不得在研究R中新增函数、循环、批量迭代或自写兼容包装来调用skill。

官方`panel_alignment.R`是已安装现成工具，导入它不等于自己编写函数。只允许`source("官方固定绝对路径")`这一种单参数形式，路径必须准确指向本机`.agents/skills/nature-figure/scripts/panel_alignment.R`，关卡须显式传入并重新核对当前官方文件SHA256。默认静态审阅仍拒绝所有source；动态路径、相对路径、额外参数、其他helper、`sys.source`、`eval`均不豁免，自写`panel_gate_local.R`即使登记指纹也拒绝。导入官方工具不豁免研究源码中的function、循环、批量迭代、tryCatch等禁用检查。

`check_figure_evidence(project, skill_root=None)`检查`复核/图表执行证据.json`。缺实际文件或版本不一致直接停止。默认skill位于本机已安装目录，测试可以传入临时合成工具目录。模板保持PENDING，不能把填写模板当成真实执行。

顶层字段为version=1、skill=nature-figure、backend=R、producer_context_ids、application_note、script、execution、figures。文件引用统一是`{path: 项目相对路径, sha256: 实际指纹}`，禁止越界和空文件。

application_note指向具体内部应用说明，说明每图回答的科学问题、证据层级、主辅分配、最终版式和审查过程。只写skill名称不够。script固定为交付/code/analysis.R，且须与代码/analysis.R逐字节相同，静态R规则通过。实际图表运行JSON必须含script_sha256、exit_code=0、带时区started_at/finished_at以及artifact_sha256（本次输出的PDF、TIFF及使用的聚合CSV相对路径到指纹）。这不是独立身份认证。

每个figures条目需要id、placement(main/supplement)、panel_count、plotting_lines=[起始行,结束行]、pdf、tiff、result_sources、reports、visual_review。图列表须完整对应复核/图表计划_post.json中所有figure，后者的outputs须登记相应TIFF。正文编号Figure_数字.tiff，补图Figure_S数字.tiff，不能互相混列。交付目录不得存在未验收TIFF。

plotting_lines必须是同一份交付R中的实际绘图范围，能找到当前PDF/TIFF文件名与导出调用。facet/patchwork不得伪装单面板。单纯出现文件名不能证明实际生成；独立审查还须核对运行trace、绘图逻辑、布局及源数值。result_sources绑定结果目录真实聚合CSV，并与运行清单匹配。不能另跑内部美化脚本替换图片，却交付旧R。

reports中的source/text/collision分别引用一个内部QA调用回执。panel_count>1时另需alignment，所有facet分面也适用。每个QA回执包括tool（官方脚本文件名）、tool_sha256（已安装原始工具指纹）、input_sha256、exit_code=0、started_at/finished_at、report（原始机器JSON的路径与指纹）。source对应validate_figure.py和当前analysis.R指纹；其他对应最终PDF指纹。工具被本地改写、执行失败或报告仅有Markdown描述均不能通过。

原始报告沿用实际工具结构。源码报告要求backend=r、summary.ready=true；字高报告要求auditable=true、below_minimum_count=0、minimum_required_pt与minimum_found_pt至少5pt且无未审警告；碰撞/对齐报告要求auditable=true、verdict=PASS、无未解决FAIL/WARN；多面板需真实comparisons且alignment_pt/gutter_pt不大于1.5pt。不得通过放宽容差或自写替代QA获得通过。若有工具兼容问题，应先修复工具并单独验证；未解决时保持待审。

visual_review需要verdict=PASS、reviewer、context_id、harness_trace、observation、reviewed_at、pdf_sha256、tiff_sha256、inspected_panels（按1到panel_count逐个列出）。审阅者上下文不得属于作者列表，审阅不早于最终导出；最终物理尺寸下核对字体、单位、尺度、误差与置信区间、数据源、面板关系和PDF/TIFF对应。不得填虚构视觉审阅。

机械核验只返回EVIDENCE_BOUND，scientific_acceptance=false、actual_execution_authenticated=false。字段、哈希和上下文字符串不能单独证明真实运行、会话隔离或图的科学结论；仍需独立语义审查和可信执行trace。实际PDF/TIFF格式的完整校验由既有图表及交付关卡共同完成，不能只靠文件扩展名。

## 官方导入与版本约束

Python静态检查默认拒绝所有source；只有显式传入trusted_official_helpers()登记的当前官方panel_alignment.R路径与SHA256，才允许固定绝对路径、单参数source调用。其他skill_root不能让本地替代文件进入白名单；文件链接不能跳出官方目录。该规则只允许导入已安装工具，不检查或豁免研究者自己写的函数、循环、批量迭代、tryCatch及本地包装。R前后审还必须将工具指纹加入冻结输入清单；工具版本变化需要重新审查，不能仅重新登记当前哈希就沿用旧PASS。图表证据绑定不认证真实执行。
