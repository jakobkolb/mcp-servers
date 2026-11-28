# Build context is the repository root:  docker build -f servers/obsidian-headless/Dockerfile .
#
# The Obsidian Sync client (`ob`) for the sidecar of the mcp-obsidian pod. It used to be
# installed with `npm install -g` at every container start, which resolved whatever was current
# (including its dependencies) next to the Obsidian password and the sync encryption password.
# Here it is installed once, at build time, from package-lock.json: exact versions, each
# checked against its integrity hash.
FROM node:22.23.4-bookworm-slim
WORKDIR /app
COPY servers/obsidian-headless/package.json servers/obsidian-headless/package-lock.json ./
# better-sqlite3 (a dependency) fetches its prebuilt binary in its install script, which is
# why scripts are not disabled; --omit=dev keeps the tree to what runs.
RUN npm ci --omit=dev --no-audit --no-fund && npm cache clean --force
ENV PATH=/app/node_modules/.bin:$PATH
# The base image's `node` user, UID 1000: the user the pod's vault volume and sync state belong to.
USER 1000:1000
CMD ["ob", "--help"]
