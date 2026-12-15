# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
#
# Reference values for doehelper's validation suite (shared_tools DOE-030),
# computed with R so that CI never needs R. Writes tests/reference/r_values.json.
#
# Run from the repository root (see docs/validation.md):
#   docker run --rm -v "$PWD/tests/reference:/ref" rocker/r-ver:4.4 \
#     bash -c 'apt-get update -qq && apt-get install -y -qq libgmp-dev libglpk-dev >/dev/null &&
#              Rscript -e "install.packages(c(\"jsonlite\",\"rsm\",\"pwr\",\"FrF2\",\"DoE.base\"),
#                          repos=\"https://cloud.r-project.org\")" >/dev/null &&
#              Rscript /ref/r/reference.R /ref'

suppressMessages({
  library(jsonlite)
  library(rsm)
  library(pwr)
  library(FrF2)
  library(DoE.base)
})

args <- commandArgs(trailingOnly = TRUE)
ref <- if (length(args)) args[1] else "tests/reference"
data_dir <- file.path(ref, "data")

load_set <- function(id) {
  d <- fromJSON(file.path(data_dir, paste0(id, ".json")), simplifyVector = FALSE)
  rows <- d$rows
  cols <- unlist(d$columns)
  df <- as.data.frame(do.call(rbind, lapply(rows, function(r) {
    sapply(r, function(v) as.character(v))
  })), stringsAsFactors = FALSE)
  names(df) <- cols
  df$y <- as.numeric(df$y)
  df
}

anova_rows <- function(a) {
  out <- list()
  nm <- trimws(rownames(a))
  for (i in seq_along(nm)) {
    out[[nm[i]]] <- list(df = a[i, "Df"], ss = a[i, "Sum Sq"],
                         f = if (is.na(a[i, "F value"])) NULL else a[i, "F value"],
                         p = if (is.na(a[i, "Pr(>F)"])) NULL else a[i, "Pr(>F)"])
  }
  out
}

coded <- function(v) { x <- as.numeric(v); (x - (min(x) + max(x)) / 2) / ((max(x) - min(x)) / 2) }

lenth <- function(effects) {
  a <- abs(effects); m <- length(a)
  s0 <- 1.5 * median(a)
  pse <- 1.5 * median(a[a < 2.5 * s0])
  d <- m / 3
  gamma <- (1 + 0.95^(1 / m)) / 2
  list(pse = pse, df = d, me = qt(0.975, d) * pse, sme = qt(gamma, d) * pse)
}

# Effects of a two-level factorial: twice the least-squares coefficients of
# the full model in -1/+1 coding (named A, A*B, ... in doehelper's style).
twolevel_effects <- function(df, names, formula_terms) {
  X <- df
  for (n in names) X[[n]] <- if (all(df[[n]] %in% c("A", "B"))) ifelse(df[[n]] == "A", -1, 1) else coded(df[[n]])
  f <- as.formula(paste("y ~", formula_terms))
  fit <- lm(f, data = X)
  cf <- coef(fit)[-1]
  cf <- cf[!is.na(cf)]
  e <- as.list(2 * cf)
  names(e) <- gsub(":", "*", names(cf))
  list(effects = e, fit = fit)
}

out <- list(generated_by = paste(R.version.string, "with rsm", packageVersion("rsm"),
                                 "pwr", packageVersion("pwr"), "FrF2", packageVersion("FrF2"),
                                 "DoE.base", packageVersion("DoE.base")))

# One-way ANOVA: Montgomery Example 3.1 and the NIST StRD sets.
for (id in c("montgomery_ex3_1_etch_oneway", "nist_strd_sirstv", "nist_strd_smls01",
             "nist_strd_smls04", "nist_strd_smls07", "nist_strd_atmwtag")) {
  df <- load_set(id)
  df$g <- factor(df[[1]])
  df$y <- as.numeric(df$y)
  a <- anova(lm(y ~ g, data = df))
  out[[id]] <- list(between = list(df = a[1, "Df"], ss = a[1, "Sum Sq"], f = a[1, "F value"],
                                   p = a[1, "Pr(>F)"]),
                    within = list(df = a[2, "Df"], ss = a[2, "Sum Sq"]))
}

# Montgomery Example 6.1: the full 2^3 model (its residual is the pure error).
df <- load_set("montgomery_ex6_1_plasma_etch")
te <- twolevel_effects(df, c("A", "B", "C"), "A*B*C")
out$montgomery_ex6_1_plasma_etch <- list(effects = te$effects, anova = anova_rows(anova(te$fit)))

# Montgomery Example 6.2: effects of the full model; ANOVA of main effects and
# two-factor interactions (doehelper's model); Lenth on all 15 effects.
df <- load_set("montgomery_ex6_2_filtration")
te <- twolevel_effects(df, c("A", "B", "C", "D"), "A*B*C*D")
tw <- twolevel_effects(df, c("A", "B", "C", "D"), "(A+B+C+D)^2")
out$montgomery_ex6_2_filtration <- list(effects = te$effects,
                                        anova = anova_rows(anova(tw$fit)),
                                        lenth = lenth(unlist(te$effects)))

# Montgomery Example 8.1: the half fraction, its aliases and Lenth on 7 effects.
df <- load_set("montgomery_ex8_1_half_fraction")
te <- twolevel_effects(df, c("A", "B", "C", "D"), "A+B+C+D+A:B+A:C+A:D")
X <- data.frame(lapply(df[c("A", "B", "C", "D")], as.numeric), y = df$y)
al <- aliases(lm(y ~ (A + B + C + D)^2, data = X))
out$montgomery_ex8_1_half_fraction <- list(effects = te$effects,
                                           aliases = lapply(al$aliases, function(s) s),
                                           lenth = lenth(unlist(te$effects)))

# Box, Hunter and Hunter's pilot plant.
df <- load_set("bhh_pilot_plant")
te <- twolevel_effects(df, c("T", "C", "K"), "T*C*K")
out$bhh_pilot_plant <- list(effects = te$effects)

# Montgomery Example 11.2: second-order fit, lack of fit, canonical analysis.
df <- load_set("montgomery_ex11_2_ccd")
cd <- coded.data(data.frame(time = as.numeric(df$time), temp = as.numeric(df$temp), y = df$y),
                 x1 ~ (time - 85) / 5, x2 ~ (temp - 175) / 5)
fit <- rsm(y ~ SO(x1, x2), data = cd)
s <- summary(fit)
can <- canonical(fit, threshold = 0)
lof <- s$lof
out$montgomery_ex11_2_ccd <- list(
  coefficients = list(intercept = coef(fit)[["(Intercept)"]], time = coef(fit)[["FO(x1, x2)x1"]],
                      temp = coef(fit)[["FO(x1, x2)x2"]], `time*temp` = coef(fit)[["TWI(x1, x2)"]],
                      `time^2` = coef(fit)[["PQ(x1, x2)x1^2"]], `temp^2` = coef(fit)[["PQ(x1, x2)x2^2"]]),
  r_squared = s$r.squared, adj_r_squared = s$adj.r.squared,
  lack_of_fit = list(df = lof["Lack of fit", "Df"], ss = lof["Lack of fit", "Sum Sq"],
                     f = lof["Lack of fit", "F value"], p = lof["Lack of fit", "Pr(>F)"]),
  anova = anova_rows(lof),
  pure_error = list(df = lof["Pure error", "Df"], ss = lof["Pure error", "Sum Sq"]),
  stationary_point = list(coded = list(time = can$xs[["x1"]], temp = can$xs[["x2"]]),
                          natural = list(time = 85 + 5 * can$xs[["x1"]], temp = 175 + 5 * can$xs[["x2"]]),
                          predicted = predict(fit, newdata = data.frame(x1 = can$xs[["x1"]], x2 = can$xs[["x2"]]))[[1]],
                          canonical_eigenvalues = sort(can$eigen$values)),
  press = sum((residuals(fit) / (1 - hatvalues(fit)))^2))

# ChemReact in two blocks.
df <- load_set("rsm_chemreact_blocked")
cd <- coded.data(data.frame(time = as.numeric(df$time), temp = as.numeric(df$temp),
                            Block = factor(df$block), y = df$y),
                 x1 ~ (time - 85) / 5, x2 ~ (temp - 175) / 5)
fit <- rsm(y ~ Block + SO(x1, x2), data = cd)
can <- canonical(fit, threshold = 0)
lof <- summary(fit)$lof
out$rsm_chemreact_blocked <- list(
  coefficients = list(time = coef(fit)[["FO(x1, x2)x1"]], temp = coef(fit)[["FO(x1, x2)x2"]],
                      `time*temp` = coef(fit)[["TWI(x1, x2)"]], `time^2` = coef(fit)[["PQ(x1, x2)x1^2"]],
                      `temp^2` = coef(fit)[["PQ(x1, x2)x2^2"]], block2 = coef(fit)[["Block2"]]),
  lack_of_fit = list(df = lof["Lack of fit", "Df"], ss = lof["Lack of fit", "Sum Sq"]),
  pure_error = list(df = lof["Pure error", "Df"], ss = lof["Pure error", "Sum Sq"]),
  stationary_point = list(coded = list(time = can$xs[["x1"]], temp = can$xs[["x2"]]),
                          canonical_eigenvalues = sort(can$eigen$values)))

# Montgomery Example 11.5: Scheffe quadratic mixture model.
df <- load_set("montgomery_ex11_5_yarn")
X <- data.frame(x1 = as.numeric(df$x1), x2 = as.numeric(df$x2), x3 = as.numeric(df$x3), y = df$y)
fit <- lm(y ~ -1 + (x1 + x2 + x3)^2, data = X)
sm <- summary(fit)$coefficients
rss <- sum(residuals(fit)^2)
out$montgomery_ex11_5_yarn <- list(
  coefficients = setNames(as.list(sm[, 1]), gsub(":", "*", rownames(sm))),
  std_errors = setNames(as.list(sm[, 2]), gsub(":", "*", rownames(sm))),
  residual_ms = rss / df.residual(fit),
  r_squared = 1 - rss / sum((X$y - mean(X$y))^2))

# Montgomery Section 14.4: replicates as blocks, Rep x pulp the whole-plot error.
df <- load_set("montgomery_sec14_4_split_plot")
df$Rep <- factor(df$block); df$pulp <- factor(df$pulp); df$temp <- factor(df$temp)
sp <- summary(aov(y ~ Rep + pulp * temp + Error(Rep:pulp), data = df))
wp <- sp[["Error: Rep:pulp"]][[1]]; wi <- sp[["Error: Within"]][[1]]
row <- function(t, name) { i <- which(trimws(rownames(t)) == name)
  list(df = t[i, "Df"], ss = t[i, "Sum Sq"],
       f = if (is.na(t[i, "F value"])) NULL else t[i, "F value"],
       p = if (is.na(t[i, "Pr(>F)"])) NULL else t[i, "Pr(>F)"]) }
out$montgomery_sec14_4_split_plot <- list(anova = list(
  Block = row(wp, "Rep"), pulp = row(wp, "pulp"), `Whole-Plot Error` = row(wp, "Residuals"),
  temp = row(wi, "temp"), `pulp*temp` = row(wi, "pulp:temp"), `Subplot Error` = row(wi, "Residuals")))

# Power: the least favourable arrangement of k means whose extremes differ by
# D (two at +-D/2, the rest at the mean): Cohen's f = D / (sigma * sqrt(2k)).
cases <- list(c(2, 4, 1, 1, 0.05), c(2, 8, 2, 1, 0.05), c(2, 16, 1, 1, 0.05),
              c(4, 4, 75, 25, 0.01), c(4, 5, 75, 25, 0.01), c(4, 6, 75, 25, 0.01),
              c(3, 5, 10, 5, 0.05), c(4, 6, 75, 25, 0.05),
              # Cohen (1988), Exercise 8.1, p. 357: f = 0.28, k = 4, n = 20.
              c(4, 20, 0.28 * sqrt(8), 1, 0.05))
out$power <- lapply(cases, function(cs) {
  k <- cs[1]; n <- cs[2]; D <- cs[3]; sigma <- cs[4]; alpha <- cs[5]
  f <- D / (sigma * sqrt(2 * k))
  p <- pwr.anova.test(k = k, n = n, f = f, sig.level = alpha)$power
  f80 <- pwr.anova.test(k = k, n = n, power = 0.8, sig.level = alpha)$f
  t_power <- if (k == 2) pwr.t.test(n = n, d = D / sigma, sig.level = alpha)$power else NULL
  list(levels = k, per_level = n, delta = D, sigma = sigma, alpha = alpha, power = p,
       t_test_power = t_power, mde_80 = f80 * sigma * sqrt(2 * k))
})

# Minimum-aberration catalogue (FrF2): resolution and word-length pattern.
out$catalogue <- list()
for (nr in c(8, 16, 32)) for (k in 4:11) if (k > log2(nr) && k < nr) {
  d <- FrF2(nr, k, randomize = FALSE)
  e <- design.info(d)$catlg.entry[[1]]
  out$catalogue[[length(out$catalogue) + 1]] <- list(
    runs = nr, factors = k, name = e$name, resolution = e$res, wlp = e$WLP,
    generators = unname(unlist(generators(d))))
}

# Plackett-Burman 12 runs: correlation of a main effect with a two-factor
# interaction not containing it.
d <- pb(12, randomize = FALSE)
Z <- sapply(as.data.frame(d), function(v) as.numeric(as.character(v)))
out$pb12 <- list(abs_correlation = abs(cor(Z[, 1], Z[, 2] * Z[, 3])),
                 main_effect_correlation = max(abs(cor(Z)[upper.tri(cor(Z))])))

writeLines(toJSON(out, auto_unbox = TRUE, digits = NA, pretty = TRUE, null = "null"),
           file.path(ref, "r_values.json"))
cat("wrote", file.path(ref, "r_values.json"), "\n")
