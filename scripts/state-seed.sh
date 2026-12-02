#!/bin/bash
# Create a new, empty ext4 disk template in a private working directory.
set -eu -o pipefail
work=$(mktemp -d)
trap 'rm -f "$work/state.ext4"; rmdir "$work"' EXIT
truncate -s 32M "$work/state.ext4"
E2FSPROGS_FAKE_TIME=1700000000 /usr/sbin/mkfs.ext4 -q -F -L NATIVE_STATE \
    -U c44859a3-589a-4982-82ef-a9123d1d1e2d -m 0 \
    -E lazy_itable_init=0,lazy_journal_init=0,hash_seed=7e6db8a1-b976-48c9-9a00-406b20e59dd7 \
    "$work/state.ext4"
gzip -n -9 -c "$work/state.ext4"
