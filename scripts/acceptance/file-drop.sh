#!/usr/bin/env bash
# Run the module writer as two independent Linux users in a disposable container.
set -euo pipefail

writer=$(realpath -e "${1:?Pass the path to the File Drop server executable}")
test -f "$writer" && test -x "$writer" || exit 1
docker run --rm -i --pull=never --network none --read-only \
    --cap-drop ALL --cap-add SETUID --cap-add SETGID --security-opt no-new-privileges \
    --tmpfs /tmp:rw,noexec,nosuid,nodev,size=384m,mode=1777 --memory 640m --pids-limit 64 \
    --mount "type=bind,source=$writer,target=/writer,readonly" debian@sha256:f6b08b09a05725f9431502d3b5714f5c4576e82c1a84fa1debe0c24a7e0c3ec4 bash -seu <<'CONTAINER'
set -o pipefail
as_user() {
    local id=$1
    shift
    setpriv --reuid "$id" --regid "$id" --clear-groups -- "$@"
}
for id in 10001 10002; do
    as_user "$id" mkdir -m 700 "/tmp/$id"
    printf '%s' "$id" | as_user "$id" /writer write "/tmp/$id/inbox" report.bin 5
    test "$(as_user "$id" cat "/tmp/$id/inbox/report.bin")" = "$id"
    test "$(as_user "$id" stat -c '%u:%g:%a' "/tmp/$id/inbox/report.bin")" = "$id:$id:644"
done
for id in 10001 10002; do
    other=$((20003-id))
    if as_user "$id" cat "/tmp/$other/inbox/report.bin" >/dev/null 2>&1 ||
        printf x | as_user "$id" /writer write "/tmp/$other/inbox" forbidden.bin 1 2>/dev/null; then
        echo 'A recipient accessed the other inbox' >&2
        exit 1
    fi
    as_user "$other" test ! -e "/tmp/$other/inbox/forbidden.bin"
done
echo 'PASS separate owners, permissions and cross-user denial'

as_user 10001 bash -seu <<'TRANSFER'
set -o pipefail
cd /tmp/10001
size=$((128*1024*1024+17))
head -c "$size" /dev/urandom > source
/writer write "$PWD/inbox" report.bin "$size" < source
test "$(cat inbox/report.bin)" = 10001
test "$(stat -c '%s:%u:%g:%a' 'inbox/report (1).bin')" = "$size:10001:10001:644"
read -r digest _ < <(sha256sum source)
printf '%s  %s\n' "$digest" 'inbox/report (1).bin' | sha256sum -c -
echo "PASS $size bytes and existing destination preserved"
find inbox -mindepth 1 -print0 | sort -z > before
for announced in 4 6; do
    if printf bytes | /writer write "$PWD/inbox" report.bin "$announced" 2>/dev/null; then
        echo 'Writer accepted a size mismatch' >&2
        exit 1
    fi
    find inbox -mindepth 1 -print0 | sort -z > after
    test "$(sha256sum <before)" = "$(sha256sum <after)"
done
test "$(cat inbox/report.bin)" = 10001
printf '%s  %s\n' "$digest" 'inbox/report (1).bin' | sha256sum -c -
echo 'PASS truncated and oversized streams leave no conflicting entry'
TRANSFER
CONTAINER
