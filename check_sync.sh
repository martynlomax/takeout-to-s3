#!/bin/bash
# check_sync.sh

CONF_FILE="$HOME/idrive.conf"
get_conf() {
    awk -F ' = ' -v section="[$1]" -v key="$2" '
    $0 == section { in_section=1; next }
    in_section && $1 == key { print $2; exit }
    $0 ~ /^\[/ { in_section=0 }
    ' "$CONF_FILE" | tr -d '[:space:]'
}

BUCKET=$(get_conf "settings" "s3_bucket")
FOLDER="google-takeout/"
REPORT_DIR="reports/"

IP_ADDR=$(doctl compute droplet list --tag-name "takeout-sync" --format "PublicIPv4" --no-header | head -n 1)

if [ -z "$IP_ADDR" ]; then
    echo "📭 No active worker. Checking for final report in S3..."
    LATEST_REPORT=$(rclone --config "$CONF_FILE" lsf "idrivee2:$BUCKET/$FOLDER$REPORT_DIR" --files-only 2>/dev/null | sort | tail -n 1)
    if [ -z "$LATEST_REPORT" ]; then
        echo "❌ No reports found."
    else
        echo "📜 FINAL REPORT: $LATEST_REPORT"
        rclone --config "$CONF_FILE" cat "idrivee2:$BUCKET/$FOLDER$REPORT_DIR$LATEST_REPORT"
    fi
    exit 0
fi

echo "📊 --- CLOUD SYNC DASHBOARD ---"
STATS=$(ssh -o StrictHostKeyChecking=no -o ConnectTimeout=3 -o UserKnownHostsFile=/dev/null root@"$IP_ADDR" "cat /tmp/sync_stats.txt 2>/dev/null" || echo "")

if [[ $STATS == STATUS* ]]; then
    IFS='|' read -r prefix file pct completed total <<< "$STATS"
    echo "Overall:    [$completed / $total] files completed"
    echo "Current:    $file"
    num_blocks=$((pct / 5))
    bar=$(printf "%${num_blocks}s" | tr ' ' '█')
    spaces=$(printf "%$((20 - num_blocks))s")
    echo "Progress:   |${bar}${spaces}| $pct%"
else
    echo "Status:     Initializing..."
fi

echo "------------------------------------------------"
rclone --config "$CONF_FILE" lsl "idrivee2:$BUCKET/$FOLDER" --max-depth 1 2>/dev/null | sort -k2 | tail -n 3 | awk '{print "✅ " $4}'
