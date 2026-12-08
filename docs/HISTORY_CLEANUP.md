# Git history cleanup: copyrighted manuals under `input/`

Status: **deferred by repo owner (2026-12-08: keep history for now)**. Nothing in this file has been run. The v1.6.1 build does not rewrite history.

## What is in history

Commit `1224534` (2026-03-30) added these files under `input/`. They were later untracked, but every clone of the repo still downloads them:

- `BAA_G4W_man_inners_uk_v4.pdf`, `BAK_PC_ManInt_ENG_072015_v22_MC.pdf`, `BAO_PC_Manual_Eng_120513.pdf`
- `BL2_PC_Long_ENG_ManInt_081712_HighRes.pdf` (Borderlands 2)
- `Fallout_manual_English.pdf`, `Fallout2_manual_EN.pdf`, `fnv_gfw_manual-10-steam.pdf`
- `Manual_EN_STM.pdf`, `SotTR_linux_launcher_EN.pdf` (Shadow of the Tomb Raider)
- `input/processed/peridot_vault.index`, `input/processed/peridot_vault.meta` (vault built from those PDFs: contains their text)
- Also added then: `research_paper_transformers.pdf`, `textbook_neural_networks.pdf`, `whitepaper_protein_folding.pdf` (check their licences too)

Check yourself: `git log --all --diff-filter=A --name-only -- input/`

Local note (2026-12-07): `git count-objects -vH` reports 14 leftover `tmp_obj_*` garbage files (~268 MB) in `.git/objects`. Those are from interrupted git operations, not the PDFs; `git gc --prune=now` removes them.

## Why it matters

The game manuals are copyrighted. A public repo that redistributes them (even only in history) invites a DMCA takedown of the whole repo. Do this **before** making the repo more public.

## Steps (run by the owner, from a fresh mirror clone, not the working checkout)

1. Back up: `git clone --mirror https://github.com/uncoalesced/Peridot.git peridot-backup.git`
2. Install git-filter-repo: `pip install git-filter-repo` (outside the Peridot venv).
3. Fresh clone to rewrite: `git clone --mirror https://github.com/uncoalesced/Peridot.git peridot-clean.git` then `cd peridot-clean.git`
4. Remove the folder from every commit: `git filter-repo --path input --invert-paths`
   (If any small text file under `input/` must stay, use `--path-glob 'input/*.pdf' --path-glob 'input/processed/*' --invert-paths` instead.)
5. Verify: `git log --all --name-only -- input/` prints nothing.
6. Force-push all refs: `git push --force --mirror`
7. GitHub keeps old objects reachable through cached views and PR refs. Open a request at https://support.github.com ("Remove data from a repository") listing the commit SHAs, asking them to purge cached views and run GC.
8. Everyone with a clone (incl. the working checkout at `E:\Peridot`) must re-clone; do not pull old branches back in. Uncommitted work: copy files out first.
9. Forks keep the old history. GitHub support can only handle forks you list; contact fork owners if any exist.
10. Open PRs based on old history must be recreated.

## Side effects

- All commit SHAs change; tags (`v1.6.0` etc.) are rewritten. Release pages keep their assets but point to new SHAs.
- CI caches and any pinned SHA references break.
