FROM node:22-bookworm-slim@sha256:be979e5523c76fa4d5ca4ebd3099078f220aa47ec39c48ad5b5df9314debd6eb AS node
FROM clojure:temurin-21-tools-deps-bookworm-slim@sha256:54d9c6dfccfab60e4eb81fb6255b2af30bf509c00a8703f8da2e50f9a55d7363 AS build
COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules/npm /usr/local/lib/node_modules/npm
RUN ln -sf /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm && ln -sf /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
WORKDIR /src
COPY package.json package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY deps.edn build.clj shadow-cljs.edn ./
COPY src src
COPY env env
COPY resources resources
COPY lib lib
ENV JAVA_TOOL_OPTIONS="-Xmx2g -Dfile.encoding=UTF-8"
RUN clojure -T:build all
FROM scratch
COPY --from=build /src/target/askdata-standalone.jar /askdata-standalone.jar
