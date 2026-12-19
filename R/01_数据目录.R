# 输入：三份明确指定的原始 CSV；仅读取表头，不读取个人记录。
# 处理：检查文件存在。保护作用：防止错路径被当成空数据继续分析。
# 输出：明确的文件路径向量。
library(data.table)
agent_root <- "D:/科研计划/科研数据agent"
data_root <- "D:/科研计划/UKB数据库"
files <- file.path(data_root, c("ukbdata.csv", "NMR.csv", "shoushu+hospital_icd910.csv"))
if (any(!file.exists(files))) {
  print(files[!file.exists(files)])
  stop("输入文件不存在。")
}

# 输入：文件路径。
# 处理：逐文件读取原始列名；这是元数据清单，不自动选择或推断研究变量。
# 输出：各表列名，保留原始 .x/.y，不自动改名。
headers <- vector("list", length(files))
for (i in seq_along(files)) {
  headers[[i]] <- names(fread(files[i], nrows = 0L, check.names = FALSE,
                            encoding = "UTF-8", showProgress = FALSE))
}

# 输入：原始列名。
# 处理：独立检查空列名、重复列名和明确主键。保护作用：防止同名列覆盖或连接错键。
# 输出：异常表；有异常立即停止。
header_problems <- data.table(file = character(), column = character(), reason = character())
for (i in seq_along(files)) {
  bad <- which(!nzchar(headers[[i]]) | duplicated(headers[[i]]))
  if (length(bad) > 0L) {
    header_problems <- rbind(header_problems, data.table(file = basename(files[i]),
      column = headers[[i]][bad], reason = "空列名或重复列名"))
  }
  if (!"eid" %in% headers[[i]]) {
    header_problems <- rbind(header_problems, data.table(file = basename(files[i]),
      column = "eid", reason = "缺少明确连接键"))
  }
}
if (nrow(header_problems) > 0L) {
  print(header_problems)
  stop("表头检查不通过；不自动更名或选择替代主键。")
}

# 输入：通过检查的表头及文件属性。
# 处理：整理字段目录和当前文件大小、修改时间，不重用旧报告人数。
# 输出：资料/字段目录.csv 和 资料/输入文件.csv。
dir.create(file.path(agent_root, "资料"), recursive = TRUE, showWarnings = FALSE)
catalog <- data.table(file = character(), position = integer(), column = character())
for (i in seq_along(files)) {
  catalog <- rbind(catalog, data.table(file = basename(files[i]),
    position = seq_along(headers[[i]]), column = headers[[i]]))
}
info <- file.info(files)
manifest <- data.table(file = basename(files), path = files, bytes = info$size,
  modified = format(info$mtime, "%Y-%m-%d %H:%M:%S", tz = "Asia/Shanghai"),
  columns = lengths(headers))
fwrite(catalog, file.path(agent_root, "资料/字段目录.csv"), bom = TRUE)
fwrite(manifest, file.path(agent_root, "资料/输入文件.csv"), bom = TRUE)
print(manifest[, .(file, bytes, columns)])
