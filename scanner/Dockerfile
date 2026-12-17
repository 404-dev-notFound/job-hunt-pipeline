# Scanner sidecar image (Node 22). Base image pinned by digest.
FROM node:22-trixie-slim@sha256:8aab0e10f343ab58893adc2250a47ec2bd1d3bf0d255e2d971a3045abbaea4e1 AS deps
WORKDIR /app
COPY package.json package-lock.json ./
RUN npm ci --ignore-scripts --omit=dev && mkdir -p node_modules

FROM node:22-trixie-slim@sha256:8aab0e10f343ab58893adc2250a47ec2bd1d3bf0d255e2d971a3045abbaea4e1 AS runtime
ENV NODE_ENV=production
# The runtime needs only `node`: drop the bundled package managers and their dependency trees
# (they carried most of the image's HIGH/CRITICAL findings and are never used at run time).
RUN rm -rf /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/corepack /opt/yarn-* \
        /usr/local/bin/npm /usr/local/bin/npx /usr/local/bin/corepack /usr/local/bin/yarn /usr/local/bin/yarnpkg
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY package.json service.mjs ./
COPY lib ./lib
COPY vendor ./vendor
USER 10001:10001
EXPOSE 8080
CMD ["node", "service.mjs"]
