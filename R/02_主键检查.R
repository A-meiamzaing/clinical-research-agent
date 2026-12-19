# 输入：三份 CSV；eid 应为非空、仅数字、每人一行，不修剪或转换主键。
# 处理：仅读取明确指定的 eid，保留空白和 NA 文本原样。
# 输出：三张主键表，原始数据不变。
library(data.table)
agent_root <- "D:/科研计划/科研数据agent"
data_root <- "D:/科研计划/UKB数据库"
main_id <- fread(file.path(data_root, "ukbdata.csv"), select = "eid",
  colClasses = c(eid = "character"), na.strings = NULL, showProgress = FALSE, nThread = 2L)
nmr_id <- fread(file.path(data_root, "NMR.csv"), select = "eid",
  colClasses = c(eid = "character"), na.strings = NULL, showProgress = FALSE, nThread = 2L)
hospital_id <- fread(file.path(data_root, "shoushu+hospital_icd910.csv"), select = "eid",
  colClasses = c(eid = "character"), na.strings = NULL, showProgress = FALSE, nThread = 2L)

# 输入：三张原始主键表。
# 处理：独立检查非法键和重复键。保护作用：防止连接时重复扩增和错配参与者。
# 输出：本机异常记录；有问题停止，不删除、不填补、不跳过。
id_tables <- list(main = main_id, nmr = nmr_id, hospital = hospital_id)
id_problems <- data.table(source = character(), input_row = integer(), eid = character())
for (source_name in names(id_tables)) {
  ids <- id_tables[[source_name]]$eid
  bad <- which(is.na(ids) | !grepl("^[0-9]+$", ids) |
               duplicated(ids) | duplicated(ids, fromLast = TRUE))
  if (length(bad) > 0L) {
    id_problems <- rbind(id_problems, data.table(source = source_name,
      input_row = bad, eid = ids[bad]))
  }
}
if (nrow(id_problems) > 0L) {
  dir.create(file.path(agent_root, "资料/本机异常"), recursive = TRUE, showWarnings = FALSE)
  fwrite(id_problems, file.path(agent_root, "资料/本机异常/主键异常.csv"), bom = TRUE)
  print(id_problems[, .N, by = source])
  stop("主键检查不通过；完整异常记录见本机异常/主键异常.csv，未修改输入。")
}

# 输入：通过唯一性检查的主键。
# 处理：仅计算覆盖，不执行研究人群合并或删除未匹配者。
# 输出：资料/主键覆盖.csv；未匹配行号与 eid 保留在本机，不外传。
coverage <- data.table(check = c("主表人数", "NMR人数", "住院表人数", "三表共同人数",
  "主表有但NMR无", "NMR有但主表无", "主表有但住院表无", "住院表有但主表无"),
  n = c(nrow(main_id), nrow(nmr_id), nrow(hospital_id),
    length(Reduce(intersect, list(main_id$eid, nmr_id$eid, hospital_id$eid))),
    sum(!main_id$eid %in% nmr_id$eid), sum(!nmr_id$eid %in% main_id$eid),
    sum(!main_id$eid %in% hospital_id$eid), sum(!hospital_id$eid %in% main_id$eid)))
dir.create(file.path(agent_root, "资料/本机异常"), recursive = TRUE, showWarnings = FALSE)
unmatched <- rbind(
  main_id[!eid %in% nmr_id$eid, .(source = "主表未匹配NMR", eid)],
  nmr_id[!eid %in% main_id$eid, .(source = "NMR未匹配主表", eid)],
  main_id[!eid %in% hospital_id$eid, .(source = "主表未匹配住院", eid)],
  hospital_id[!eid %in% main_id$eid, .(source = "住院未匹配主表", eid)])
fwrite(unmatched, file.path(agent_root, "资料/本机异常/未匹配主键.csv"), bom = TRUE)
fwrite(coverage, file.path(agent_root, "资料/主键覆盖.csv"), bom = TRUE)
print(coverage)
