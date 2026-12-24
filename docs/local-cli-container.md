# Optional Docker CLI (local only, Linux amd64)

The existing Python 3.11 frozen CLI is the fastest first try and needs no
additional package. Use this optional image when you already have Docker and
want a consistent Python 3.11 / Java 17 / hash-pinned PySpark environment for
approved, typed local Parquet. This is a CLI, not a service, distributed image,
browser, data importer or MCP server. It performs no model calls.

Build from a clean checkout, using an existing local Docker installation.
No registry is used to publish the built image. The build downloads the pinned
Python image, exact Debian JRE and hash-pinned Spark Python packages; these
downloads can be large. The image is pinned to Linux amd64 intentionally.
There is no ARM/emulation performance claim.

```bash
docker build --platform linux/amd64 -t metric-evidence:local .
```

The Python base [official amd64 manifest](https://hub.docker.com/layers/library/python/3.11-slim-bookworm/images/sha256-868a6a1e674d0095a1d8b8c1521a647d7fe811ce10f30a25cad6ab056e921411)
is CPython 3.11.18. [Debian's security archive](https://security-tracker.debian.org/tracker/source-package/openjdk-17)
lists the explicitly versioned Java 17 JRE for bookworm-security. The image
does not claim full bit-for-bit reproducible OS packages: Debian transitive
dependencies can change. Python source builds use setuptools 79.0.1 and wheel 0.46.3 included in the pinned base image; the build checks both before installing the hash-locked Spark package. If a pin is removed from the
archive, the build fails; update and revalidate the pin instead of silently
dropping it. Base image digests are not vulnerability guarantees. Earlier PySpark 3.5.1 measurements establish reproducibility, not safety for untrusted Parquet or production. The image uses the current patch-level Spark lock; see [runtime compatibility and security limits](runtime-compatibility.md). The supported scope is operator-approved, trusted local data only.

## Frozen proof

Use a Bash shell and the following restrictive flags for every command.
The container runs as UID/GID 10001, with loopback-only Spark, no external
network, no published port, no writable host mount, read-only root filesystem,
a bounded scratch tmpfs, all capabilities dropped and no new privileges.
The scratch mount explicitly permits native-library loading: Spark’s bundled
Snappy JNI library is extracted there for compressed Parquet. It remains
nonpersistent, nodev and nosuid; this is not a malicious-input sandbox.

```bash
limits=(--rm --platform linux/amd64 --network none --hostname localhost --read-only
        --tmpfs /tmp:rw,exec,nosuid,nodev,size=512m,mode=1777
        --cap-drop ALL --security-opt no-new-privileges
        --cpus 2 --memory 3g --memory-swap 3g --pids-limit 256
        --log-driver none)

docker run "${limits[@]}" metric-evidence:local list --registry examples/registry.frozen.json
docker run "${limits[@]}" metric-evidence:local run --registry examples/registry.frozen.json \
  --investigation conversion-decline
docker run "${limits[@]}" metric-evidence:local run --registry examples/registry.frozen.json \
  --investigation duplicate-session
```

The first comparison is 41/100 → 22/100, while duplicate-session is withheld.
No files are automatically published. Shell redirection, if deliberately
chosen, writes to the host, outside container protection; use a private
directory, `umask 077`, and a fresh filename, and do not share real-data packs
without authorization. `--log-driver none` avoids a retained Docker log; shell
history, terminal history and external host tools are still outside this
boundary. For the CLI's safe no-overwrite file publication use native
`--export`, not shell redirection.

## Compare an approved local export

Prepare the typed local export with the
[native import guide](normalized-event-import.md) and an operator-approved
registry with the [local evidence guide](local-evidence-packs.md). For
read-only bind mounts, use an absolute path to each intended input, not a whole
checkout or home folder:

```bash
features=/absolute/export/data/processed/session_features
registry=/absolute/analysis.registry.local.json

docker run "${limits[@]}" \
  --mount "type=bind,src=$features,dst=/app/data/processed/session_features,readonly" \
  --mount "type=bind,src=$registry,dst=/input/registry.json,readonly" \
  metric-evidence:local list --registry /input/registry.json

docker run "${limits[@]}" \
  --mount "type=bind,src=$features,dst=/app/data/processed/session_features,readonly" \
  --mount "type=bind,src=$registry,dst=/input/registry.json,readonly" \
  metric-evidence:local run --registry /input/registry.json --investigation week-over-week
```

For source-aware verification of a pack you already possess, approve it as a
third individual read-only mount:

```bash
pack=/absolute/decline.evidence-pack.json
docker run "${limits[@]}" \
  --mount "type=bind,src=$features,dst=/app/data/processed/session_features,readonly" \
  --mount "type=bind,src=$registry,dst=/input/registry.json,readonly" \
  --mount "type=bind,src=$pack,dst=/input/pack.json,readonly" \
  metric-evidence:local verify /input/pack.json --check-source --registry /input/registry.json
```

The container's nonroot UID/GID must already be authorized to read the selected
files and directories. Private native imports usually have owner-only
permissions. Do not relax permissions broadly or use a root/privileged
container. Ask an authorized administrator to provide narrowly scoped read
access or use the native CLI as the owner. Never add write access, pass model
keys, mount Docker's socket, or permit remote Spark. Real input remains
operator-controlled and must be immutable during investigation. The resource
limits bound this local run but do not validate upstream correctness, provide
a byte/scan-time preflight bound, or constitute protection against malicious
same-user code or a hostile Docker administrator.

The separate CI smoke job exercises a build and offline synthetic calls with
these flags, native pack parity and a newly generated 400-session synthetic
Parquet mount. CI is the intended acceptance gate; do not claim container
runtime support on a platform until that job succeeds.
