from typing import Literal

# The scores a Throw can earn (see GLOSSARY.md). A Match or Event stored
# without one reads as IATF.
Ruleset = Literal["iatf", "urban"]

DEFAULT_RULESET: Ruleset = "iatf"
