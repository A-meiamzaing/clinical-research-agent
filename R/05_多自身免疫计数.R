# 输入：原表与码表
# 处理：多自身免疫计数
# 输出：节点计数

options(warn = 1)
library(data.table)
library(survival)
library(jsonlite)

root <- "D:/科研计划/科研数据agent"
cfg_file <- file.path(root, "配置/多自身免疫计数.json")
if (!file.exists(cfg_file)) {
  cat("未配置多自身免疫计数，跳过。\n")
  quit(save = "no", status = 0)
}
cfg <- fromJSON(cfg_file, simplifyVector = TRUE)
main_file <- cfg$files$main
hosp_file <- cfg$files$hospital
imid_file <- cfg$files$imid_codes
analysis_file <- cfg$files$analysis
max_rows <- as.integer(cfg$options$max_rows)
n_thread <- as.integer(cfg$options$n_thread)
lag_days <- as.integer(cfg$followup$lag_days)
co_window <- as.integer(cfg$followup$co_window_days)

# 分析集
analysis <- readRDS(analysis_file)
dat <- analysis$dat

# 住院表
n10 <- 259L
dates10 <- paste0("p41280_a", 0:(n10 - 1L))
hosp_cols <- c("eid", "p41270", dates10)
if (max_rows > 0L) {
  hosp <- fread(hosp_file, select = hosp_cols, nrows = max_rows,
    colClasses = list(character = "eid"), na.strings = c("", "NA"),
    showProgress = FALSE, nThread = n_thread)
} else {
  hosp <- fread(hosp_file, select = hosp_cols,
    colClasses = list(character = "eid"), na.strings = c("", "NA"),
    showProgress = FALSE, nThread = n_thread)
}

# 码长表
codes10 <- tstrsplit(hosp$p41270, "|", fixed = TRUE, fill = "")
code_dt <- as.data.table(codes10)
setnames(code_dt, paste0("c", seq_len(ncol(code_dt))))
code_dt[, eid := hosp$eid]
code_dt[code_dt == ""] <- NA
code_long <- melt(code_dt, id.vars = "eid", variable.name = "pos",
  value.name = "code", na.rm = TRUE)
code_long[, pos := as.integer(sub("^c", "", pos))]
date_dt <- cbind(data.table(eid = hosp$eid), hosp[, ..dates10])
date_dt[date_dt == ""] <- NA
date_long <- melt(date_dt, id.vars = "eid", variable.name = "pos",
  value.name = "date", na.rm = TRUE)
date_long[, pos := as.integer(sub("^p41280_a", "", pos))]
long <- merge(code_long, date_long, by = c("eid", "pos"))
long[, date := as.Date(date, format = "%Y-%m-%d")]
rm(codes10, code_dt, code_long, date_dt, date_long)

# 13组疾病
long[, disease := fcase(
  grepl("^D693", code), "ITP",
  grepl("^D591", code), "AIHA",
  grepl("^M32", code), "SLE",
  grepl("^M34[0189]", code), "SSc",
  grepl("^M350", code), "SS",
  grepl("^M31[56]", code), "GCA",
  grepl("^M353", code), "PMR",
  grepl("^M0[56]", code), "RA",
  grepl("^M301|^M313|^M317", code), "AAV",
  grepl("^M352", code), "Behcet",
  grepl("^K50|^K51", code), "IBD",
  grepl("^G35", code), "MS",
  grepl("^M4[56]", code), "SpA",
  default = NA_character_)]

# 首日期
dis <- long[!is.na(disease), .(first = min(date)), by = .(eid, disease)]
first_dis <- dis[order(eid, first, disease), .SD[1], by = eid]
setnames(first_dis, c("first", "disease"), c("first_date", "first_disease"))

# 第二疾病
second <- merge(dis, first_dis, by = "eid")
second[, gap := as.numeric(first - first_date)]
seq_tab <- second[disease != first_disease & gap > co_window,
  .(seq_date = min(first)), by = eid]
co_tab <- second[disease != first_disease & gap >= 0 & gap <= co_window,
  .(co_date = min(first)), by = eid]
long_dis <- long[!is.na(disease), .(eid, disease, date)]
same <- merge(long_dis, first_dis, by = "eid")
same_tab <- same[disease == first_disease & date > first_date + co_window,
  .(same_date = min(date)), by = eid]

# 首病人群
dat_first <- merge(dat[imid_free == TRUE, .(eid, baseline, end, pheno,
  age, sex, white, bmi, smoke, diabetes)], first_dis, by = "eid")
dat_first <- dat_first[first_date >= baseline + lag_days &
  first_date <= end]
dat_first <- merge(dat_first, seq_tab, by = "eid", all.x = TRUE)
dat_first <- merge(dat_first, co_tab, by = "eid", all.x = TRUE)
dat_first <- merge(dat_first, same_tab, by = "eid", all.x = TRUE)
dat_first[, seq_event := !is.na(seq_date) & seq_date <= end]
dat_first[, co_event := !is.na(co_date) & co_date <= end]
dat_first[, same_event := !is.na(same_date) & same_date <= end]

# 计数
n_first <- nrow(dat_first)
n_seq <- sum(dat_first$seq_event, na.rm = TRUE)
n_co <- sum(dat_first$co_event, na.rm = TRUE)
n_same <- sum(dat_first$same_event, na.rm = TRUE)
gap_seq <- as.numeric(dat_first$seq_date - dat_first$first_date)
median_gap <- median(gap_seq[dat_first$seq_event], na.rm = TRUE)
n_pheno <- sum(!is.na(dat_first$pheno))
n_seq_pheno <- sum(dat_first$seq_event & !is.na(dat_first$pheno),
  na.rm = TRUE)

out <- data.table(
  metric = c("n_first_imid", "n_seq_cross", "n_co_cross",
    "n_same_organ", "median_gap_seq_days", "n_with_pheno",
    "n_seq_with_pheno"),
  value = as.numeric(c(n_first, n_seq, n_co, n_same, median_gap,
    n_pheno, n_seq_pheno)))

first_by <- dat_first[, .(n = .N, seq = sum(seq_event, na.rm = TRUE),
  co = sum(co_event, na.rm = TRUE), same = sum(same_event, na.rm = TRUE)),
  by = first_disease]
first_by <- first_by[order(-n)]

pheno_counts <- dat_first[, .(n = .N, seq = sum(seq_event, na.rm = TRUE),
  co = sum(co_event, na.rm = TRUE)), by = pheno]

# 最小Cox
dat_first[, censor_date := pmin(end, same_date, na.rm = TRUE)]
dat_first[is.na(censor_date), censor_date := end]
dat_first[, event_seq := !is.na(seq_date) & seq_date <= censor_date]
dat_first[, time_seq := as.numeric(censor_date - first_date)]
vars <- c("time_seq", "event_seq", "pheno", "first_disease", "age",
  "sex", "white", "bmi", "smoke", "diabetes")
cc <- complete.cases(dat_first[, ..vars])
fit <- coxph(Surv(time_seq, event_seq) ~ pheno + factor(first_disease) +
  age + sex + white + bmi + smoke + diabetes + cluster(eid),
  data = dat_first[cc])
s <- summary(fit)
res <- data.table(model = "polyautoimmunity", term = rownames(s$coefficients),
  hr = s$conf.int[, "exp(coef)"], ci_low = s$conf.int[, "lower .95"],
  ci_high = s$conf.int[, "upper .95"], p = s$coefficients[, "Pr(>|z|)"],
  n = uniqueN(dat_first[cc]$eid), events = fit$nevent)

# 输出
dir.create(file.path(root, "资料"), recursive = TRUE, showWarnings = FALSE)
fwrite(out, file.path(root, "资料/多自身免疫计数.csv"), bom = TRUE)
fwrite(first_by, file.path(root, "资料/多自身免疫_首病.csv"), bom = TRUE)
fwrite(pheno_counts, file.path(root, "资料/多自身免疫_表型计数.csv"), bom = TRUE)
fwrite(res, file.path(root, "资料/多自身免疫_表型.csv"), bom = TRUE)
info <- list(generated_at = format(Sys.time(), "%Y-%m-%dT%H:%M:%S%z"),
  lag_days = lag_days, co_window_days = co_window,
  note = "只读多自身免疫计数；首病后>90天为sequential，<=90天为co-occurring；最小Cox仅年龄/性别/首病调整")
write_json(info, file.path(root, "资料/多自身免疫_说明.json"),
  auto_unbox = TRUE, pretty = TRUE)
print(out)
print(first_by)
print(pheno_counts)
print(res[grepl("pheno", term)])
