# obsidian-headless

Not an MCP server: the image of the **sync sidecar** in the mcp-obsidian pod. It carries `ob`, the Obsidian Sync client ([`obsidian-headless`](https://www.npmjs.com/package/obsidian-headless)), which keeps the vault the MCP server reads and writes in sync with Obsidian Sync.

## Why an image

The sidecar used to be a plain `node` container that ran `npm install -g obsidian-headless` at every start. That put whatever the registry served that day, together with its dependency tree, into the container that holds the Obsidian account password and the sync encryption password, and made every start depend on the npm registry. Here the package is installed once, at build time, with `npm ci` from `package-lock.json`: exact versions for all 40 packages, each checked against its integrity hash. A start needs no network for npm.

## Contents

- `ob` on the `PATH` (`/app/node_modules/.bin`), runs as the base image's `node` user (UID 1000), Node 22.23.4.
- `better-sqlite3` is the one dependency with an install script (it downloads a prebuilt binary, amd64 and arm64; the lockfile's version has both).
- State (login, sync config) is **not** in the image: the pod sets `HOME` to a volume.

## Updating `obsidian-headless`

```bash
cd servers/obsidian-headless
# change the version in package.json, then regenerate the lock (any machine with Docker):
docker run --rm --user "$(id -u):$(id -g)" -e HOME=/tmp -v "$PWD":/w -w /w \
  node:22.23.4-bookworm-slim npm install --package-lock-only --ignore-scripts --no-audit --no-fund
git diff package-lock.json   # review what moved
```

The next release builds and publishes the image; the knowledge-base bump workflow moves the sidecar's tag with the `mcp-obsidian` chart version.

## Build

```bash
docker build -f servers/obsidian-headless/Dockerfile -t obsidian-headless .   # from the repository root
docker run --rm obsidian-headless ob --version
```
