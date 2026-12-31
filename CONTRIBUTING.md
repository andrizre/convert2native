# Contributing

Thanks for your interest in Convert2Native!

## Development setup

No dependencies beyond Python 3.10+ (Tkinter for the GUI):

```bash
git clone https://github.com/andrizre/convert2native
cd convert2native
python3 src/convert2native.py          # GUI
python3 -m unittest discover -s tests  # tests
```

The whole application is one file, `src/convert2native.py`, on purpose:
it keeps installation trivial on any distro. Please keep it dependency-free
(pure standard library) — optional integrations must degrade gracefully
when the external tool is missing.

## Guidelines

- Run the test suite before opening a pull request; add a test for bug
  fixes when practical.
- UI text is Indonesian first, with English translations in the `_EN`
  dictionary — add both when you add a string.
- Security-sensitive paths (tar extraction, metadata writing, self-update,
  install script) must stay fail-closed; see `SECURITY.md`.
- Keep commits focused and describe the user-visible change.

## Reporting bugs

Use the issue templates. Include your distro, convert2native version
(`convert2native --version`), the source file type (.tar.gz/.AppImage/
.flatpak), and the log output from the dialog or terminal.
