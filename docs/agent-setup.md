# Installing AutoApply with a local assistant

[Copy the setup prompt](../README.md#with-claude-code-or-codex) · [简体中文](agent-setup.zh-CN.md)

Use this checklist with a local assistant. Real installation and repeat-run guidance have yet to be verified independently for **Claude Code** and for **Codex**. You handle OS confirmations, passwords, keys, uploads and permissions on your device. Keep account details, cookies, documents and raw logs out of chat.

## 1. Identify the installation

- Check the OS, CPU architecture, installed applications, tray or menu bar, portable folders and running processes. Find the configured local port from the launcher. The default is 8000. On Windows, `Get-NetTCPConnection -LocalPort 8000 -State Listen` shows the owning PID. On macOS or Linux, `lsof -nP -iTCP:8000 -sTCP:LISTEN` does the same when installed. Verify the executable and its folder locally.
- **AutoApply is running.** Reuse that instance and confirm its version in *About* or the matching local release metadata. Continue at step 3. A repeated request never implies an upgrade, repair or new database.
- **AutoApply is installed but stopped.** Preserve the folder and its data. Explain that existing schedules can resume and obtain confirmation before opening its original launcher. Avoid starting a second instance from another folder.
- **A different or unknown service owns the port.** Stop before opening its address. Leave it running. Have the owner resolve the conflict or choose a free loopback port in the supported launcher settings, then verify the listener again. Keep remote access off.

## 2. Select and check a fresh install

Use the [official stable release](https://github.com/Liam-Frost/AutoApply/releases/latest) and open the README at that release tag. Check the supported OS and architecture before downloading. Use the Windows setup EXE, macOS DMG or Linux RUN file named in the [install table](../README.md#install-it-yourself). The portable asset is `AutoApply-<version>.zip` with a built interface. GitHub’s “Source code” archives and files for other systems do not qualify.

Save the asset and that release’s `SHA256SUMS.txt` together. Replace `FILE` below with its exact filename. These commands only calculate the digest.

| System | Command |
| --- | --- |
| Windows PowerShell | `Get-FileHash -Algorithm SHA256 -LiteralPath '.\FILE'` |
| macOS | `shasum -a 256 './FILE'` |
| Linux | `sha256sum './FILE'` |

Match the full 64-digit hexadecimal value to the line for that exact filename, ignoring letter case. **Stop before running or unpacking** on a wrong package, missing or ambiguous entry, or any mismatch. Recheck the tag and download from the official release. Leave an existing installation untouched.

Run a verified installer as the current user and let the user handle OS prompts. Keep the system Python, global caches and security settings intact. A package that includes its own Python may still need to download dependencies and a browser. For a first portable install, extract into a new writable folder and use `start.bat` or `./start.sh`.

## 3. Verify the local page and components

1. Check the new listener’s ownership. Open the address shown by the launcher, commonly `http://127.0.0.1:8000`. Verify the AutoApply setup, sign-in or previously authenticated page and the response from `/api/auth/state` on that same origin. Inspect only the setup and sign-in flags. Never copy the full response.
2. If setup is required, let the user create the administrator in the local page. A sign-in screen means the app is reachable with login pending. A pre-login 401 on `/api/health` does not diagnose startup failure. Do not reset an account or claim authenticated checks passed.
3. Run `autoapply doctor --deep` from this installation’s environment, after confirming it uses the correct data folder. Summarize browser startup and Word-to-PDF conversion separately. If the command is unavailable, mark it unverified. A missing converter affects Word features. It need not prevent opening the app.
4. Explain the administrator, AI connection, profile, résumé, optional cover letter, targets, sources and separate web and email permissions. Let the user make each choice.
   - **2.2.0** can scan when setup finishes. Pause before confirmation. Skip *Try one*, which can start a real application.
   - **Versions offering local preview** allow the user to paste the description and select their own material. Keep AI enhancement off unless the user selects a destination and excerpts. Review one-time scanning, schedules and automatic preparation separately.
   - **Uncertain version or controls** — pause before confirming. Do not test with a real job, create an employer account, send mail or submit anything.

## 4. Reopen and report

Closing a browser tab can leave the tray app running. Reopen from its tray or menu bar icon. For a full exit, wait for current work to finish and choose *Quit*. With permission to restart, use the same shortcut or portable launcher, verify the same folder and repeat the page check. If a restart was declined, mark reopening untested.

Report the version, masked folder, loopback address, exit and reopen steps, checks actually observed, any missing component and the next safe step. On Windows, use the logs under the installation’s `data\logs` from the same attempt. Match the attempt ID or, on older builds, correlate the start, installer and preparation times. Keep only the stage, version and redacted error code.

| Failure stage | Next check |
| --- | --- |
| Runtime or directory access | Check free space, user write access, the selected interpreter and any OS error. Code 448 alone cannot identify the cause. |
| Dependencies or browser | Distinguish a package fetch, certificate check and browser download from a browser launch failure. Retry the failed stage after resolving it. |
| Page or sign-in | Verify port ownership again and distinguish an unreachable page from a login awaiting the user. |

Preserve old files and optional components. Avoid global cache deletion, elevated workarounds and disabling protections.

## Optional LaTeX projects

You can use a finished PDF without Docker. For local compilation, start Docker with Linux containers. The app never pulls images for you. Check available disk space and download allowance, then run only the command matching your computer. Use amd64 on Windows x64. Keep the Docker socket out of network services.

**amd64**

```sh
docker pull docker.io/texlive/texlive@sha256:6f0790e2bce5a6ac74fdf2f00de752e2279f7ec464e00fbe8e0cc300e11ef699
```

**arm64**

```sh
docker pull docker.io/texlive/texlive@sha256:4283abc43f1ea94b88427f571be91285a1d13c723f85591029102e2424aabec9
```

Upload a single `.tex` file or a ZIP with local fonts, images and bibliography files. On a copy, choose the root file, engine and editable regions. Check the original output and then preview the selected material. Recheck each root separately. The build runs offline with project scripts disabled. Check the PDF and compiler settings if fonts, packages or extracted text fail validation. For accented text, try XeLaTeX or T1 encoding. You can upload a separately verified PDF as a finished document. Review the final files before sending.

## Optional verification on a disposable test copy

For maintainers, build the interface with `npm run build` in `frontend`. In the project root run `uv run pytest tests/test_onboarding_setup.py tests/test_onboarding_journeys.py tests/test_onboarding_wizard.py` with Chromium installed. These checks use synthetic inputs, temporary data and localhost. The following human checks need a separate test installation. Never point it at a live database, mailbox or employer.

| Journey | What to verify |
| --- | --- |
| E1 · First launch | Record OS, architecture, installer digest, runtime version, elapsed time and actual address. Open twice. With a synthetic PDF and a stalled model, select software and business, edit the rules and preview pasted text. Confirm no scan or application was created. |
| E2 · Upgrade | Repeat an upgrade with a short profile, custom filters, duplicate filenames and prior reviews. Compare document IDs and hashes, settings, pending mail and unresolved outcomes. Verify a second launch cannot repeat an external action. |
| E3 · Materials | Confirm eight synthetic projects. Compare software and firmware jobs, pin or exclude one project and check the changed preview and its sources. Test a final résumé, a blank Word template and a complete TeX ZIP separately. Verify an exported project by recompiling in an empty isolated folder when the engine and fonts are available. |
| E4 · Review | Keep two tabs open. Revoke a file or change a fact after preview and after approval. Check the old action is blocked, unrelated records remain usable and the local receiver gets only the reviewed bytes. Simulate lost confirmation and check for no automatic resend. |

Record the exact version, entry point, observed results and limitations. A passing browser test covers only the interactions it performs. Report real installer, tray, Word, TeX, Claude Code and Codex results separately.
