# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 Martin J. Gallagher
#
# Published definitive screening designs to test doehelper's against
# (shared_tools DOE-038): daewr's DefScreen, which stores Jones and
# Nachtsheim's (2011) designs for 4 to 12 three-level factors. Writes
# tests/reference/daewr_dsd.json.
#
# Docker cannot mount every checkout, so the script is read from stdin and
# the JSON written to stdout. From the repository root:
#   docker run --rm -i rocker/r-ver:4.4 \
#     bash -c 'Rscript -e "install.packages(c(\"jsonlite\",\"daewr\"),
#                          repos=\"https://cloud.r-project.org\")" >/dev/null 2>&1 &&
#              cat > /tmp/dsd.R && Rscript /tmp/dsd.R' \
#     < tests/reference/r/dsd.R > tests/reference/daewr_dsd.json

suppressMessages({
  library(jsonlite)
  library(daewr)
})

designs <- list()
for (m in 4:12) {
  d <- as.matrix(DefScreen(m, randomize = FALSE))
  dimnames(d) <- NULL
  designs[[as.character(m)]] <- d
}
version <- as.character(packageVersion("daewr"))
cat(toJSON(list(generated_by = paste0("tests/reference/r/dsd.R with daewr ", version),
                source = paste0("daewr::DefScreen(m, randomize = FALSE): Jones and ",
                                "Nachtsheim (2011), J. Quality Technology 43(1), 1-15"),
                designs = designs),
           auto_unbox = TRUE, pretty = FALSE, digits = NA))
cat("\n")
