#!/bin/sh
set -eu
cd "$(dirname "$0")"
: "${OUTDIR:?Point OUTDIR at a temporary build directory on /srv/builds}"
mkdir -p "$OUTDIR"
export GOPROXY=off GO111MODULE=off CGO_ENABLED=0 GOTOOLCHAIN=local
go vet usbssh.go
go build -trimpath -ldflags '-s -w -X main.shell=/bin/sh -X main.tmp=/tmp' -o "$OUTDIR/local-test" usbssh.go
for arch in arm64 amd64 arm 386 riscv64; do
  echo "Building $arch"
  GOOS=linux GOARCH=$arch GOARM=7 go build -trimpath -ldflags '-s -w' -o "$OUTDIR/usbssh-$arch" usbssh.go
  file "$OUTDIR/usbssh-$arch"
done
