"""Temporary, time-bounded permission for one workflow session and a single key."""
import copy
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
import time

stack = "HumbleChuckSite"
logical = "RecordingsBucketPolicy7D6C1F47"
run = os.environ["GITHUB_RUN_ID"]
sid = "AllTheFlowers" + run
folder = Path(os.environ["RUNNER_TEMP"])
prior = folder / "flowers-original.json"
staged = folder / "flowers-temporary.json"
role = "arn:aws:iam::559681045665:role/cdk-hnb659fds-deploy-role-559681045665-us-east-1"
scope = {"Version": "2012-10-17", "Statement": [{
    "Effect":"Allow", "Action":["cloudformation:"+a for a in
    ("CreateChangeSet","ExecuteChangeSet","DescribeChangeSet","DeleteChangeSet","DescribeStacks","DescribeStackEvents","GetTemplate")],
    "Resource":["arn:aws:cloudformation:us-east-1:559681045665:stack/HumbleChuckSite/*",
                "arn:aws:cloudformation:us-east-1:559681045665:changeSet/Flowers-"+run+"-*/*"]}]}


def require(ok, reason):
    if not ok:
        raise RuntimeError(reason)


def aws(*args, env=None):
    out = subprocess.check_output(["aws", *args, "--output", "json"], env=env)
    return json.loads(out) if out.strip() else {}


def cf(action, *args, env=None):
    return aws("cloudformation", action, "--stack-name", stack, *args, env=env)


def changes_env():
    temp = aws("sts", "assume-role", "--role-arn", role,
               "--role-session-name", "FlowersPolicy-"+run,
               "--policy", json.dumps(scope), "--duration-seconds", "1800")["Credentials"]
    return dict(os.environ, AWS_ACCESS_KEY_ID=temp["AccessKeyId"],
                AWS_SECRET_ACCESS_KEY=temp["SecretAccessKey"], AWS_SESSION_TOKEN=temp["SessionToken"])


def template():
    t = cf("get-template", "--template-stage", "Original")["TemplateBody"]
    return json.loads(t) if isinstance(t, str) else t


def stable():
    for _ in range(100):
        obj = cf("describe-stacks")["Stacks"][0]
        status = obj["StackStatus"]
        if not status.endswith("IN_PROGRESS"):
            print("FLOWERS stack status", status, flush=True)
            require(status in ("UPDATE_COMPLETE","UPDATE_ROLLBACK_COMPLETE"), status)
            return obj
        time.sleep(4)
    raise TimeoutError("Stack still busy")


def apply(before, after, path, phase):
    env = changes_env()
    name = "Flowers-" + run + "-" + phase
    def change(action):
        return cf(action, "--change-set-name", name, env=env)
    require(template() == before, "Stack changed before change set")
    cf("create-change-set", "--change-set-type", "UPDATE", "--change-set-name", name,
       "--capabilities", "CAPABILITY_NAMED_IAM", "--parameters", "ParameterKey=BootstrapVersion,UsePreviousValue=true",
       "--template-body", path.as_uri(), env=env)
    executed = False
    try:
        for _ in range(60):
            plan = change("describe-change-set")
            if plan["Status"] not in ("CREATE_PENDING", "CREATE_IN_PROGRESS"):
                break
            time.sleep(3)
        require(plan["Status"] == "CREATE_COMPLETE", plan.get("StatusReason","Change set not ready"))
        edits = [c["ResourceChange"] for c in plan["Changes"]]
        print("FLOWERS", phase, [(c["LogicalResourceId"],c["Action"],c.get("Replacement")) for c in edits], flush=True)
        require(len(edits) == 1 and not plan.get("NextToken"), "Unexpected change count")
        edit = edits[0]
        require(edit["LogicalResourceId"] == logical and edit["ResourceType"] == "AWS::S3::BucketPolicy"
                and edit["Action"] == "Modify" and edit["Replacement"] == "False", "Unexpected change")
        require(template() == before, "Stack changed during review")
        change("execute-change-set")
        executed = True
        time.sleep(6)
        stable()
        require(template() == after, "Template mismatch after " + phase)
    finally:
        if not executed:
            change("delete-change-set")


def save(file, t):
    file.write_text(json.dumps(t, separators=(",",":")))


if sys.argv[1:] == ["restore"]:
    if not staged.exists():
        sys.exit(0)
    stable()
    original = json.loads(prior.read_text())
    temporary = json.loads(staged.read_text())
    current = template()
    if current != original:
        require(current == temporary, "Stack changed independently, do not overwrite")
        apply(temporary, original, prior, "restore")
    require(template() == original, "Original stack not restored")
    print("FLOWERS verified original stack and policy restored")
else:
    stable()
    original = template()
    temporary = copy.deepcopy(original)
    policy = temporary["Resources"][logical]
    require(policy["Type"] == "AWS::S3::BucketPolicy", "Unexpected type")
    statements = policy["Properties"]["PolicyDocument"]["Statement"]
    identity = aws("sts","get-caller-identity")
    require(identity["Arn"] == "arn:aws:sts::559681045665:assumed-role/humblechuck-github-actions/Flowers-"+run,
            "Unexpected identity")
    expires = (datetime.now(timezone.utc)+timedelta(minutes=15)).strftime("%Y-%m-%dT%H:%M:%SZ")
    statements.append({"Sid": sid, "Effect": "Allow",
        "Principal":{"AWS":"arn:aws:iam::559681045665:role/humblechuck-github-actions"},
        "Action":["s3:GetObject","s3:PutObject"],
        "Resource":"arn:aws:s3:::humblechuck-recordings-559681045665-us-east-1/tracks/all-the-flowers.m4a",
        "Condition":{"DateLessThan":{"aws:CurrentTime":expires},"StringEquals":{"aws:userid":identity["UserId"]}}})
    save(prior,original)
    save(staged,temporary)
    apply(original,temporary,staged,"grant")
    print("FLOWERS session grant expires", expires, flush=True)
    time.sleep(6)
    subprocess.run([sys.executable,"scripts/replace_flowers_once.py"],check=True)
