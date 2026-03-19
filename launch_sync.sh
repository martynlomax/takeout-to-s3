#!/bin/bash
# launch_sync.sh

# --- 1. CONFIGURATION PATHS ---
CONF_FILE="$HOME/idrive.conf"
TEMPLATE_FILE="droplet_template.sh"

# --- 2. ROBUST CONFIG PARSER ---
# This function finds the [section], then the key, and cleans the output
get_conf() {
    local section=$1
    local key=$2
    awk -F'[ \t]*=[ \t]*' '/^\['"$section"'\]/{f=1;next} /^\[/{f=0} f && /^'"$key"'/{print $2; exit}' "$CONF_FILE" | tr -d '\r'
}

# --- 3. EXTRACT SETTINGS ---
if [ ! -f "$CONF_FILE" ]; then
    echo "❌ Error: Config file not found at $CONF_FILE"
    exit 1
fi

DO_TOKEN=$(get_conf "settings" "do_token")
SSH_KEY_ID=$(get_conf "settings" "ssh_key_id")
S3_BUCKET=$(get_conf "settings" "s3_bucket")
DROPLET_NAME="takeout-worker-$(date +%s)"

# --- 4. PRE-FLIGHT VALIDATION ---
echo "🔍 Validating configuration..."

MISSING=()
[ -z "$DO_TOKEN" ] && MISSING+=("do_token")
[ -z "$SSH_KEY_ID" ] && MISSING+=("ssh_key_id")
[ -z "$S3_BUCKET" ] && MISSING+=("s3_bucket")

if [ ${#MISSING[@]} -ne 0 ]; then
    echo "❌ Error: Missing keys in [settings] section of $CONF_FILE:"
    for m in "${MISSING[@]}"; do echo "   - $m"; done
    exit 1
fi

export DIGITALOCEAN_ACCESS_TOKEN="$DO_TOKEN"

if ! doctl account get > /dev/null 2>&1; then
    echo "❌ DigitalOcean Auth Failed. Check your do_token in $CONF_FILE"
    exit 1
fi

echo "✅ Configuration looks good (SSH Key: $SSH_KEY_ID)"

# --- 5. ENCODE SECRETS ---
# Note: Mac base64 adds newlines, so we use tr to strip them for the injection
echo "🔐 Encoding secrets for cloud injection..."
B64_IDRIVE=$(base64 -i "$CONF_FILE" | tr -d '\n')
B64_TOKEN=$(base64 -i token.json | tr -d '\n')
B64_CRED=$(base64 -i credentials.json | tr -d '\n')

# --- 6. PREPARE USER DATA ---
echo "📝 Preparing User Data..."
USER_DATA=$(cat "$TEMPLATE_FILE")
USER_DATA="${USER_DATA//BASE64_IDRIVE_CONF/$B64_IDRIVE}"
USER_DATA="${USER_DATA//BASE64_TOKEN_JSON/$B64_TOKEN}"
USER_DATA="${USER_DATA//BASE64_CRED_JSON/$B64_CRED}"
USER_DATA="${USER_DATA//INJECTED_DO_TOKEN/$DO_TOKEN}"
USER_DATA="${USER_DATA//INJECTED_S3_BUCKET/$S3_BUCKET}"
echo "$USER_DATA" > .tmp_user_data.sh

# --- 7. LAUNCH ---
echo "🚀 Launching Ephemeral Droplet in Singapore (sgp1)..."
DROPLET_ID=$(doctl compute droplet create "$DROPLET_NAME" \
    --region sgp1 \
    --size s-1vcpu-1gb \
    --image ubuntu-24-04-x64 \
    --ssh-keys "$SSH_KEY_ID" \
    --tag-names "takeout-sync" \
    --user-data-file .tmp_user_data.sh \
    --format ID --no-header --wait)

if [ -z "$DROPLET_ID" ]; then
    echo "❌ Droplet creation failed."
    rm .tmp_user_data.sh
    exit 1
fi

echo "------------------------------------------------"
echo "✅ SUCCESS: Droplet $DROPLET_ID is now initializing."
echo "Worker IP: $(doctl compute droplet get "$DROPLET_ID" --format PublicIPv4 --no-header)"
echo "Monitor progress with: ./check_sync.sh"
echo "------------------------------------------------"

rm .tmp_user_data.sh
