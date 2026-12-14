# GlobalProtect 6.2.8-1057, CLI-only build

Recorded 2026-12-14 on a clean Pardus 25.2 VM (Debian 13, Python 3.13.5, XFCE) after
`apt install ./GlobalProtect_deb-6.2.8.1-1057.deb`. Never connected to a real portal.

- `<args>.txt`: raw output of `globalprotect <args> </dev/null` (pipes, no terminal), e.g.
  `show--status.txt` is `show --status`. Bytes are unchanged: many outputs start with the spinner
  clear `\r` + 71 spaces + `\r`. Exit code was 0 for every command.
- `connect-untrusted-no.txt`: `connect --portal portal.invalid` through `PtyRunner`, answering `n`
  to the certificate question.
- `connect-untrusted-yes-not-gp.txt`: `connect --portal vpn.example.com --username ali` through
  `PtyRunner`, answering `y`; the host answers but is not a GlobalProtect portal.
- `set-config--ssl-only*.txt`: `set-config --ssl-only` (the man page's bare toggle), `… yes` and
  `… no`, recorded over ssh on the same VM, where the portal locks SSL-only (`show --ssl-only` →
  `no(Not allowed to change)`). The bare form gets the usage text; `yes`/`no` are parsed and fail with
  `Set ssl-only is failed, error is  Not allowed from portal.` (#12).
- `man.txt`: `man globalprotect` (MANWIDTH=100, `col -b`).
- `help.txt` contains ANSI underline codes (`ESC[4m`), even without a terminal.

Portals are made-up or reserved names (`portal.invalid`, `vpn.example.com`); the user is the VM's
`pardus` account.
