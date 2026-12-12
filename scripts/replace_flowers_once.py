import base64
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

bucket = "humblechuck-recordings-559681045665-us-east-1"
key = "tracks/all-the-flowers.m4a"
source = Path("recordings/all-the-flowers-demo-master.mp3")
expected = "b96e8f7519f2adc9aea281276d84a26204e508d6dee83204e383805f81eab58d"
version = "CNvrPwpqEus02whwtGV_bC7h9271Ekek"
etag = '"951aadac8d474d3e4f0a014e9ba8e04f"'


def s3(operation, options=None, output=None):
    cmd = ["aws", "s3api", operation, "--output", "json", "--bucket", bucket,
           "--key", key, "--expected-bucket-owner", "559681045665"]
    flags = {"CacheControl":"--cache-control", "ContentType":"--content-type",
             "Metadata":"--metadata", "ServerSideEncryption":"--server-side-encryption",
             "ContentDisposition":"--content-disposition", "ContentLanguage":"--content-language",
             "ContentEncoding":"--content-encoding", "Expires":"--expires", "StorageClass":"--storage-class",
             "WebsiteRedirectLocation":"--website-redirect-location", "IfMatch":"--if-match",
             "ChecksumSHA256":"--checksum-sha256"}
    for name, value in (options or {}).items():
        cmd.extend([flags[name], json.dumps(value) if name == "Metadata" else value])
    if operation == "put-object":
        cmd.extend(["--body", str(source)])
    if output:
        cmd.append(str(output))
    return json.loads(subprocess.check_output(cmd))


def check(condition, message):
    if not condition:
        raise RuntimeError(message)


def metadata(response):
    fields = ("CacheControl", "ContentDisposition", "ContentEncoding", "ContentLanguage",
              "ContentType", "Expires", "Metadata", "ServerSideEncryption", "StorageClass",
              "WebsiteRedirectLocation", "BucketKeyEnabled")
    return {field: response[field] for field in fields if field in response}


with tempfile.TemporaryDirectory() as tmp:
    digest = hashlib.sha256(source.read_bytes())
    check(digest.hexdigest() == expected, "Wrong source file")
    prev = s3("get-object", output=Path(tmp) / "previous")
    check(prev.get("VersionId") == version and prev["ETag"] == etag, "Live object changed")
    check(prev.get("ServerSideEncryption") == "AES256", "Unexpected encryption")
    check(not prev.get("TagCount") and not prev.get("MissingMeta") and not prev.get("ObjectLockMode"),
          "Unexpected tags, missing metadata or object lock")
    headers = metadata(prev)
    result = s3("put-object", {**headers, "IfMatch": etag,
                "ChecksumSHA256": base64.b64encode(digest.digest()).decode()})
    current = result.get("VersionId")
    print("Previous version", version, "New version", current, flush=True)
    check(current and current not in (version, "null"), "Missing new version")
    dest = Path(tmp) / "verified"
    after = s3("get-object", output=dest)
    check(after["VersionId"] == current, "Current version changed")
    check(metadata(after) == headers, "Metadata changed")
    check(dest.read_bytes() == source.read_bytes(), "Recording mismatch")
    print("Verified metadata and SHA-256", expected)
