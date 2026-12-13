---
id: 2026-12-13-release-copies-keep-three-5cdf
type: fixed
scope: updates
summary:
  en: "Old copies of the program no longer pile up: at most three are kept, builds staged by hand included."
  zh: "旧的程序版本副本不再越积越多：最多保留三份，本地构建的副本也会清理。"
  fr: "Les anciennes copies du programme ne s'accumulent plus : trois au plus sont gardées, builds locaux compris."
---

At every start the server keeps at most three copies in `data/releases`, whatever they are named: the one that runs, the one to go back to, one prepared or being switched to and the ones the tray's markers name are always kept (all of them, when that is more than three), and the newest of the others fill the three. This now also runs on an installation started by hand and on a source checkout, not in a container. A folder that changed within the last hour is left alone, so a build or an update still being put there is not cleared. A copy that cannot be removed whole because one of its files is open is not offered as a version to go back to, and a later start removes what is left of it.

`scripts/stage_local_release.py` installs a staged build's dependencies as hard links into a uv cache kept in `data/uv-cache`, and says whether the links took. A build that fails or is interrupted removes the folder it started.
