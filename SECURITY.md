# Security Policy

## Supported versions

Only the latest release is supported. Please update before reporting:
**Device & OS → Check for Updates → Install Update**, or run
`convert2native update`.

## Reporting a vulnerability

Please report security issues privately via
[GitHub Security Advisories](https://github.com/andrizre/convert2native/security/advisories/new)
instead of a public issue. Include the version, your distro, and steps to
reproduce. You should get a first response within a week.

## Security notes

- Tarball extraction rejects absolute/`..` paths and symlinks or hardlinks
  that point outside the extraction directory.
- Package metadata fields are sanitized against newline injection.
- Self-updates and `install.sh` verify the SHA256 checksum from the GitHub
  Release and fail closed when verification is impossible.
- AppImages are unpacked with `unsquashfs` when available, without running
  the binary. The `--appimage-extract` fallback does execute the AppImage
  and is warned about in the log.
- Installing/removing packages uses your distro package manager via
  `pkexec`/`sudo`; convert2native never asks for your password itself.
