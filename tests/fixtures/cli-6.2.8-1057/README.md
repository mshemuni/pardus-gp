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
- `connect-login-terminal.txt`, `connect-login-remembered-terminal.txt`: a real login to a
  portal with MFA, first and later connects (#11). **Not raw bytes**: copied from a terminal, so
  spinner clears are lost and typed input shows (the username after `Username(pardus):`; passwords
  and the OTP were not echoed). Portal, gateway and user names are replaced. The first connect asks
  for username and password twice, portal then gateway (#19); the OTP prompt is in the portal's
  language (Turkish).
- `remove-user-yes.txt`: `remove-user` through `PtyRunner`, answering `y`, on a fresh VM user with
  saved credentials from a fake local portal (#21). Cleaned output (`clean_output`), not raw bytes; the
  `y` is echoed by the CLI itself.
- `show--status-ondemand.txt`: `show --status` over ssh after a real connect and a successful
  `disconnect` (portal connects on demand): `GlobalProtect status: OnDemand mode.` (#22). Raw bytes.
- `show--status-connected.txt`: `show --status` over ssh right after a real connect with MFA through
  `PtyRunner` (M2): `GlobalProtect status: Connected`, with the same spinner clear as the disconnected
  one. Raw bytes.
- `show--error-none.txt`: `show --error` over ssh after a connect and a disconnect: `No error.`
  (#28). Raw bytes.
- `*-connected-terminal.txt`, `rediscover-network-terminal.txt`: `show --details`, `show
  --statistics`, `show --manual-gateway` and `rediscover-network` while connected to a real portal
  with MFA (#34). **Not raw bytes**: copied from a terminal like `connect-login-terminal.txt`. Names
  were replaced by the user (`SOME_DESCRIPTION`), the two IP addresses by us (`10.0.0.5`,
  `192.0.2.10`); since the gateway name was replaced, its column position in the table is not
  evidence. `show --notification` and `show --welcome-page` printed the same text as while
  disconnected, so they have no files of their own. `rediscover-network` disconnects, then asks
  only for the OTP (prompt in Turkish), not for the username or password.
- `set-preferred-gateway--name-connected.txt`, `set-log--level-debug.txt`: `set-preferred-gateway
  --name <gateway>` and `set-log --level debug` while connected to the real portal (#35), on the
  user's machine (Pardus 23, same client build). Raw bytes, exit code 0; the gateway name was
  replaced. The portal has one manual gateway: the prefer fails with `Invalid response from
  PanGPA.` as while disconnected, and `show --manual-gateway` afterwards is
  `show--manual-gateway-one.txt` (Preferred column still empty). `set-log` answers `Set is
  successful.`; GlobalProtect's own log level stays at debug.
- `connect-wrong-otp-terminal.txt`: `connect --portal <portal>` with saved credentials, a wrong OTP
  typed at `OTP Kodunu Giriniz:` (#11), recorded with `script` on the user's machine. Only the
  client's output (`script`'s first and last lines dropped; typed input is not in it); the portal
  name replaced. After the wrong code it prints `Invalid username or password:` with no newline; the
  run was then stopped with Ctrl+C, so whether that line waits for input is unknown. How
  `connect()` should treat it: #47.
- `show--status-busy.txt`: `show --status` over ssh while `connect --portal portal.invalid` waited at
  its certificate question in a pty (#41). Raw bytes; exit code **1**, nothing on stderr. The CLI
  allows one session at a time: `show --error` and `disconnect` printed the same line then.
- `show--status-other-user.txt`: `show --status` over ssh as a second VM user (`sudo -u`), while the
  agent ran for `pardus` (#62). Raw bytes; exit code 0, nothing on stderr. `show --error`, `show
  --details` and `connect --portal vpn.invalid` printed the same; `show --version` and `help` worked.
- `man.txt`: `man globalprotect` (MANWIDTH=100, `col -b`).
- `help.txt` contains ANSI underline codes (`ESC[4m`), even without a terminal.

Portals are made-up or reserved names (`portal.invalid`, `vpn.example.com`); the user is the VM's
`pardus` account.
