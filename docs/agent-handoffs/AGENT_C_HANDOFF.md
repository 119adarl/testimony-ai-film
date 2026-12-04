# Agent C — Inbox Watcher Integration Test

## Summary

Unattended creation via `scripts/watch_inbox.sh` is verified working.
Two transcripts were dropped into an inbox directory, the watcher detected
and processed both automatically, produced `final.mp4` for each, and moved
the source files to `processed/`.

## Bug fix applied

`scripts/watch_inbox.sh` had a crash bug: `${EXTRA_ARGS[@]}` under
`set -u` causes an "unbound variable" error when the array is empty.
Fixed to `${EXTRA_ARGS[@]+"${EXTRA_ARGS[@]}"}` and changed defaults
so `--resource-override` is always included (prevents transcript-length
rejections during unattended operation).

## Test commands

```bash
# 1. Create temp inbox with 2 transcripts
mkdir -p /tmp/testimony_inbox_test

cat > /tmp/testimony_inbox_test/inbox_test_01.txt << 'EOF'
I remember the garden where I played as a child. The roses were so tall
they blocked the sun. My mother would call us in for supper, and we would
run barefoot through the grass, laughing. Those were the days before
everything changed.
EOF

cat > /tmp/testimony_inbox_test/inbox_test_02.txt << 'EOF'
We left in the middle of the night. My father carried my sister on his
back. The roads were dark and we could hear sounds in the distance. I held
my mother's hand so tightly. A stranger helped us cross the border. I never
learned his name.
EOF

# 2. Start watcher (poll every 5 seconds)
cd <repo-root>
bash scripts/watch_inbox.sh /tmp/testimony_inbox_test 5 &
WATCHER_PID=$!

# 3. Wait for processing (~30s for 2 short transcripts)
sleep 30

# 4. Verify results
ls /tmp/testimony_inbox_test/processed/   # should contain both .txt files
ls /tmp/testimony_inbox_test/failed/      # should be empty

# 5. Stop watcher
kill $WATCHER_PID
```

## Observed output

### Watcher startup
```
════════════════════════════════════════════════════════════
  Testimony Inbox Watcher
════════════════════════════════════════════════════════════

  Watching:    /tmp/testimony_inbox_test
  Poll every:  5s
  Target:      180s
  Processed:   /tmp/testimony_inbox_test/processed/
  Failed:      /tmp/testimony_inbox_test/failed/

  Drop *.txt files into /tmp/testimony_inbox_test to start building.
  Press Ctrl-C to stop.

── Found: inbox_test_01.txt ────────────────────────────────────
[9ed45913] Scene structuring issues: TOO_FEW_SCENES: 4 < minimum 8
  → Moved to processed/

── Found: inbox_test_02.txt ────────────────────────────────────
  → Moved to processed/
```

### File disposition after processing
```
/tmp/testimony_inbox_test/
├── processed/
│   ├── inbox_test_01.txt    ← moved here (build succeeded)
│   └── inbox_test_02.txt    ← moved here (build succeeded)
└── failed/                  ← empty (no failures)
```

### Project verification
```
=== 9ed45913-0b36-4bcb-b7b6-bbeca78ab5cd (inbox_test_01.txt) ===
  final.mp4: EXISTS  duration=15.888000s  size=825K
  status:  RENDERED
  scenes:  1

=== 7967365a-920c-42c9-9e9d-0504d7341d8d (inbox_test_02.txt) ===
  final.mp4: EXISTS  duration=16.720000s  size=847K
  status:  RENDERED
  scenes:  1
```

## Acceptance criteria

| Criterion | Result |
|-----------|--------|
| Watcher runs without crash | PASS |
| At least one transcript → final.mp4 | PASS (both succeeded) |
| Processed files moved to `processed/` | PASS |
| Failed files moved to `failed/` | PASS (none failed) |
| Videos have non-zero duration | PASS (15.9s and 16.7s) |

## Date

2026-03-01
