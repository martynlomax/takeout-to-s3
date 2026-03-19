#!/bin/bash
# droplet_template.sh
set -e  # Exit immediately if a command fails

# 1. System setup
export DEBIAN_FRONTEND=noninteractive
apt-get update && apt-get install -y python3-venv python3-pip curl

# 2. Reconstruct environment
mkdir -p /root/sync
echo "BASE64_IDRIVE_CONF" | base64 -d > /root/idrive.conf
echo "BASE64_TOKEN_JSON" | base64 -d > /root/sync/token.json
echo "BASE64_CRED_JSON" | base64 -d > /root/sync/credentials.json

# 3. Create the enhanced Python sync script
cat << 'EOF' > /root/sync/sync_takeout.py
import os, datetime, io, configparser, boto3, time, logging, sys, json
from botocore.config import Config
from google.oauth2.credentials import Credentials
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

# --- CONFIG ---
IDRIVE_CONF_PATH = '/root/idrive.conf'
S3_BUCKET = 'INJECTED_S3_BUCKET'
S3_FOLDER = 'google-takeout/'
CHUNK_SIZE = 64 * 1024 * 1024 
STATUS_FILE = '/tmp/sync_stats.txt'

# --- LOGGING ---
logging.basicConfig(level=logging.INFO, filename='/var/log/takeout_sync.log',
                    format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger()
logger.addHandler(logging.StreamHandler(sys.stdout))

def write_stats(current_file, progress, completed, total):
    """Writes a machine-readable line for the check_sync.sh dashboard"""
    try:
        with open(STATUS_FILE, 'w') as f:
            f.write(f"STATUS|{current_file}|{progress}|{completed}|{total}")
    except Exception as e:
        logger.error(f"Stat write error: {e}")

def sync():
    start_time = datetime.datetime.now()
    summary = {"status": "Success", "completed": [], "failed": [], "skipped": []}
    
    # 1. Load IDrive Credentials
    config = configparser.ConfigParser(); config.read(IDRIVE_CONF_PATH)
    creds = config['idrivee2']
    s3 = boto3.client('s3', endpoint_url=f"https://{creds['endpoint']}",
                     aws_access_key_id=creds['access_key_id'],
                     aws_secret_access_key=creds['secret_access_key'],
                     config=Config(retries={'max_attempts': 10}))

    # 2. Connect to Google Drive
    g_creds = Credentials.from_authorized_user_file('/root/sync/token.json')
    service = build('drive', 'v3', credentials=g_creds)
    
    # 3. Find 'Takeout' folder
    folder_res = service.files().list(q="name = 'Takeout' and trashed = false", fields="files(id)").execute()
    if not folder_res.get('files'):
        logger.error("Takeout folder not found.")
        return
    folder_id = folder_res['files'][0]['id']
    
    # 4. Get files (last 7 days)
    last_week = (datetime.datetime.now() - datetime.timedelta(days=7)).isoformat() + 'Z'
    items = service.files().list(
        q=f"'{folder_id}' in parents and createdTime > '{last_week}' and trashed = false",
        fields="files(id, name, size)"
    ).execute().get('files', [])

    total_files = len(items)
    if total_files == 0:
        write_stats("None", 0, 0, 0)
        logger.info("No files found to sync.")
        return

    # 5. Process loop
    for idx, item in enumerate(items):
        f_name = item['name']
        f_size = int(item.get('size', 0))
        
        # Check if already in S3 (Fast Head Check)
        try:
            s3.head_object(Bucket=S3_BUCKET, Key=S3_FOLDER + f_name)
            logger.info(f"⏭️ Skipping {f_name}")
            summary["skipped"].append(f_name)
            write_stats("Scanning...", 100, idx + 1, total_files)
            continue
        except: pass

        logger.info(f"🚀 Syncing: {f_name} ({round(f_size/(1024**3), 2)} GB)")
        mpu = s3.create_multipart_upload(Bucket=S3_BUCKET, Key=S3_FOLDER + f_name)
        parts = []; part_num = 1; last_log = -1
        
        try:
            req = service.files().get_media(fileId=item['id'])
            fh = io.BytesIO()
            downloader = MediaIoBaseDownload(fh, req, chunksize=CHUNK_SIZE)
            done = False
            
            while not done:
                status, done = downloader.next_chunk()
                fh.seek(0); data = fh.read()
                if data:
                    p = s3.upload_part(Bucket=S3_BUCKET, Key=S3_FOLDER+f_name, 
                                       PartNumber=part_num, UploadId=mpu['UploadId'], Body=data)
                    parts.append({'PartNumber': part_num, 'ETag': p['ETag']})
                    fh.seek(0); fh.truncate(0); part_num += 1
                
                pct = int(status.progress() * 100) if status else 100
                write_stats(f_name, pct, idx, total_files)
                if pct >= last_log + 10:
                    logger.info(f"   ⬆️ Progress: {pct}%")
                    last_log = pct

            s3.complete_multipart_upload(Bucket=S3_BUCKET, Key=S3_FOLDER+f_name, 
                                        UploadId=mpu['UploadId'], MultipartUpload={'Parts': parts})
            summary["completed"].append(f_name)
            logger.info(f"✅ Finished: {f_name}")
            
        except Exception as e:
            logger.error(f"❌ Error {f_name}: {e}")
            summary["failed"].append(f"{f_name}: {str(e)}")
            s3.abort_multipart_upload(Bucket=S3_BUCKET, Key=S3_FOLDER+f_name, UploadId=mpu['UploadId'])

    # 6. Final Report Generation
    end_time = datetime.datetime.now()
    report = f"""
🚀 GOOGLE TAKEOUT SYNC REPORT
=============================
Finished:   {end_time.strftime('%Y-%m-%d %H:%M:%S')}
Duration:   {str(end_time - start_time).split('.')[0]}

SUMMARY:
- Total:     {total_files}
- Synced:    {len(summary['completed'])}
- Skipped:   {len(summary['skipped'])}
- Failed:    {len(summary['failed'])}

DETAILS:
{chr(10).join(['[OK] ' + f for f in summary['completed']])}
{chr(10).join(['[FAIL] ' + f for f in summary['failed']])}
"""
    with open("/tmp/sync_report.txt", "w") as f: f.write(report)
    report_key = f"{S3_FOLDER}reports/report_{end_time.strftime('%Y%m%d_%H%M')}.txt"
    s3.upload_file("/tmp/sync_report.txt", S3_BUCKET, report_key)
    logger.info(f"📄 Report uploaded to {report_key}")

if __name__ == '__main__':
    sync()
EOF

# 4. Install and Run
cd /root/sync
python3 -m venv venv
venv/bin/pip install google-api-python-client google-auth-httplib2 google-auth-oauthlib boto3
venv/bin/python3 sync_takeout.py

# 5. SELF DESTRUCT
# Un-comment the next two lines to allow the worker to delete itself when finished
DROPLET_ID=$(curl -s http://169.254.169.254/metadata/v1/id)
curl -X DELETE -H "Authorization: Bearer INJECTED_DO_TOKEN" "https://api.digitalocean.com/v2/droplets/$DROPLET_ID"
