# 🚀 Google Takeout to IDrive E2 (S3) Sync

A high-speed, cost-effective system to stream your Google Takeout archives directly to IDrive E2 (S3) using ephemeral DigitalOcean Droplets. This bypasses your home internet, moving data at **datacenter speeds** (~250Mbps+) and automatically cleans up after itself to save costs.

## 🛠️ Prerequisites

Before you begin, ensure you have the following installed on your Mac:
* **[doctl](https://github.com/digitalocean/doctl):** DigitalOcean Command Line Interface.
* **[rclone](https://rclone.org/):** Used by the monitor script to verify files in S3.
* **Google Cloud Project:** With the Drive API enabled and `credentials.json` downloaded.

---

## ⚙️ Setup & Configuration

The system relies on a single "Source of Truth" configuration file located at `~/idrive.conf`.

### 1. DigitalOcean Settings
* **DO_TOKEN:** Log in to [DigitalOcean](https://cloud.digitalocean.com/), go to **API > Tokens/Keys**, and generate a **Full Access** token.
* **SSH_KEY_ID:** Run `doctl compute ssh-key list`. Copy the numeric **ID** (e.g., `54982337`) of the key you want to use for the worker.

### 2. IDrive E2 (S3) Settings
* **S3_BUCKET:** Create a bucket (e.g., `google-takeout`) in the **Singapore** region (to match the Droplet region for maximum speed).
* **Access Keys:** Generate an S3 Access Key and Secret Key from the IDrive E2 dashboard.

### 3. Create the Config File
Create or edit `~/idrive.conf` on your Mac and paste the following, replacing the placeholders with your actual data. **Note:** Ensure there are no trailing spaces after your variables.

```ini
[idrivee2]
endpoint = your-idrive-endpoint.com
access_key_id = YOUR_S3_ACCESS_KEY
secret_access_key = YOUR_S3_SECRET_KEY

[settings]
do_token = dop_v1_your_digitalocean_token
ssh_key_id = 12345678
s3_bucket = google-takeout

```

## 📂 Project Structure
Ensure your local folder contains these files:

- launch_sync.sh: The "Trigger" that builds the cloud worker.
- check_sync.sh: The "Dashboard" to monitor progress.
- droplet_template.sh: The setup script injected into the worker.
- credentials.json: Your Google Cloud OAuth client secret.
- token.json: Generated after your first local authentication.

## 🏃 Usage
Step 0: make sure your Google drive token is set correctly

Step 1: Launch the Worker
This script validates your config, encodes your secrets, and fires off a Droplet in Singapore. It exits immediately once the server is requested.

```Bash
chmod +x launch_sync.sh
./launch_sync.sh
``` 

Step 2: Monitor the Progress
Run the monitor to see a live dashboard. It shows files completed, the current file's progress bar, and the latest logs from the cloud.

```Bash
chmod +x check_sync.sh
./check_sync.sh
```
Pro-Tip: Run watch -n 30 ./check_sync.sh to have a real-time updating dashboard in your terminal.

Step 3: Final Report
Once the sync is finished, the Droplet self-destructs (if enabled in the template). Running ./check_sync.sh again will automatically detect the Droplet is gone and pull the Final Sync Report from your S3 bucket instead.

## 🔐 Security & Costs
Streaming: Files are streamed through the Droplet's RAM. They are never saved to the Droplet's disk, meaning a small Droplet can sync a massive file.

Ephemeral: The worker is designed to delete itself the moment the sync is complete.

Cost: A standard sync usually costs less than $0.01 in DigitalOcean credits, as the worker only exists for the duration of the transfer. Data transfer fees may apply if the takeout backup is more than the transfer allowance included with the DigitalOcean Droplet.   

## ⚠️ Troubleshooting
"Key identifiers are invalid"
Check your ~/idrive.conf. This usually means there is a hidden space after your ssh_key_id. The launch_sync.sh parser is aggressive, but ensure the ID is purely numeric.

"NoSuchBucket"
Verify that the s3_bucket name in your idrive.conf matches the bucket name in the IDrive console exactly.

### Google API Errors
If you see file_cache warnings, ignore them; they are harmless. If you see 403 Rate Limit Exceeded, Google is throttling the transfer. The script will automatically retry.
