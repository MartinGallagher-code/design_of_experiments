# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
#
# The minimum-aberration catalogue doehelper builds its fractional factorials
# from (shared_tools DOE-037), taken from FrF2's `catlg`. Writes
# doe/data/ma_catalogue.json (the designs doehelper can choose) and
# tests/reference/frf2_catalogue.json (word-length patterns to test against).
#
# Run from the repository root (see docs/validation.md):
#   docker run --rm -v "$PWD:/repo" rocker/r-ver:4.4 \
#     bash -c 'apt-get update -qq && apt-get install -y -qq libgmp-dev libglpk-dev >/dev/null &&
#              Rscript -e "install.packages(c(\"jsonlite\",\"FrF2\"),
#                          repos=\"https://cloud.r-project.org\")" >/dev/null &&
#              Rscript /repo/tests/reference/r/ma_catalogue.R /repo'

suppressMessages({
  library(jsonlite)
  library(FrF2)
})

args <- commandArgs(trailingOnly = TRUE)
repo <- if (length(args)) args[1] else "."

# catlg is ordered by run size, then number of factors, then aberration:
# the first entry for each (runs, factors) is the minimum-aberration design
# (Chen, Sun and Wu 1993 to 32 runs; Block and Mee 2005, Xu 2009 beyond).
nr <- nruns(catlg)
nf <- nfac(catlg)
first <- catlg[!duplicated(paste(nr, nf))]
fr <- nruns(first)
ff <- nfac(first)
fres <- res(first)

# The designs doehelper can be asked for: for each number of factors and
# each resolution, the smallest run size whose best design reaches it.
keep <- integer(0)
for (n in sort(unique(ff))) for (r in 3:12) {
  i <- which(ff == n & fres >= r)
  if (length(i)) keep <- c(keep, i[which.min(fr[i])])
}
keep <- sort(unique(keep))

designs <- list()
for (i in keep) {
  e <- first[[i]]
  designs[[paste(e$nruns, e$nfac, sep = ":")]] <- list(
    resolution = e$res, columns = I(as.integer(e$gen)))
}
version <- as.character(packageVersion("FrF2"))
writeLines(toJSON(list(source = paste0("FrF2 ", version, " catlg: the first (minimum-aberration) ",
                                       "design for each run size and number of factors"),
                       designs = designs),
                  auto_unbox = TRUE),
           file.path(repo, "doe", "data", "ma_catalogue.json"))

# Reference word-length patterns: up to 128 runs and 32 factors.
ref <- list()
for (i in seq_along(first)) {
  e <- first[[i]]
  if (e$nruns <= 128 && e$nfac <= 32 && e$nfac >= 4) {
    ref[[length(ref) + 1]] <- list(runs = e$nruns, factors = e$nfac, name = e$name,
                                   resolution = e$res, wlp = I(as.integer(e$WLP)),
                                   columns = I(as.integer(e$gen)))
  }
}
writeLines(toJSON(list(generated_by = paste0("tests/reference/r/ma_catalogue.R with FrF2 ", version),
                       catalogue = ref),
                  auto_unbox = TRUE, pretty = TRUE),
           file.path(repo, "tests", "reference", "frf2_catalogue.json"))
cat("wrote", length(designs), "designs and", length(ref), "reference entries\n")
