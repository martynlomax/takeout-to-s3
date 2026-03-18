import os
import datetime
import io
import configparser
import boto3
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from google.auth.transport.requests import Request
from googleapiclient.discovery import build
from googleapiclient.http import MediaIoBaseDownload

# --- CONFIGURATION ---
# If you get a 'Scope' error, delete your local 'token.json' and run again.
#SCOPES = ['https://www.googleapis.com/auth/drive.readonly']
SCOPES = ['https://www.googleapis.com/auth/drive']
IDRIVE_CONF_PATH = '~/idrive.conf'
IDRIVE_SECTION = 'idrivee2'

# --- USER SETTINGS ---
S3_BUCKET = 'google-takeout'  # <--- UPDATE THIS TO YOUR IDRIVE BUCKET
S3_FOLDER = 'google-takeout/'    # The subfolder in your bucket
CHUNK_SIZE = 32 * 1024 * 1024    # 32MB chunks for efficient 50GB+ transfers


def get_s3_creds_from_file(config_path=IDRIVE_CONF_PATH, section=IDRIVE_SECTION):
    """Parses the ~/idrive.conf file for S3 credentials."""
    config = configparser.ConfigParser()
    full_path = os.path.expanduser(config_path)
    
    if not os.path.exists(full_path):
        raise FileNotFoundError(f"Config file not found at {full_path}")
        
    config.read(full_path)
    if section not in config:
        raise ValueError(f"Section [{section}] not found in {config_path}")

    creds = {
        'access_key': config[section].get('access_key_id'),
        'secret_key': config[section].get('secret_access_key'),
        'endpoint': config[section].get('endpoint')
    }
    
    if creds['endpoint'] and not creds['endpoint'].startswith('http'):
        creds['endpoint'] = f"https://{creds['endpoint']}"
        
    return creds


def get_gdrive_service():
    """Handles Google OAuth and manages the local token.json session."""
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


def sync_recent_takeouts():
    # 1. Load IDrive Credentials
    try:
        s3_creds = get_s3_creds_from_file()
        s3_client = boto3.client(
            's3',
            endpoint_url=s3_creds['endpoint'],
            aws_access_key_id=s3_creds['access_key'],
            aws_secret_access_key=s3_creds['secret_key'],
            # Optional: Uncomment the next line if you get Signature errors
            # region_name='sg' 
        )
        print(f"✅ Credentials loaded for endpoint: {s3_creds['endpoint']}")
    except Exception as e:
        print(f"❌ S3 Config Error: {e}")
        return

    # 2. Connect to Google Drive
    service = get_gdrive_service()

    # 3. Filter for files created in the last 7 days
    seven_days_ago = (datetime.datetime.now() - datetime.timedelta(days=7)).isoformat() + 'Z'

    # 4. Find the 'Takeout' folder ID
    folder_search = service.files().list(
        q="name = 'Takeout' and mimeType = 'application/vnd.google-apps.folder' and trashed = false",
        fields="files(id)"
    ).execute()
    
    if not folder_search.get('files'):
        print("❌ 'Takeout' folder not found in your Google Drive.")
        return
    folder_id = folder_search['files'][0]['id']

    # 5. Find zip files in that folder from the last 7 days
    query = f"'{folder_id}' in parents and createdTime > '{seven_days_ago}' and trashed = false"
    results = service.files().list(q=query, fields="files(id, name, size)").execute()
    items = results.get('files', [])

    if not items:
        print("📭 No new Takeout files found from the last 7 days. Nothing to do.")
        return

    for item in items:
        file_id = item['id']
        file_name = item['name']
        file_size_gb = round(int(item['size']) / (1024**3), 2)
        print(f"\n🚀 Syncing: {file_name} ({file_size_gb} GB)")

        upload_id = None
        try:
            # Initiate S3 Multipart Upload
            mpu = s3_client.create_multipart_upload(Bucket=S3_BUCKET, Key=S3_FOLDER + file_name)
            upload_id = mpu['UploadId']
            parts = []
            
            # Setup Streaming
            request = service.files().get_media(fileId=file_id)
            fh = io.BytesIO()
            # FIXED: chunksize (not chunk_size)
            downloader = MediaIoBaseDownload(fh, request, chunksize=CHUNK_SIZE)
            
            part_number = 1
            done = False
            
            while not done:
                status, done = downloader.next_chunk()
                
                # Upload current chunk from RAM to S3
                fh.seek(0)
                data = fh.read()
                
                if data:
                    part = s3_client.upload_part(
                        Bucket=S3_BUCKET, Key=S3_FOLDER + file_name,
                        PartNumber=part_number, UploadId=upload_id,
                        Body=data
                    )
                    parts.append({'PartNumber': part_number, 'ETag': part['ETag']})
                    
                    # Reset buffer immediately to keep RAM usage flat
                    fh.seek(0)
                    fh.truncate(0)
                    
                    progress = int(status.progress() * 100) if status else 100
                    print(f"   ⬆️ Part {part_number} uploaded... {progress}%", end='\r')
                    part_number += 1

            # Finalize the multipart upload
            s3_client.complete_multipart_upload(
                Bucket=S3_BUCKET, Key=S3_FOLDER + file_name,
                UploadId=upload_id,
                MultipartUpload={'Parts': parts}
            )
            print(f"\n✅ Successfully synced {file_name} to IDrive E2.")

        except Exception as e:
            print(f"\n❌ Failed to sync {file_name}: {e}")
            if upload_id:
                print(f"   ⚠️ Aborting partial upload {upload_id}...")
                s3_client.abort_multipart_upload(
                    Bucket=S3_BUCKET, Key=S3_FOLDER + file_name, UploadId=upload_id
                )

if __name__ == '__main__':
    sync_recent_takeouts()
