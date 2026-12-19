# 输入：本机 R 和已经安装的软件包。
# 处理：明确检查必要软件包，不自动安装、不替换包。
# 输出：环境版本表；缺包时列出包名并停止。
agent_root <- "D:/科研计划/科研数据agent"
required_packages <- c("data.table", "ggplot2", "survival", "ragg")
installed <- installed.packages()
missing_packages <- setdiff(required_packages, installed[, "Package"])
if (length(missing_packages) > 0L) {
  print(missing_packages)
  stop("缺少上述软件包，请明确安装后再运行。")
}

# 输入：通过检查的软件包清单。
# 处理：记录当前环境的版本，属于复现说明，不建立日志系统。
# 输出：资料/环境版本.csv。
dir.create(file.path(agent_root, "资料"), recursive = TRUE, showWarnings = FALSE)
versions <- data.frame(package = c("R", required_packages),
                       version = c(as.character(getRversion()),
                                   installed[required_packages, "Version"]))
write.csv(versions, file.path(agent_root, "资料/环境版本.csv"),
          row.names = FALSE, fileEncoding = "UTF-8")
print(versions)
