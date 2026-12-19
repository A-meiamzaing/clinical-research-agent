# 输入：原表与三张码表
# 处理：只读定义对比
# 输出：定义对比计数

options(warn = 1)
library(data.table)
library(jsonlite)

root <- "D:/科研计划/科研数据agent"
cfg_file <- file.path(root, "配置/定义对比.json")
if (!file.exists(cfg_file)) {
  cat("未配置定义对比，跳过。\n")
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

# 住院表
n10 <- 259L
n9 <- 47L
dates10 <- paste0("p41280_a", 0:(n10 - 1L))
dates9 <- paste0("p41281_a", 0:(n9 - 1L))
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

# 码表
inf <- fread(cfg$files$infection_codes, encoding = "UTF-8")
inf <- inf[all_infection == 1]
inf <- inf[!substr(icd10, 1, 3) %in% c("B18", "B20", "B21", "B22",
  "B23", "B24", "Z21", "P39")]
valid_set <- unique(inf$icd10)
of <- fread(cfg$files$organ_failure_codes, encoding = "UTF-8")
of_exact <- of[match_type == "exact", code]
of_prefix <- sub("x$", "", of[match_type == "prefix", code])
of_regex <- paste0("^(", paste(of_prefix, collapse = "|"), ")")
imid <- fread(cfg$files$imid_codes, encoding = "UTF-8")
imid13 <- imid[primary_composite == 1]
imid13_exact <- imid13[match_type == "exact", code]
imid13_prefix <- sub("x$", "", imid13[match_type == "prefix", code])
imid13_regex <- paste0("^(", paste(imid13_prefix, collapse = "|"), ")")
imid12_regex <- "^(D693|D591|M32|M350|M313|M315|M316|M353|M05|M06|M45|M46|G35|K50|K51|M352)"
provisional_regex <- "^[AB]|^J09|^J1[0-8]|^N39|^L03|^K65"

# 首次日期
n_h <- nrow(hosp)
first_any <- rep(as.Date(NA), n_h)
first_valid <- rep(as.Date(NA), n_h)
first_prov <- rep(as.Date(NA), n_h)
first_sepsis <- rep(as.Date(NA), n_h)
first_of <- rep(as.Date(NA), n_h)
first_imid13 <- rep(as.Date(NA), n_h)
first_imid13_m06 <- rep(as.Date(NA), n_h)
first_imid13_incl <- rep(as.Date(NA), n_h)
first_imid12 <- rep(as.Date(NA), n_h)
first_pos_inf <- rep(as.Date(NA), n_h)

for (k in seq_len(n10c)) {
  if (k > length(dates10)) break
  code <- hosp[[paste0("c10_", k)]]
  date <- hosp[[dates10[k]]]
  ok <- !is.na(date)
  if (!any(ok)) next
  first_any[ok] <- pmin(first_any[ok], date[ok], na.rm = TRUE)
  code_use <- code
  code_use[is.na(code_use)] <- ""
  code3 <- substr(code_use, 1, 3)
  code4 <- substr(code_use, 1, 4)
  base <- ok & nzchar(code_use)
  if (!any(base)) next
  m <- base & (code_use %in% valid_set | code4 %in% valid_set)
  if (any(m)) first_valid[m] <- pmin(first_valid[m], date[m], na.rm = TRUE)
  m <- base & grepl(provisional_regex, code_use)
  if (any(m)) first_prov[m] <- pmin(first_prov[m], date[m], na.rm = TRUE)
  m <- base & code3 %in% c("A40", "A41")
  if (any(m)) first_sepsis[m] <- pmin(first_sepsis[m], date[m], na.rm = TRUE)
  m <- base & (code_use %in% of_exact | grepl(of_regex, code_use))
  if (any(m)) first_of[m] <- pmin(first_of[m], date[m], na.rm = TRUE)
  m <- base & (code_use %in% imid13_exact | grepl(imid13_regex, code_use))
  if (any(m)) first_imid13[m] <- pmin(first_imid13[m], date[m], na.rm = TRUE)
  m2 <- m | (base & grepl("^M06", code_use))
  if (any(m2)) first_imid13_m06[m2] <- pmin(first_imid13_m06[m2], date[m2], na.rm = TRUE)
  m3 <- m2 | (base & grepl("^M46", code_use))
  if (any(m3)) first_imid13_incl[m3] <- pmin(first_imid13_incl[m3], date[m3], na.rm = TRUE)
  m <- base & grepl(imid12_regex, code_use)
  if (any(m)) first_imid12[m] <- pmin(first_imid12[m], date[m], na.rm = TRUE)
  if (k == 1L) {
    m <- base & (code_use %in% valid_set | code4 %in% valid_set)
    if (any(m)) first_pos_inf[m] <- date[m]
  }
}

for (k in seq_len(n9c)) {
  if (k > length(dates9)) break
  date <- hosp[[dates9[k]]]
  ok <- !is.na(date)
  if (!any(ok)) next
  first_any[ok] <- pmin(first_any[ok], date[ok], na.rm = TRUE)
}

first_tab <- data.table(eid = hosp$eid, first_any = first_any,
  first_valid = first_valid, first_prov = first_prov,
  first_sepsis = first_sepsis, first_of = first_of,
  first_imid13 = first_imid13, first_imid13_m06 = first_imid13_m06,
  first_imid13_incl = first_imid13_incl,
  first_imid12 = first_imid12, first_pos_inf = first_pos_inf)
dat <- merge(main[, .(eid, baseline, death, neutrophil, lymphocyte,
  monocyte, eosinophil, platelet, wbc, crp_x, crp_y, age, sex, bmi)],
  first_tab, by = "eid", all.x = TRUE)

lag_days <- as.integer(cfg$followup$lag_days)
cutoff <- as.Date(cfg$followup$hospital_cutoff, format = "%Y-%m-%d")
dat[, imid_before13 := !is.na(first_imid13) & !is.na(baseline) & first_imid13 < baseline]
dat[, imid_free13 := !is.na(baseline) & !imid_before13]
dat[, imid_before12 := !is.na(first_imid12) & !is.na(baseline) & first_imid12 < baseline]
dat[, imid_free12 := !is.na(baseline) & !imid_before12]
dat[, imid_before_incl := !is.na(first_imid13_incl) & !is.na(baseline) &
  first_imid13_incl < baseline]
dat[, imid_free_incl := !is.na(baseline) & !imid_before_incl]
dat[, valid_after := imid_free13 & !is.na(first_valid) & first_valid >= baseline + lag_days]
dat[, prov_after := imid_free13 & !is.na(first_prov) & first_prov >= baseline + lag_days]
dat[, sepsis_after := imid_free13 & !is.na(first_sepsis) & first_sepsis >= baseline + lag_days]
dat[, inf_of_after := imid_free13 & !is.na(first_valid) & !is.na(first_of) &
  abs(as.numeric(first_valid - first_of)) <= 7]
dat[, pos_inf_after := imid_free13 & !is.na(first_pos_inf) & first_pos_inf >= baseline + lag_days]
dat[, imid13_after := imid_free13 & !is.na(first_imid13) & first_imid13 >= baseline + lag_days]
dat[, imid13_m06_after := imid_free13 & !is.na(first_imid13_m06) &
  first_imid13_m06 >= baseline + lag_days]
dat[, imid13_incl_after := imid_free_incl & !is.na(first_imid13_incl) &
  first_imid13_incl >= baseline + lag_days]
dat[, imid12_after := imid_free12 & !is.na(first_imid12) & first_imid12 >= baseline + lag_days]
dat[, end := pmin(death, cutoff, na.rm = TRUE)]
dat[is.na(end), end := cutoff]
dat[, person_years := as.numeric(end - baseline) / 365.25]

# 2x2 多定义
neut_med <- median(dat$neutrophil[dat$imid_free13], na.rm = TRUE)
lymph_med <- median(dat$lymphocyte[dat$imid_free13], na.rm = TRUE)
neut_q67 <- as.numeric(quantile(dat$neutrophil[dat$imid_free13], 2/3,
  na.rm = TRUE))
lymph_q33 <- as.numeric(quantile(dat$lymphocyte[dat$imid_free13], 1/3,
  na.rm = TRUE))
defs <- list(
  clinical = list(nh = 7.5, ll = 1.1),
  median = list(nh = neut_med, ll = lymph_med),
  tertile = list(nh = neut_q67, ll = lymph_q33)
)
pheno_counts <- data.table()
for (d in names(defs)) {
  nh <- defs[[d]]$nh
  ll <- defs[[d]]$ll
  tmp <- dat[imid_free13 == TRUE, .(
    n = .N,
    imid13_events = sum(imid13_after, na.rm = TRUE),
    imid13_incl_events = sum(imid13_incl_after, na.rm = TRUE),
    valid_inf_events = sum(valid_after, na.rm = TRUE)
  ), by = .(pheno = fifelse(is.na(neutrophil) | is.na(lymphocyte), "missing",
    fifelse(neutrophil > nh & lymphocyte < ll, "both",
    fifelse(neutrophil > nh, "neut_high_only",
    fifelse(lymphocyte < ll, "lymph_low_only", "normal")))))]
  tmp[, definition := d]
  pheno_counts <- rbind(pheno_counts, tmp, fill = TRUE)
}
setcolorder(pheno_counts, c("definition", "pheno", "n",
  "imid13_events", "imid13_incl_events", "valid_inf_events"))
pheno_counts <- pheno_counts[order(definition, match(pheno,
  c("normal", "neut_high_only", "lymph_low_only", "both", "missing")))]

# NLR 四分位
dat[, nlr := neutrophil / lymphocyte]
nlr_breaks <- unique(quantile(dat$nlr[dat$imid_free13], 0:4/4, na.rm = TRUE))
dat[, nlr_q := cut(nlr, breaks = nlr_breaks, include.lowest = TRUE,
  labels = paste0("Q", seq_len(length(nlr_breaks) - 1L)))]
nlr_counts <- dat[imid_free13 == TRUE & !is.na(nlr_q), .(
  n = .N,
  imid13_events = sum(imid13_after, na.rm = TRUE),
  imid13_incl_events = sum(imid13_incl_after, na.rm = TRUE),
  valid_inf_events = sum(valid_after, na.rm = TRUE)
), by = nlr_q]
nlr_counts <- nlr_counts[order(nlr_q)]

# 汇总
n_main <- nrow(main)
n_link <- sum(main$eid %in% hosp$eid)
n_free13 <- sum(dat$imid_free13, na.rm = TRUE)
n_free12 <- sum(dat$imid_free12, na.rm = TRUE)
n_valid <- sum(dat$valid_after, na.rm = TRUE)
n_prov <- sum(dat$prov_after, na.rm = TRUE)
n_valid_only <- sum(dat$valid_after & !dat$prov_after, na.rm = TRUE)
n_prov_only <- sum(dat$prov_after & !dat$valid_after, na.rm = TRUE)
n_sepsis <- sum(dat$sepsis_after, na.rm = TRUE)
n_inf_of <- sum(dat$inf_of_after, na.rm = TRUE)
n_pos <- sum(dat$pos_inf_after, na.rm = TRUE)
n_imid13 <- sum(dat$imid13_after, na.rm = TRUE)
n_imid13_m06 <- sum(dat$imid13_m06_after, na.rm = TRUE)
n_imid13_incl <- sum(dat$imid13_incl_after, na.rm = TRUE)
n_imid12 <- sum(dat$imid12_after, na.rm = TRUE)
py <- sum(dat$person_years[dat$imid_free13], na.rm = TRUE)
rate <- if (py > 0) n_imid13 / py * 1000 else NA_real_

out <- data.table(metric = c("main_rows", "hospital_linked",
  "imid_free13", "imid_free12", "valid_infection", "provisional_infection",
  "valid_only", "provisional_only", "sepsis_A40_A41",
  "infection_plus_organ_failure", "valid_infection_first_position",
  "imid13_events", "imid13_M06_events", "imid13_inclusive_events",
  "imid12_events", "person_years", "imid13_per_1000py"),
  value = as.numeric(c(n_main, n_link, n_free13, n_free12, n_valid, n_prov,
    n_valid_only, n_prov_only, n_sepsis, n_inf_of, n_pos, n_imid13,
    n_imid13_m06, n_imid13_incl, n_imid12, py, rate)))

dir.create(file.path(root, "资料"), recursive = TRUE, showWarnings = FALSE)
fwrite(out, file.path(root, "资料/定义对比计数.csv"), bom = TRUE)
fwrite(pheno_counts, file.path(root, "资料/定义对比_免疫表型.csv"), bom = TRUE)
fwrite(nlr_counts, file.path(root, "资料/定义对比_NLR四分位.csv"), bom = TRUE)
info <- list(generated_at = format(Sys.time(), "%Y-%m-%dT%H:%M:%S%z"),
  max_rows = max_rows, lag_days = lag_days, cutoff = as.character(cutoff),
  input_md5 = as.list(tools::md5sum(c(main_file, hosp_file,
    cfg$files$infection_codes, cfg$files$organ_failure_codes,
    cfg$files$imid_codes))),
  note = "只读定义对比；器官衰竭用首次事件±7天近似，不是同一住院认证")
write_json(info, file.path(root, "资料/定义对比_说明.json"),
  auto_unbox = TRUE, pretty = TRUE)
print(out)
print(pheno_counts)
print(nlr_counts)
