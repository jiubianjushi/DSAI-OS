# DSAI-OS v1.0.0

[简体中文](README.md) | **English**

[![CI](https://github.com/jiubianjushi/DSAI-OS/actions/workflows/ci.yml/badge.svg)](https://github.com/jiubianjushi/DSAI-OS/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

**A local-first personal data vault with encrypted storage, optional local AI, and explicit controls over how data leaves your machine.**

DSAI-OS stores content in AES-256-GCM encrypted files with a local SQLite index. Your DID and keys are created locally. Search, entity extraction and the built-in model backends run on your machine. Encrypted synchronization, plaintext export, exchange bundles and model downloads are separate paths with separate risks—there is no blanket claim that “nothing ever leaves the device.”

Read the [security boundary facts](docs/security-boundary-facts.md) before relying on the security model.

## Install

### Standalone binaries

Download the asset for your platform and `SHA256SUMS` from the [v1.0.0 release](https://github.com/jiubianjushi/DSAI-OS/releases/tag/v1.0.0).

| Platform | Asset | Run |
|---|---|---|
| Windows x64 | `dsai-windows-x64.exe` | `.\dsai-windows-x64.exe --version` |
| macOS Apple Silicon | `dsai-macos-arm64` | `chmod +x dsai-macos-arm64 && ./dsai-macos-arm64 --version` |
| Linux x64 | `dsai-linux-x64` | `chmod +x dsai-linux-x64 && ./dsai-linux-x64 --version` |

```bash
sha256sum -c --ignore-missing SHA256SUMS
```

The binaries were built by GitHub Actions from the same source as the release tag (the all-green build was a `workflow_dispatch` run after macOS arm64 tag-run queue timeouts). They are not represented as platform-signed, notarized or bit-for-bit reproducible artifacts.

### Python package

Python 3.10+ is required. Once the package is published to PyPI:

```bash
python -m pip install dsai-os
dsai --version
dsai doctor
```

The wheel and sdist are attached to the v1.0.0 GitHub Release, so a locally verified wheel can also be installed without PyPI:

```bash
python -m pip install dsai_os-1.0.0-py3-none-any.whl
```

The build and clean-environment installation are tested in this repository. See [distribution status](docs/distribution.md) for whether PyPI, winget and Homebrew publication has actually completed; repository manifests are not proof of external publication.

### From source

```bash
git clone https://github.com/jiubianjushi/DSAI-OS.git
cd DSAI-OS
python -m pip install -r requirements-lock.txt
python dsai.py --version
```

## First run

The first command creates `~/.dsai`, a local DID and an encrypted identity file. Choose a strong, unique master password, then run:

```bash
dsai doctor
dsai put ./note.txt note
dsai ls
dsai search "keyword"
```

`doctor` runs before the normal login flow so it can diagnose a bad password, missing keys or missing ciphertext instead of stopping at authentication. With a password supplied through `--password-stdin` or `DSAI_PASSWORD`, it also checks decryption and stored content. Exit codes are 0 for healthy, 5 for warnings/incomplete checks, and 1 for failures.

Back up the whole data directory, including `.keys/`, `.meta/`, `raw/` and the database. A ciphertext-only backup is not recoverable. The developers cannot reset your password or remotely unlock your data.

## Core capabilities

- **Encrypted local vault** — AES-256-GCM content, local SQLite metadata, virtual directories and content-fingerprint deduplication.
- **Import and recovery** — dry-run batch import, original filenames on export, tombstone-based deletion propagation and offline backup paths.
- **Search and local AI** — keyword/semantic retrieval, entity relationships and optional local model packages. Without a model, question answering can retrieve evidence without inventing generated text.
- **Read-only local UI** — bound to `127.0.0.1`, token/cookie protected, with idle shutdown and no write API.
- **Encrypted synchronization** — encrypted items and an encrypted manifest, version-vector conflict detection and tombstones. The built-in remote is a filesystem/mounted-directory implementation; S3/WebDAV adapters are extension points, not built-in v1.0.0 services.
- **Auditable exchange** — Ed25519 capabilities, scoped leases, egress decisions and recipient-encrypted exchange bundles.

## The egress gate

Three item policies have different meanings:

| Policy | Behavior |
|---|---|
| `open` | The covered egress action may proceed and is audited. |
| `gated` | External storage/trade/model targets require a valid capability. Human export to the local machine is allowed and audited because the data has not left that machine. |
| `never` | Deny the covered action even with a valid capability. Synchronization excludes the item and retracts its historical ciphertext from the built-in remote on a later push. |

```bash
dsai egress policy
dsai egress policy <ref> never
dsai egress cap issue --ttl 72 --limit 5
dsai egress cap list
dsai egress log 20
```

A device capability is issued only by the local user. `sync push` without one fails with `E_NO_CAP` and process exit code 6. Policy/capability denials use exit code 6, separately from execution errors.

The UDI boundary is split into three ports:

- **InternalPort** — local ACL-controlled reads and writes; no egress method.
- **EgressPort** — no unrestricted `read()`; `fetch`/`read_for` evaluates the gate before decryption.
- **IngressPort** — reviews delivered content and stores it under `/ingress/<source-id>` as `shared` + `gated`, with no-reshare tagging where required.

The gate is not an operating-system sandbox. Other software, screenshots, a compromised account or a modified client can bypass it.

## Exchange bundles

```bash
# Issue and save a scoped lease
dsai trade lease <ref> --to <recipient-did> --purpose analysis --save lease.json

# Export, inspect, and import
dsai trade export-bundle <ref> --to <recipient-did> \
  --purpose analysis --cap lease.json --out ./delivery --no-reshare
dsai trade inspect-bundle ./delivery
dsai trade import-bundle ./delivery
```

The bundle format uses Ed25519→X25519 conversion, ECDH, HKDF-SHA256 and AES-256-GCM. Item ciphertext is authenticated with AAD bound to the bundle and item reference. Manifests and license/capability JSON are **not encrypted as a whole**; inspect them before sharing.

Encryption is not anonymization. Binary items are encrypted, not field-redacted. PII detection can miss context. License terms rely on the recipient's compliance. Revoking a lease does not recall a copy already delivered. The `no-reshare` tag is enforced by this implementation on later external exports, but another implementation can ignore it.

The byte-level format is specified in [trade-protocol.md](docs/trade-protocol.md), with test vectors intended to support an independent implementation.

## Command overview

```text
put / ls / get / search / import / export   Store, retrieve and migrate content
stats / paths / ask / review               Inspect the vault and local knowledge
ui                                         Start the read-only loopback Web UI
sync pull / sync push / sync status        Encrypted multi-device synchronization
egress policy / cap / log                  Policies, device capabilities and audit
trade lease / export-bundle / import-bundle Scoped exchange and delivery
model list / import / update               Optional local model packages
key split / recover                        Offline Shamir recovery shares
rm / tombstones                            Irreversible application-layer deletion
doctor                                     Environment and vault diagnostics
```

Run `dsai help` or `dsai <command> --help` where supported for the authoritative CLI syntax. Scripts can use `--json`, `--no-prompt`, `--password-stdin`, `--offline` and documented exit codes.

## Security boundaries

| Claim | Accurate qualification |
|---|---|
| “Data never leaves the device” | False without qualification. Sync writes ciphertext; export can write plaintext; bundles are made for a recipient; model update uses the network. |
| “The remote holds only ciphertext” | True for the built-in sync format, including its encrypted manifest. It can still observe object sizes, timing and access patterns. |
| “SHA-256 proves publisher identity” | False. It checks bytes against a digest; it is not a signature or independent provenance proof. |
| “Deletion erases every copy forever” | False. Remote propagation, exports, recipient copies, snapshots and SSD wear-leveling are separate concerns. |
| “Third-party audited and formally verified” | Not true for v1.0.0. Tests and internal release checks are not an external audit. |

See the full [security boundary facts](docs/security-boundary-facts.md), [SECURITY.md](SECURITY.md), and the [egress gate specification](docs/egress-gate-spec.md).

## Documentation

- [Installation, upgrade and release process](docs/distribution.md)
- [Security boundary facts](docs/security-boundary-facts.md)
- [Egress gate specification](docs/egress-gate-spec.md)
- [Exchange bundle protocol](docs/trade-protocol.md)
- [Capability specification](docs/capability-spec.md)
- [Data lifecycle model](docs/data-lifecycle-model.md)
- [Delivery roadmap](docs/delivery-roadmap.md)
- [v1.0.0 release notes](docs/release-notes-v1.0.0.md)

## Development and verification

```bash
./venv/Scripts/python.exe -m pytest -q
./venv/Scripts/python.exe tests/smoke_cli.py
python -m build --outdir dist-pypi
python -m twine check dist-pypi/*
```

Use an isolated `HOME` and `USERPROFILE` when testing identities or packaged binaries. `DSAI_HOME` is not a supported isolation variable.

## License and disclosure

MIT. Report security issues privately using the contact in [SECURITY.md](SECURITY.md). Do not include real plaintext, private keys, master passwords or complete identity files in a report.
