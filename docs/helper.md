# Pair a local coding client

Bryce, Nicholas, Vihaan and Jayus each use a separate device in Setup for each computer, project and client. Jayus uses Claude Code for engineering. Reading shared snapshots in the browser does not verify his coding environment. A browser-only session cannot inspect a remote computer. Run the helper in a real terminal on the computer that will run the client.

## Before pairing

1. Sign in to the Hub as yourself. Choose the intended project, open Setup and download `hub-setup.pyz` into a private local folder. This is an executable [Python zip application](https://docs.python.org/3/library/zipapp.html). Download it only from your trusted Hub. It needs Python 3.12 or newer and uses the standard library.
2. Install [Git](https://git-scm.com/install/) and use your own GitHub account. For HTTPS cloning with [GitHub CLI](https://docs.github.com/en/github-cli/github-cli/quickstart), run `gh auth login`, select GitHub.com and HTTPS, then use [`gh auth setup-git`](https://cli.github.com/manual/gh_auth_setup-git) if you want Git to use that login. Existing clones may already use SSH. Keep authorization prompts and credentials in the official clients.
3. Follow the [native sign-in steps](helper-native.md). Open a new terminal in the download folder. Verify the installed dependencies run in that terminal. Use normal user privileges and trusted programs on your PATH.

| System | Interpreter and terminal | First command |
| --- | --- | --- |
| macOS | Install [Python for macOS](https://www.python.org/downloads/macos/). Use Terminal. | `python3 -I hub-setup.pyz --hub ORIGIN` |
| Windows | Install [Python for Windows](https://docs.python.org/3/using/windows.html). Use PowerShell and native CLI executables. | `py -V:3 -I .\hub-setup.pyz --hub ORIGIN` |
| Linux | Install Python 3.12+ from your distribution's packages. Use your regular shell. | `python3 -I hub-setup.pyz --hub ORIGIN` |
| WSL | Install Linux Python, Git and the native client inside the same distribution. Keep the checkout and helper under the Linux home directory. | `python3 -I hub-setup.pyz --hub ORIGIN` |

Use Setup's generated command for the exact origin. Replace `ORIGIN` with the HTTPS scheme, host and optional port only. HTTP is accepted only on loopback, which must reach a Hub on that computer. The helper does not follow redirects, use proxy environment variables or listen for inbound connections. On Windows, shell command wrappers such as `.cmd` and `.bat` are skipped. If a CLI is available only as a wrapper, use the native installer or a separate WSL device.

## Approve changes

1. Confirm the origin. Generate the short-lived pairing code in Setup and paste it only into the hidden terminal prompt. Never include a code in a command, message or screenshot. Expired or consumed codes need replacement. Re-pairing a device can invalidate earlier credentials.
2. Confirm the printed member, project, client and device before continuing. Review the data that will be reported. Enter the absolute path to your own checkout root. Enter `-` to skip. Only approve trusted folders, including their Git settings, native settings and hooks. The helper checks that Git's top-level directory matches and that the origin resolves to the expected GitHub repository.
3. To [clone](https://git-scm.com/docs/git-clone) during pairing or Repair, choose an unused absolute directory under an existing parent. Review the source and destination before typing `yes`. A failed clone may leave a partial directory. Check access, inspect the directory manually and retry at a fresh destination. Never reset another checkout to clear a warning.
4. Approve the device's project MCP credential and its session launch preference. The helper checks the native sign-in method, negotiates MCP, inspects tools and confirms identity. Selected optional tools are checked separately. The Saver prompt adds only the displayed project skill file. Review `git status` before committing. Follow [Tools instructions](skills.md) for pinned external components and native activation. For Graphify run the helper with the isolated Python interpreter containing `graphifyy`. For Ponytail supply its plugin root containing the appropriate client manifest.
5. Use Launch and follow [native verification](helper-native.md) in the new session. The actual client must call `setup_verify` with the device ID. A native turn may consume your subscription allowance. Refresh Setup and run the separate collaboration checks.
6. Before coding, inspect `git status` and confirm your base branch with the team. In a clean checkout on that base, use `git switch -c YOUR_TASK_BRANCH` with an unused team-approved task name. Keep existing work in place and use a separate checkout if necessary.

## Recheck and recover

Append the appropriate arguments to the first command, replacing `DEVICE_ID` with the ID in Setup. Keep the same origin. Run one helper per device at a time.

| Arguments | Result |
| --- | --- |
| `--device DEVICE_ID --check` | Repeat checks and report results. No clone, credential issuance, native configuration or skill installation. |
| `--device DEVICE_ID --repair` | Offer missing local changes one at a time and check their results. Manual sign-in or installation requires another check. |
| `--device DEVICE_ID --launch` | Recheck, report and ask before starting an interactive client in the verified checkout. |
| `--device DEVICE_ID --rollback` | Close the client first. Review each removal, forget the launch preference and optionally revoke and delete this pairing. Local cleanup works offline. Confirm revocation in Setup when online. |

Rollback removes only a helper-installed Saver file at its original location with its recorded digest. It preserves changed files, existing skills, Git checkouts, branches and native settings. Removing the device record also discards its rollback history. If interrupted, inspect the displayed paths before retrying. For a lost computer revoke the device in Setup immediately. Download the latest helper and pair again on a trusted computer.

Local device records live under `~/.hackathon-hub-setup`, outside the checkout. Unix directories use private 0700 permissions and records use 0600. Windows uses [user-scoped DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata). Keep the directory private and out of shared storage. The Hub receives structured statuses, diagnostic codes, versions, OS, architecture and the approved checkout path. Command output and native login credentials stay local. The helper cannot attest to subscription balances or the behavior of untrusted plugins.
