# Security policy

This project is in pre-release development. Include the commit and the full local image ID or profile when reporting a problem so maintainers can identify the tested version.

## Report privately

If the repository's Security advisories page offers **Report a vulnerability**, use it to start a private report. GitHub lets public repository administrators enable this feature. During private development, ask the repository owner to confirm a restricted reporting channel before sharing details. Keep suspected vulnerabilities and reproduction material out of public issues, discussions, and pull requests. [Repository security advisories](https://github.com/ivaseeq/ansible-agent-harness/security/advisories) · [GitHub private vulnerability reporting](https://docs.github.com/en/code-security/how-tos/report-and-fix-vulnerabilities/configure-vulnerability-reporting/configure-for-a-repository)

Share the affected version, profile or image ID, a concise account of the impact, and a minimal local reproduction with synthetic inputs. Remove credentials, host identifiers, and private configuration. Maintainers can use the private report to confirm affected versions, coordinate a fix, and agree on disclosure timing with the reporter.

## Local worker

The lab uses disposable Linux containers, a read-only root filesystem, a temporary working area, an unprivileged user, and no container network. The operator controls the local Docker socket and, in fixed-image mode, selects a trusted local image ID. Use synthetic file contents during tests. A requested preview diff can expose file contents to the MCP client. The client controls retention of the conversation and tool output.

## Image preparation

Catalog mode builds images through the local Docker daemon using operator-controlled profiles, Dockerfiles, and build contexts. The built-in profiles can fetch the pinned base images, hash-locked Python wheels, and the checksum-verified collection archive during preparation. Treat the build context and the Docker socket as trusted inputs. Keep credentials and unrelated local files out of the build context. [Environment setup](docs/quickstart.md#let-the-agent-choose-an-environment)

For pre-release readiness, confirm that a private reporting channel works and that an owner monitors it. These practices follow the coordinated disclosure and private reporting controls in the [OpenSSF Project Security Baseline](https://baseline.openssf.org/versions/2026-08-28#vulnerability-management).
