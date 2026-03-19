import os
import datetime
import io
import configparser
import boto3
import time
import subprocess
import logging
from botocore.config import Config
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

# --- CONFIGURATION ---
SCOPES = ['https://www.googleapis.com/auth/drive']
IDRIVE_CONF_PATH = '~/idrive.conf'
IDRIVE_SECTION = 'idrivee2'
LOG_FILE = 'sync_history.log'

# --- USER SETTINGS ---
S3_BUCKET = 'google-takeout'  # <--- UPDATE THIS
S3_FOLDER = 'google-takeout/'
CHUNK_SIZE = 20 * 1024 * 1024   # 20MB
MAX_FILE_RETRIES = 3

# --- LOGGING SETUP ---
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler(LOG_FILE),  # Writes to sync_history.log
        logging.StreamHandler()         # Also prints to your terminal
    ]
)
logger = logging.getLogger(__name__)

def get_s3_creds_from_file(config_path=IDRIVE_CONF_PATH, section=IDRIVE_SECTION):
    config = configparser.ConfigParser()
    full_path = os.path.expanduser(config_path)
    config.read(full_path)
    creds = {
        'access_key': config[section].get('access_key_id'),
        'secret_key': config[section].get('secret_access_key'),
        'endpoint': config[section].get('endpoint')
    }
    if creds['endpoint'] and not creds['endpoint'].startswith('http'):
        creds['endpoint'] = f"https://{creds['endpoint']}"
    return creds

def get_gdrive_service():
    creds = None
    if os.path.exists('token.json'):
        creds = Credentials.from_authorized_user_file('token.json', SCOPES)
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file('credentials.json', SCOPES)
            creds = flow.run_local_server(port=0)
        with open('token.json', 'w') as token:
            token.write(creds.to_json())
    return build('drive', 'v3', credentials=creds)

def get_existing_s3_files(s3_client):
    existing_files = {}
    try:
        response = s3_client.list_objects_v2(Bucket=S3_BUCKET, Prefix=S3_FOLDER)
        if 'Contents' in response:
            for obj in response['Contents']:
                name = obj['Key'].replace(S3_FOLDER, "")
                existing_files[name] = obj['Size']
    except Exception as e:
        logger.warning(f"Could not fetch S3 inventory: {e}")
    return existing_files

def upload_file_with_retries(s3_client, service, file_id, file_name, file_size_bytes):
    file_size_gb = round(file_size_bytes / (1024**3), 2)
    
    for attempt in range(1, MAX_FILE_RETRIES + 1):
        upload_id = None
        try:
            logger.info(f"🚀 Starting Sync: {file_name} ({file_size_gb} GB) - Attempt {attempt}/{MAX_FILE_RETRIES}")
            
            mpu = s3_client.create_multipart_upload(Bucket=S3_BUCKET, Key=S3_FOLDER + file_name)
            upload_id = mpu['UploadId']
            parts = []
            
            request = service.files().get_media(fileId=file_id)
            fh = io.BytesIO()
            downloader = MediaIoBaseDownload(fh, request, chunksize=CHUNK_SIZE)
            
            part_number = 1
            done = False
            while not done:
                status, done = downloader.next_chunk()
                fh.seek(0)
                data = fh.read()
                
                if data:
                    part = s3_client.upload_part(
                        Bucket=S3_BUCKET, Key=S3_FOLDER + file_name,
                        PartNumber=part_number, UploadId=upload_id,
                        Body=data
                    )
                    parts.append({'PartNumber': part_number, 'ETag': part['ETag']})
                    fh.seek(0)
                    fh.truncate(0)
                    
                    progress = int(status.progress() * 100) if status else 100
                    print(f"   ⬆️ Part {part_number} | {progress}%", end='\r')
                    part_number += 1

            s3_client.complete_multipart_upload(
                Bucket=S3_BUCKET, Key=S3_FOLDER + file_name,
                UploadId=upload_id, MultipartUpload={'Parts': parts}
            )
            logger.info(f"✅ Finished: {file_name}")
            return "synced"

        except Exception as e:
            logger.error(f"⚠️ Error on {file_name} (Attempt {attempt}): {e}")
            if upload_id:
                s3_client.abort_multipart_upload(Bucket=S3_BUCKET, Key=S3_FOLDER + file_name, UploadId=upload_id)
            
            if attempt < MAX_FILE_RETRIES:
                time.sleep(60)
            else:
                return "failed"

def sync_recent_takeouts():
    stats = {"synced": 0, "skipped": 0, "failed": 0}
    caffeinate = subprocess.Popen(['caffeinate', '-i'])
    logger.info("--- New Sync Session Started ---")
    
    try:
        s3_creds = get_s3_creds_from_file()
        s3_config = Config(retries={'max_attempts': 10, 'mode': 'standard'}, connect_timeout=300, read_timeout=300)
        s3_client = boto3.client('s3', endpoint_url=s3_creds['endpoint'], 
                                 aws_access_key_id=s3_creds['access_key'], 
                                 aws_secret_access_key=s3_creds['secret_key'], config=s3_config)

        service = get_gdrive_service()
        already_synced = get_existing_s3_files(s3_client)

        seven_days_ago = (datetime.datetime.now() - datetime.timedelta(days=7)).isoformat() + 'Z'
        folder_search = service.files().list(q="name = 'Takeout' and trashed = false", fields="files(id)").execute()
        
        if not folder_search.get('files'):
            logger.error("Takeout folder not found.")
            return
        
        folder_id = folder_search['files'][0]['id']
        query = f"'{folder_id}' in parents and createdTime > '{seven_days_ago}' and trashed = false"
        results = service.files().list(q=query, fields="files(id, name, size)").execute()
        items = results.get('files', [])

        if not items:
            logger.info("📭 No new files found in Drive.")
            return

        for item in items:
            file_name = item['name']
            file_size = int(item['size'])
            
            if file_name in already_synced and already_synced[file_name] == file_size:
                logger.info(f"⏭️  Skipped (Already in S3): {file_name}")
                stats["skipped"] += 1
                continue

            result = upload_file_with_retries(s3_client, service, item['id'], file_name, file_size)
            stats[result] += 1

    finally:
        logger.info(f"--- Session Summary: {stats['synced']} Synced, {stats['skipped']} Skipped, {stats['failed']} Failed ---")
        caffeinate.terminate()

if __name__ == '__main__':
    sync_recent_takeouts()
