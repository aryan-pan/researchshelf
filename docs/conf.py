project = "ResearchShelf"
author = "Aryan Pan"
copyright = "%Y, Aryan Pan"

extensions = ["myst_parser"]
myst_enable_extensions = ["colon_fence"]
myst_heading_anchors = 3

html_theme = "furo"
html_title = "ResearchShelf"
html_theme_options = {"source_repository": "https://github.com/aryan-pan/researchshelf",
                      "source_branch": "main", "source_directory": "docs/"}

exclude_patterns = ["_build"]
