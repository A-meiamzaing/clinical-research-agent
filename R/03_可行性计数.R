# 输入：三份原表与计数配置
# 处理：只读计数，不建模
# 输出：可行性计数表

options(warn = 1)
library(data.table)
library(jsonlite)

root <- "D:/科研计划/科研数据agent"
cfg_file <- file.path(root, "配置/可行性计数.json")
if (!file.exists(cfg_file)) {
  cat("未配置可行性计数，跳过。\n")
  quit(save = "no", status = 0)
}
cfg <- fromJSON(cfg_file, simplifyVector = TRUE)
main_file <- cfg$files$main
hosp_file <- cfg$files$hospital
max_rows <- as.integer(cfg$options$max_rows)
n_thread <- as.integer(cfg$options$n_thread)

# 主表只读列
main_cols <- c("eid", "p53_i0", "p40000_i0", "p40000_i1",
  "p30140_i0", "p30120_i0", "p30130_i0", "p30150_i0",
  "p30080_i0", "p30000_i0", "p30710_i0.x", "p30710_i0.y",
  "p21022", "p31", "p21001_i0")
if (max_rows > 0L) {
  main <- fread(main_file, select = main_cols, nrows = max_rows,
    colClasses = list(character = "eid"), na.strings = c("", "NA"),
    showProgress = FALSE, nThread = n_thread)
} else {
  main <- fread(main_file, select = main_cols,
    colClasses = list(character = "eid"), na.strings = c("", "NA"),
    showProgress = FALSE, nThread = n_thread)
}
setnames(main,
  c("p53_i0", "p40000_i0", "p40000_i1", "p30140_i0", "p30120_i0",
    "p30130_i0", "p30150_i0", "p30080_i0", "p30000_i0",
    "p30710_i0.x", "p30710_i0.y", "p21022", "p31", "p21001_i0"),
  c("baseline_raw", "death0_raw", "death1_raw", "neutrophil", "lymphocyte",
    "monocyte", "eosinophil", "platelet", "wbc", "crp_x", "crp_y",
    "age", "sex", "bmi"))
main[, baseline := as.Date(baseline_raw, format = "%Y-%m-%d")]
main[, death0 := as.Date(death0_raw, format = "%Y-%m-%d")]
main[, death1 := as.Date(death1_raw, format = "%Y-%m-%d")]
main[, death := pmin(death0, death1, na.rm = TRUE)]

# 住院表只读列
n10 <- as.integer(cfg$columns$hospital$icd10_dates_n)
n9 <- as.integer(cfg$columns$hospital$icd9_dates_n)
dates10 <- paste0(cfg$columns$hospital$icd10_dates_prefix, 0:(n10 - 1L))
dates9 <- paste0(cfg$columns$hospital$icd9_dates_prefix, 0:(n9 - 1L))
hosp_cols <- c("eid", "p41270", dates10, "p41271", dates9)
if (max_rows > 0L) {
  hosp <- fread(hosp_file, select = hosp_cols, nrows = max_rows,
    colClasses = list(character = "eid"), na.strings = c("", "NA"),
    showProgress = FALSE, nThread = n_thread)
} else {
  hosp <- fread(hosp_file, select = hosp_cols,
    colClasses = list(character = "eid"), na.strings = c("", "NA"),
    showProgress = FALSE, nThread = n_thread)
}
hosp[, (dates10) := lapply(.SD, as.Date, format = "%Y-%m-%d"), .SDcols = dates10]
hosp[, (dates9) := lapply(.SD, as.Date, format = "%Y-%m-%d"), .SDcols = dates9]

# 拆分 ICD 码
codes10 <- tstrsplit(hosp$p41270, "|", fixed = TRUE, fill = "")
codes9 <- tstrsplit(hosp$p41271, "|", fixed = TRUE, fill = "")
n10c <- length(codes10)
n9c <- length(codes9)
for (k in seq_len(n10c)) {
  set(hosp, j = paste0("c10_", k), value = codes10[[k]])
}
for (k in seq_len(n9c)) {
  set(hosp, j = paste0("c9_", k), value = codes9[[k]])
}

# 首次日期向量
n_h <- nrow(hosp)
first_any <- rep(as.Date(NA), n_h)
first_inf <- rep(as.Date(NA), n_h)
first_sep <- rep(as.Date(NA), n_h)
first_imid <- rep(as.Date(NA), n_h)
first_broad <- rep(as.Date(NA), n_h)
first_ami <- rep(as.Date(NA), n_h)
first_neg <- rep(as.Date(NA), n_h)

# ICD-10 逐位置更新
for (k in seq_len(n10c)) {
  if (k > length(dates10)) break
  code <- hosp[[paste0("c10_", k)]]
  date <- hosp[[dates10[k]]]
  ok <- !is.na(date)
  if (!any(ok)) next
  first_any[ok] <- pmin(first_any[ok], date[ok], na.rm = TRUE)
  code_use <- code
  code_use[is.na(code_use)] <- ""
  base <- ok & nzchar(code_use)
  if (!any(base)) next
  m <- base & grepl(cfg$patterns$infection, code_use)
  if (any(m)) first_inf[m] <- pmin(first_inf[m], date[m], na.rm = TRUE)
  m <- base & grepl(cfg$patterns$sepsis, code_use)
  if (any(m)) first_sep[m] <- pmin(first_sep[m], date[m], na.rm = TRUE)
  m <- base & grepl(cfg$patterns$imid_major, code_use)
  if (any(m)) first_imid[m] <- pmin(first_imid[m], date[m], na.rm = TRUE)
  m <- base & grepl(cfg$patterns$autoimmune_broad, code_use)
  if (any(m)) first_broad[m] <- pmin(first_broad[m], date[m], na.rm = TRUE)
  m <- base & grepl(cfg$patterns$ami, code_use)
  if (any(m)) first_ami[m] <- pmin(first_ami[m], date[m], na.rm = TRUE)
  m <- base & grepl(cfg$patterns$negative_control, code_use)
  if (any(m)) first_neg[m] <- pmin(first_neg[m], date[m], na.rm = TRUE)
}

# ICD-9 只补任何住院日期
for (k in seq_len(n9c)) {
  if (k > length(dates9)) break
  date <- hosp[[dates9[k]]]
  ok <- !is.na(date)
  if (!any(ok)) next
  first_any[ok] <- pmin(first_any[ok], date[ok], na.rm = TRUE)
}

# 合并主表
first_tab <- data.table(eid = hosp$eid, first_any = first_any,
  first_inf = first_inf, first_sep = first_sep, first_imid = first_imid,
  first_broad = first_broad, first_ami = first_ami, first_neg = first_neg)
dat <- merge(main[, .(eid, baseline, death, neutrophil, lymphocyte,
  monocyte, eosinophil, platelet, wbc, crp_x, crp_y, age, sex, bmi)],
  first_tab, by = "eid", all.x = TRUE)

# 时间与事件
lag_days <- as.integer(cfg$followup$lag_days)
cutoff <- as.Date(cfg$followup$hospital_cutoff, format = "%Y-%m-%d")
dat[, imid_before := !is.na(first_imid) & !is.na(baseline) & first_imid < baseline]
dat[, imid_free := !is.na(baseline) & !imid_before]
dat[, imid_incident := imid_free & !is.na(first_imid) & first_imid >= baseline + lag_days]
dat[, broad_incident := imid_free & !is.na(first_broad) & first_broad >= baseline + lag_days]
dat[, inf_incident := imid_free & !is.na(first_inf) & first_inf >= baseline + lag_days]
dat[, sep_incident := imid_free & !is.na(first_sep) & first_sep >= baseline + lag_days]
dat[, ami_incident := imid_free & !is.na(first_ami) & first_ami >= baseline + lag_days]
dat[, neg_incident := imid_free & !is.na(first_neg) & first_neg >= baseline + lag_days]
dat[, noninf_hosp := imid_free & !is.na(first_any) &
  first_any >= baseline + lag_days & !inf_incident]
dat[, end := pmin(death, cutoff, na.rm = TRUE)]
dat[is.na(end), end := cutoff]
dat[, person_years := as.numeric(end - baseline) / 365.25]

# 亚型记录级近似
hosp_sub <- merge(main[, .(eid, baseline)],
  data.table(eid = hosp$eid, p41270 = hosp$p41270), by = "eid", all.x = TRUE)
hosp_sub <- merge(hosp_sub, first_tab[, .(eid, first_imid)], by = "eid", all.x = TRUE)
sub_names <- names(cfg$subtypes)
sub_counts <- data.table(subtype = sub_names, any_record = 0L,
  among_incident_major = 0L)
for (j in seq_along(sub_names)) {
  pat <- cfg$subtypes[[j]]
  has <- !is.na(hosp_sub$p41270) & nzchar(hosp_sub$p41270) &
    grepl(paste0("(^|\\|)(", pat, ")"), hosp_sub$p41270)
  sub_counts$any_record[j] <- sum(has, na.rm = TRUE)
  sub_counts$among_incident_major[j] <- sum(has &
    !is.na(hosp_sub$first_imid) & !is.na(hosp_sub$baseline) &
    hosp_sub$first_imid >= hosp_sub$baseline + lag_days, na.rm = TRUE)
}

# 汇总
n_main <- nrow(main)
n_baseline <- sum(!is.na(main$baseline))
n_hosp_link <- sum(main$eid %in% hosp$eid)
n_imid_before <- sum(dat$imid_before, na.rm = TRUE)
n_imid_free <- sum(dat$imid_free, na.rm = TRUE)
n_imid_inc <- sum(dat$imid_incident, na.rm = TRUE)
n_broad_inc <- sum(dat$broad_incident, na.rm = TRUE)
n_inf_inc <- sum(dat$inf_incident, na.rm = TRUE)
n_sep_inc <- sum(dat$sep_incident, na.rm = TRUE)
n_ami_inc <- sum(dat$ami_incident, na.rm = TRUE)
n_noninf <- sum(dat$noninf_hosp, na.rm = TRUE)
n_neg <- sum(dat$neg_incident, na.rm = TRUE)
n_counts <- sum(dat$imid_free & !is.na(dat$neutrophil) &
  !is.na(dat$lymphocyte), na.rm = TRUE)
n_crp_x <- sum(dat$imid_free & !is.na(dat$crp_x), na.rm = TRUE)
n_crp_y <- sum(dat$imid_free & !is.na(dat$crp_y), na.rm = TRUE)
crp_both <- dat$imid_free & !is.na(dat$crp_x) & !is.na(dat$crp_y)
n_crp_both <- sum(crp_both, na.rm = TRUE)
n_crp_equal <- sum(crp_both & abs(dat$crp_x - dat$crp_y) < 1e-8, na.rm = TRUE)
py <- sum(dat$person_years[dat$imid_free], na.rm = TRUE)
rate <- if (py > 0) n_imid_inc / py * 1000 else NA_real_

out <- data.table(metric = c("main_rows", "baseline_available",
  "hospital_linked", "imid_before_baseline", "imid_free",
  "incident_major_imid", "incident_broad_autoimmune",
  "incident_infection", "incident_sepsis", "incident_ami",
  "noninfection_hospital", "negative_control",
  "neutrophil_lymphocyte_available", "crp_x_available",
  "crp_y_available", "crp_both", "crp_equal", "person_years",
  "incident_imid_per_1000py"),
  value = as.numeric(c(n_main, n_baseline, n_hosp_link, n_imid_before,
    n_imid_free, n_imid_inc, n_broad_inc, n_inf_inc, n_sep_inc,
    n_ami_inc, n_noninf, n_neg, n_counts, n_crp_x, n_crp_y,
    n_crp_both, n_crp_equal, py, rate)))

# 输出
dir.create(file.path(root, "资料"), recursive = TRUE, showWarnings = FALSE)
fwrite(out, file.path(root, "资料/可行性计数.csv"), bom = TRUE)
fwrite(sub_counts, file.path(root, "资料/可行性计数_亚型.csv"), bom = TRUE)
info <- list(generated_at = format(Sys.time(), "%Y-%m-%dT%H:%M:%S%z"),
  max_rows = max_rows, lag_days = lag_days, cutoff = as.character(cutoff),
  input_md5 = as.list(tools::md5sum(c(main_file, hosp_file))),
  note = "只读可行性计数；亚型为记录级近似，不是正式发生率")
write_json(info, file.path(root, "资料/可行性计数_说明.json"),
  auto_unbox = TRUE, pretty = TRUE)
print(out)
print(sub_counts)
