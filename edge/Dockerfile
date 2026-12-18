# edge: static TCP relay, the only container with a published port (127.0.0.1:8765).
# Build stage pinned by digest; vet and tests run during the build. Runtime is
# `scratch`: one static binary, no shell, no package manager.
FROM golang:1.27-alpine@sha256:5f45016684b61f62471a0fb44e9f5db16a4583df2cd2897c8e601123415c124d AS build
ENV CGO_ENABLED=0 GOFLAGS=-trimpath
WORKDIR /src
COPY go.mod main.go main_test.go ./
RUN go vet ./... \
    && go test ./... \
    && go build -ldflags="-s -w" -o /out/edge .

FROM scratch
COPY --from=build /out/edge /edge
USER 10001:10001
EXPOSE 8765
ENTRYPOINT ["/edge"]
