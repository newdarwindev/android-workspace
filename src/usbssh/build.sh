#!/bin/sh
# Build five static Android shell helpers. No install, no service, no listeners.
set -eu
cd "$(dirname "$0")"
: "${OUTDIR:?Set OUTDIR to a private scratch directory}"
mkdir -p "$OUTDIR"
export CGO_ENABLED=0 GOTOOLCHAIN=local
case "${AW_GO_MODE:-modules}" in
  modules)
    export GO111MODULE=on
    go mod verify
    go list -mod=readonly -deps ./... >/dev/null
    ;;
  legacy)
    # Offline rebuild with the original packaged Go tree in GOPATH.
    export GOPROXY=off GO111MODULE=off
    ;;
  *) echo "AW_GO_MODE must be modules or legacy" >&2; exit 2 ;;
esac
go vet usbssh.go
go build -trimpath -buildvcs=false -ldflags '-s -w -X main.shell=/bin/sh -X main.tmp=/tmp' -o "$OUTDIR/local-test" usbssh.go
for arch in arm64 amd64 arm 386 riscv64; do
  echo "Building $arch"
  GOOS=linux GOARCH=$arch GOARM=7 go build -trimpath -buildvcs=false -ldflags '-s -w' -o "$OUTDIR/usbssh-$arch" usbssh.go
  file "$OUTDIR/usbssh-$arch"
done
