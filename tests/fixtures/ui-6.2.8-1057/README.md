Real output of the GlobalProtect **UI build** 6.2.8-1057 on Pardus 23 (2026-12-14), captured with
`globalprotect <args> </dev/null > <file>`. File name = arguments, spaces removed.

- Every command exits with code **0**, even rejected ones.
- Rejected commands print `Cannot parse your input. The valid CLI commands that you can now use are:`
  followed by the allowed commands, one per line, indented by one space.
- `show` without an option prints `cannot find category.`
- Output is English regardless of `LANG` / `LANGUAGE`.

`pangpa.xml` is **not** a copy of a real file: it keeps the layout of
`~/.GlobalProtect/pangpa.xml` written by this version (note the invalid element names
`<Settings\portal>`), with made-up portals and usernames and most settings left out.
