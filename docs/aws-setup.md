# AWS setup

The AWS setup is one CloudFormation stack, made from `cloud/aws-setup.yaml`, plus a few steps by hand. The steps below go from a new AWS account to running jobs.

## Who does what

Only the account owner uses the AWS console and CloudShell. They sign in with the new admin login that Step 2 makes, with MFA, and use the root user only where Steps 1, 2 and 6 say. Only the account owner deploys or updates the stack.

Everyone else uses only the AWS CLI on their own laptop, with their own keys, and so does the account owner outside the console.

Kiro never deploys or updates the stack. On a laptop, the guard hook blocks the commands that create or update stacks when Kiro runs them.

Every aws command on a laptop names its profile with `--profile`, never with `AWS_PROFILE`, because AWS keys in environment variables beat `AWS_PROFILE`. Every aws command names its region with `--region`, because an `AWS_REGION` or `AWS_DEFAULT_REGION` environment variable beats the profile's region, even with `--profile`.

The commands in CloudShell are the one exception to `--profile`. They pass only `--region`, because CloudShell runs as the login you signed in to the console with, and it has no named profiles.

The guide uses these placeholders and `config.toml` values:

- `<your-region>` is the region in `[aws].region` in `config.toml`.
- `voxelis-kiroween` is the stack's name, in `[aws].stack_name`.
- `kiroween-read` and `kiroween-runner` are your read profile and your runner profile, in `[aws].read_profile` and `[aws].runner_profile`.
- The project tag is the tag `project` with the value `voxelis-kiroween`, as in `[aws].project_tag`.

A copy that changes the stack's name or the profile names in `config.toml` uses its own names wherever the guide has these.

## What the stack makes

The stack makes a private job bucket, the role and the instance profile that job machines run with, and their security group, which lets nothing in and only HTTPS and HTTP out. It also makes the runner role, which starts and cleans up job machines, the read-only policy for everyday use, and the project group for the people who run jobs.

The job bucket's layout:

- The copies of a job's `input/` and `out/` folders go under `jobs/<job id>/input/` and `jobs/<job id>/out/`. They stay until someone deletes them.
- The copy of the job's `work/` folder goes under `work/<job id>/`. The bucket deletes each file there 60 days after its upload.

The bucket also cancels any upload that's still unfinished 7 days after it started, anywhere in the bucket, and deletes the parts it got.

## Step 1: Move the account to the paid plan

Sign in as the root user, because the admin login only comes in Step 2. In the Billing and Cost Management console, if the account is on AWS's free plan, upgrade it to the paid plan.

An account on the free plan can't use every service, and AWS closes it when its credits run out or after six months.

Leave the account's setting for IAM access to billing as it is.

## Step 2: Make the admin login

Make a new admin login, even if the account already has an IAM user with administrator access, so the setup depends on no other user in the account.

1. Signed in as the root user, open IAM, choose Users, then Create user.
2. Give the user a name that starts with the stack's name, like `voxelis-kiroween-admin`.
3. Give it console access, with a password you choose.
4. Attach AWS's managed `AdministratorAccess` policy directly.
5. Add the tag `project` with the value `voxelis-kiroween`, then create the user.
6. Sign in as the new user, with the sign-in URL on the IAM dashboard, and assign it an MFA device.

Make no access keys for the admin login. Its sign-in URL holds the account id, so keep the URL out of chats.

From here on, use the admin login instead of the root user, except for the budget in Step 6 when the Billing console refuses the admin login.

## Step 3: Check the default VPC

In the VPC console, in `<your-region>`, Your VPCs should list a VPC whose Default VPC column says Yes. If none does, choose Actions, then Create default VPC.

The stack's security group goes in the default VPC, job machines start in its default subnets, and Step 4's create command needs its id. So without a default VPC, the stack fails.

## Step 4: Deploy the stack

You deploy the stack once, from CloudShell. Only the account owner deploys the stack, never Kiro.

1. Sign in with the admin login, pick `<your-region>` in the console's region menu, and open CloudShell. If CloudShell isn't available in `<your-region>`, the console opens it in the nearest region that has it, as AWS's [CloudShell guide](https://docs.aws.amazon.com/cloudshell/latest/userguide/getting-started.html) says. That still works, because each aws command below passes `--region <your-region>`, which beats the region that CloudShell sets for its shell ([Working in AWS Regions](https://docs.aws.amazon.com/cloudshell/latest/userguide/working-with-aws-cloudshell.html#region-selection)).
2. Remove any older copy of the template with the first line below, `rm -f aws-setup.yaml`.
3. Choose Actions, then Upload file, and upload `cloud/aws-setup.yaml` from your copy of the repo. It lands in CloudShell's home folder, where the commands below find it.
4. Run the other three lines: the create command, the wait command, which waits for up to an hour, and the status check, which prints only the stack's status. Look for `CREATE_COMPLETE`.

```bash
rm -f aws-setup.yaml
aws cloudformation create-stack --stack-name voxelis-kiroween --template-body file://aws-setup.yaml --capabilities CAPABILITY_IAM --tags Key=project,Value=voxelis-kiroween --parameters ParameterKey=DefaultVpcId,ParameterValue=$(aws ec2 describe-vpcs --filters Name=is-default,Values=true --query "Vpcs[0].VpcId" --output text --region <your-region>) --region <your-region> > /dev/null
aws cloudformation wait stack-create-complete --stack-name voxelis-kiroween --region <your-region>
aws cloudformation describe-stacks --stack-name voxelis-kiroween --query "Stacks[0].StackStatus" --output text --region <your-region>
```

The create command looks up the default VPC's id inline, with `describe-vpcs` and the `is-default` filter, and passes it as the stack's one parameter, so the id isn't printed. The create command's own output is the stack's ARN, which holds the account id, so `> /dev/null` drops it. Its errors still show.

If the region has no default VPC, the lookup gives `None`, and the create command fails at once with a parameter validation error, before anything is made. Go back to Step 3, then run the create command again.

The template goes through CloudShell because `--template-body` sends it inside the request, so nothing outside the stack is made or reused. Uploading a template file in the CloudFormation console has CloudFormation keep a copy of the file in an S3 bucket outside the stack, which CloudFormation makes without the project tag, or reuses if the account already has one for the region. So don't upload the template in the console. `--template-body` takes at most 51,200 bytes, and the template stays within that.

The project tag also goes on the stack, as a stack tag, because the project group, the instance profile, the managed policies and the bucket policy take no tags in CloudFormation.

If the create fails, the wait command stops with an error, and the status check prints `ROLLBACK_COMPLETE`. The first failed event on the stack's Events tab in the CloudFormation console says why. Reading it there is fine, because it uploads nothing. Fix the cause, delete the failed stack with the delete commands below, and create it again.

```bash
aws cloudformation delete-stack --stack-name voxelis-kiroween --region <your-region>
aws cloudformation wait stack-delete-complete --stack-name voxelis-kiroween --region <your-region>
```

A failed first create leaves no job bucket behind, because CloudFormation deletes the still-empty bucket when the first create rolls back. So there's nothing to clean up by hand.

## Step 5: Add the people who run jobs

For each person who runs jobs, the account owner included:

1. In IAM, choose Users, then Create user. Give the user a name that starts with the stack's name, like `voxelis-kiroween-<name>`, and leave console access off.
2. Add the user to the group that the stack's `GroupName` output names. The output is on the stack's Outputs tab in the CloudFormation console.
3. Give the user the tag `project` with the value `voxelis-kiroween`, then create it.
4. On the user's Security credentials tab, choose Create access key, for the Command Line Interface.
5. Hand the access key id and the secret access key to that person privately, for example in person or through a password manager.

The keys go only into that person's own AWS CLI files, so never into the repo, a chat, an email or a log.

Adding someone to the group is the account owner's OK for them to run jobs on the account.

The admin login has no access keys, and neither the read profile nor the runner profile in Step 7 uses an admin's keys. So Kiro never holds admin keys.

## Step 6: Set a budget alert

Sign in with the admin login, or with the root user if the Billing console refuses the admin login. In Billing and Cost Management, choose Budgets, then Create budget. Make a monthly cost budget for an amount you pick, with an email alert, and give it the tag `project` with the value `voxelis-kiroween`.

The budget covers the whole account, because a budget for the project tag alone needs the tag turned on as a cost allocation tag, which is an account-wide billing setting.

The alert only sends an email. It stops nothing.

Leave the account's setting for IAM access to billing as it is.

## Step 7: Set up your AWS CLI profiles

Each person who runs jobs, the account owner included, does this once, in their own terminal and not through Kiro. Each command below passes `--profile` and `--region <your-region>`.

1. Install the AWS CLI v2.
2. Make your read profile from your access keys from Step 5:

   ```
   aws configure --profile kiroween-read --region <your-region>
   ```

   It asks for the access key id, the secret access key, the default region (type `<your-region>`) and the output format (`json`).

   If `aws configure` ends by offering to configure AWS skills and the AWS MCP server for your AI coding agent, answer `n`, because Kiro gets AWS access only through your two profiles.

3. Make your runner profile, which assumes the runner role with your read profile's keys. The first line reads the runner role's ARN from the stack's `RunnerRoleArn` output with your read profile, and writes it into your runner profile. In PowerShell:

   ```powershell
   aws configure set role_arn (aws cloudformation describe-stacks --stack-name voxelis-kiroween --query "Stacks[0].Outputs[?OutputKey=='RunnerRoleArn'].OutputValue" --output text --profile kiroween-read --region <your-region>) --profile kiroween-runner --region <your-region>
   ```

   In bash:

   ```bash
   aws configure set role_arn "$(aws cloudformation describe-stacks --stack-name voxelis-kiroween --query "Stacks[0].Outputs[?OutputKey=='RunnerRoleArn'].OutputValue" --output text --profile kiroween-read --region <your-region>)" --profile kiroween-runner --region <your-region>
   ```

   If the inner command prints an error instead, nothing useful is written: fix your read profile and run the line again. Then, in either shell, make your read profile the runner profile's source profile, and set the runner profile's region:

   ```
   aws configure set source_profile kiroween-read --profile kiroween-runner --region <your-region>
   aws configure set region <your-region> --profile kiroween-runner --region <your-region>
   ```

4. Run the two checks. Each prints only the stack's status, like `CREATE_COMPLETE` or `UPDATE_COMPLETE`. The second one shows that your runner profile can assume the runner role.

   ```
   aws cloudformation describe-stacks --stack-name voxelis-kiroween --query "Stacks[0].StackStatus" --output text --profile kiroween-read --region <your-region>
   aws cloudformation describe-stacks --stack-name voxelis-kiroween --query "Stacks[0].StackStatus" --output text --profile kiroween-runner --region <your-region>
   ```

The runner role's ARN holds the account id, so it goes only into your own AWS CLI config file, `~/.aws/config`, or `%USERPROFILE%\.aws\config` on Windows. The `role_arn` line writes it there without printing it.

AWS error messages can hold the account id, so don't paste them into a chat. Don't use `aws sts get-caller-identity` as a check, because it prints the account id.

The runner profile's credentials last an hour, and the AWS CLI renews them from your read profile.

Your read profile's keys can also assume the runner role, because the project group allows that. So the line between the two profiles is Kiro's approval prompt, the spend guard in `cloud/spend.py` and the rules in `.kiro/steering/rules.md`, not IAM.

## Step 8: Ask for GPU quota

The GPU quota is "Running On-Demand G and VT instances", with the quota code `L-DB2E81BA`. It counts vCPUs, per account and per region. A job machine counts 4 vCPUs for an xlarge, 8 for a 2xlarge, 16 for a 4xlarge and 32 for an 8xlarge.

The instance types that job machines use:

| Instance type | vCPUs | GPU | What it's for |
|---|---|---|---|
| g5.xlarge | 4 | 1 NVIDIA A10G | The smoke test |
| g5.8xlarge | 32 | 1 NVIDIA A10G | Fast and default jobs, and making the machine image |
| g5.4xlarge | 16 | 1 NVIDIA A10G | Fast and default jobs and making the machine image, when the quota is under 32 vCPUs or AWS has no g5.8xlarge to give |
| g6e.4xlarge | 16 | 1 NVIDIA L40S | Quality jobs |
| g6.4xlarge | 16 | 1 NVIDIA L4 | Fallback |
| g5.2xlarge | 8 | 1 NVIDIA A10G | Fallback |
| g6.2xlarge | 8 | 1 NVIDIA L4 | Fallback |
| g6e.2xlarge | 8 | 1 NVIDIA L40S | Fallback |

The runner role refuses every instance type outside this table, so using another type means changing `cloud/aws-setup.yaml` and updating the stack.

A new account starts at 0, so no job can start until AWS approves an increase. The account owner asks for one, signed in with the admin login:

1. Open the Service Quotas console, and pick `<your-region>` in the console's region menu.
2. Choose AWS services, then Amazon Elastic Compute Cloud (Amazon EC2).
3. Choose "Running On-Demand G and VT instances", then Request increase at account level.
4. Ask for 32 vCPUs, so fast and default jobs can run on a g5.8xlarge.

You can read the quota and the requests to raise it on your laptop, with your read profile. The first command below prints the quota's value, a number like `32.0`. The second prints the status and the asked-for value of each request, in lines like `CASE_OPENED 32.0`, and leaves out each request's ARNs and requester.

```
aws service-quotas get-service-quota --service-code ec2 --quota-code L-DB2E81BA --query "Quota.Value" --output text --profile kiroween-read --region <your-region>
aws service-quotas list-requested-service-quota-change-history-by-quota --service-code ec2 --quota-code L-DB2E81BA --query "RequestedQuotas[].[Status,DesiredValue]" --output text --profile kiroween-read --region <your-region>
```

## Opening a shell on a job machine

Install the Session Manager plugin for the AWS CLI. Then, in your own terminal, open a shell with your runner profile, with the job machine's instance id in place of `<instance-id>`:

```
aws ssm start-session --target <instance-id> --profile kiroween-runner --region <your-region>
```

It works only on machines with the project tag. You can end or resume only the shells that your own runner session started. Session Manager ends an idle shell after its idle timeout, 20 minutes unless the account's preferences say otherwise, and every shell ends with its machine.

Kiro doesn't open shells.

## The website

The upload and reconstruction app runs on AWS. The public [Kiroween demo](https://kiroween.voxelis.in/) has its own [Cloudflare deployment](public-demo.md) and opens a sample without an account.

The website is one Lambda function with a public URL, one on-demand DynamoDB table and a log group, all in the stack. Judges sign in with one shared account, upload a video straight to the job bucket's `uploads/`, pick a preset and press Start. The website checks the video, takes a reservation against its limits and starts the job through the same code as `uv run python -m cloud.start`. It shows each job's status, its 3D viewer and one download, and the job's owner can make a secret share link that shows one finished job's result and viewer to anyone who has it, without signing in, until the owner turns it off.

The website also runs on [splattr.voxelis.in](https://splattr.voxelis.in/) through a Cloudflare Worker, and an account can turn a scene into a home listing with its own public link and enquiry form. [splattr.md](splattr.md) says how to set up the domain and how listings work.

### The limits and the one yes

The website starts at most 10 jobs and reserves at most $52 a UTC day, and at most $500 in total, until 08:00 UTC on 4 February 2027, when it stops starting jobs. The numbers are in `[website]` in `config.toml`. Each job reserves its preset's worst case: the dearest machine on its fallback list for its time cap plus 5 minutes, $5.15 for fast, $7.62 for default and $18.41 for quality. A reservation is never settled against the real cost, so the real spend stays below the counters.

The account owner's `APPROVED_SPEND=1` on the deploy command is the one yes for every job the website starts within those limits, whoever starts them, the team included. A job started by hand with `cloud.start` still needs its own yes. Changing a limit needs a redeploy, and so a new yes. The website itself never holds the spend variable.

### What it costs

While nobody uses it, about nothing: Lambda bills per request, the table is on demand, the function URL is free, and the log keeps 30 days. Only the GPU machines it starts cost real money, within the limits above.

### The CloudShell steps

Only the account owner runs the deploy, account and showcase commands, in CloudShell signed in with the admin login, in us-east-1. Kiro never runs them, and the guard hook blocks them on a laptop. CloudShell keeps only the home folder between sessions, so run these again in each session. First check that `echo $AWS_EXECUTION_ENV` prints `CloudShell`.

```bash
export VOXELIS=/tmp/voxelis-website
export XDG_CACHE_HOME="$VOXELIS/cache" PIP_CACHE_DIR="$VOXELIS/cache/pip"
mkdir -p "$VOXELIS"
sudo dnf install -y python3.11 python3.11-pip
git clone --depth 1 https://github.com/Voxelis-Org/Voxelis-Kiroween.git "$VOXELIS/repo"
cd "$VOXELIS/repo"
python3.11 -m app.lockfile app/uv.lock > "$VOXELIS/requirements.txt"
python3.11 -m pip install --target "$VOXELIS/site" --no-deps --require-hashes --only-binary=:all: --no-cache-dir -r "$VOXELIS/requirements.txt"
export PYTHONPATH="$VOXELIS/site"
```

### Deploying it

```bash
APPROVED_SPEND=1 python3.11 -m app.deploy
```

It builds the bundle from the clone's commit, uploads it to `website/<commit>.zip` in the job bucket and makes a change set without executing it. It prints one line per change and the change set's name. Review it with the `describe-change-set` command it prints, and look for `WebsiteTable`, `WebsiteFunction` or `WebsiteFunctionUrl` with a replacement of `True` or `Conditional`: a new table would reset the limit counters and the accounts, and a new function or URL would change the judges' address. The one expected exception: every code update shows `Modify WebsiteFunctionUrl Conditional` next to `Modify WebsiteFunction False`. The URL's only input that can change is the function's ARN, and an update that doesn't replace the function keeps it, so the deploy command accepts that pair. The deploy command already refuses a change set that removes, adds or replaces the table, or removes or replaces the function or its URL, once the website is deployed, and any other `Conditional` on them. If the change set looks right, run the `execute-change-set` command it prints, then `aws cloudformation wait stack-update-complete --stack-name voxelis-kiroween --region us-east-1`. The address is the stack's `WebsiteUrl` output. The first request after the first deploy can take a few seconds more while the function's policy attaches.

### The judges' account

```bash
python3.11 -m app.account_command judges
```

It prints the new password once. Give the judges the address, the name and the password. `--new-password` makes a new password and signs the account out everywhere, and `--remove` removes the account's sessions, uploads and job list, and keeps the job bucket's files.

### The showcase

```bash
python3.11 -m app.showcase_command add <job id> --title "The old mill" --licence own
python3.11 -m app.showcase_command list
python3.11 -m app.showcase_command remove <job id>
```

A showcase entry is a finished job that every signed-in account can open. `--licence` is `own`, `cc0`, `cc-by`, `cc-by-sa` or `pexels`, and `cc-by` and `cc-by-sa` need `--credit` with the footage's author. `list` prints each entry's job ID, title, licence, credit, and whether it's `shown` or `hidden`.

An entry starts hidden, whether this command or the app adds it, and so does every entry from before the public showcase. Only shown entries are public, at `/showcase` and `/showcase/<job id>` with no sign-in. The accounts in `[website] showcase_owners` in `config.toml` (today `samarth`) get the showcase manager at `/owner/showcase` in the app, linked from their job list. It adds and removes finished jobs, shows or hides them, sets their order, marks one featured (`/showcase/featured` opens it), changes the title, licence and credit, and sets each entry's viewer and game settings: the horizontal field of view, the start view (from the "Use this view" button on the job's page), full screen, tour, haunted mode, move speed, Pumpkin smash and its game layout ([docs/pumpkin-smash.md](pumpkin-smash.md)). Its tour stops are named views the tour walks in order: the owner adds one on the job's page by naming the view and pressing Add tour stop, and the manager moves them up and down or removes them, at most `showcase_max_stops` (12) with names of at most `showcase_stop_name_chars` (40) characters. With none, the tour picks its own views from the filmed cameras ([app/viewer/README.md](../app/viewer/README.md#the-tour)). With nothing shown, `/showcase` says no rooms are shown yet and links to Splattr's homepage, and with nothing featured `/showcase/featured` goes to `/showcase`.

A public entry's page loads only the job's `out/clean.sog`, `out/cameras.json` and its settings, through redirects to presigned links that last `showcase_link_seconds`. `clean.ply`, `train.ply`, downloads, job pages and every other job stay behind the sign-in.

A splat edited by hand after training, like one with the laptop logos taken out, goes in the job's `out/` as `[website] showcase_sog` (`showcase.sog`). Upload it in the S3 console, or in CloudShell with `aws s3 cp clean.sog s3://<bucket>/jobs/<job id>/out/showcase.sog`. While the job has that file, its public entry's `/showcase/<job id>/clean.sog` redirects to it and the page says `showcase_sog_note` ("Laptop logos removed by hand after training"). The job's own page, its download and its `clean.sog` stay as the pipeline made them, and the showcase manager says which file each entry serves. Delete `showcase.sog` to go back to `clean.sog`.

### The sample video

`[website] sample_video_key` (`samples/IMG_0653-no-audio.mov`) is our own video for judges with none to hand. Upload it once to the job bucket, in the S3 console or in CloudShell with `aws s3 cp IMG_0653-no-audio.mov s3://<bucket>/samples/IMG_0653-no-audio.mov`. The signed-in Start page then has "Download our sample video", a presigned link that lasts `sample_link_seconds` (5 minutes), and "Start a job with our sample video", which copies it inside S3 into the new job's `input/` and starts the job through the same checks, limits and spend guard as an upload. The website may list and read `samples/` and writes nothing there. With the key empty, or the file not uploaded yet, the Start page doesn't offer it, and both routes say it isn't available.

### The read profile and the judges' videos

The project group's read policy, and so the read profile Kiro uses, can read `uploads/` and every job's `input/`, which hold the judges' and users' videos. Kiro never opens or downloads them: the status and download commands read only a job's `out/`.

### After judging

When judging ends, delete the website jobs' `jobs/<job id>/` and `work/<job id>/` folders in the S3 console, or keep the ones in the showcase. After the stop time, take the website down by removing it from the template and updating the stack, or by removing the whole setup as below.

## Stack outputs

The stack has these outputs, on its Outputs tab in the CloudFormation console:

| Output | What it holds | Who uses it |
|---|---|---|
| `BucketName` | The job bucket's name | The start command, to upload `input/` and fetch `out/`. The job machines, through the start command. People reading results with their read profile. |
| `JobRoleArn` | The ARN of the role that job machines run as | Our cloud code, where it needs to name the role. Nobody types it. |
| `JobInstanceProfileArn` | The ARN of the instance profile that holds that role | The start command, which starts every job machine with it |
| `RunnerRoleArn` | The ARN of the runner role | Each person's runner profile, set once in Step 7 |
| `SecurityGroupId` | The id of the job machines' security group | The start command |
| `VpcId` | The id of the default VPC that holds the security group | The start command, which picks one of its default subnets |
| `GroupName` | The project group's name | The account owner, adding people in Step 5 |
| `WebsiteUrl` | The website's address | The account owner, to give to the judges |
| `WebsiteTableName` | The website's table | The account and showcase commands, in CloudShell |

The ARNs hold the account id, so keep them out of chats and logs.

## Updating the stack

When `cloud/aws-setup.yaml` changes, the account owner updates the stack in CloudShell, opened with the admin login as in Step 4. Pick a name for the change set, of letters, digits and hyphens that starts with a letter, like `update-20261120`, and put it in place of `<name>` in the commands below.

1. Remove the old copy of the template with the line below, then choose Actions, then Upload file, and upload the new `cloud/aws-setup.yaml` from your copy of the repo.

   ```bash
   rm -f aws-setup.yaml
   ```

2. Make the change set. It passes the same stack tag as Step 4's create command, so the stack keeps its project tag whatever CloudFormation does with a change set that leaves the tags out. It passes `UsePreviousValue=true` for the default VPC's id, so the stack keeps the id it was made with. Its own output is the change set's ARN, so `> /dev/null` drops it. Its errors still show. Before the first website deploy, use this one:

   ```bash
   aws cloudformation create-change-set --stack-name voxelis-kiroween --change-set-name <name> --template-body file://aws-setup.yaml --capabilities CAPABILITY_IAM --tags Key=project,Value=voxelis-kiroween --parameters ParameterKey=DefaultVpcId,UsePreviousValue=true --region <your-region> > /dev/null
   ```

   After the first website deploy, keep the website's code too, or the update swaps the website for its placeholder page:

   ```bash
   aws cloudformation create-change-set --stack-name voxelis-kiroween --change-set-name <name> --template-body file://aws-setup.yaml --capabilities CAPABILITY_IAM --tags Key=project,Value=voxelis-kiroween --parameters ParameterKey=DefaultVpcId,UsePreviousValue=true ParameterKey=WebsiteCodeBucket,UsePreviousValue=true ParameterKey=WebsiteCodeKey,UsePreviousValue=true --region <your-region> > /dev/null
   ```

3. Wait for the change set:

   ```bash
   aws cloudformation wait change-set-create-complete --stack-name voxelis-kiroween --change-set-name <name> --region <your-region>
   ```

4. Review the change set, on the stack's Change sets tab in the CloudFormation console, or with the command below. It prints one line per change, with the change's action, logical id and replacement, like `Modify JobPolicy False`, and `None` as the replacement of a resource the change set adds. It leaves out the physical ids, which for the managed policies are ARNs that hold the account id.

   ```bash
   aws cloudformation describe-change-set --stack-name voxelis-kiroween --change-set-name <name> --query "Changes[].ResourceChange.[Action,LogicalResourceId,Replacement]" --output text --region <your-region>
   ```

5. Look for `JobBucket`, `WebsiteTable`, `WebsiteFunction` or `WebsiteFunctionUrl` with a replacement of `True`, or `Conditional`, which means it may be replaced. A new website table resets its accounts and limit counters, and a new function or URL changes the judges' address. A replacement makes a new, empty job bucket, and keeps the old one with its files outside the stack, because of the bucket's `UpdateReplacePolicy: Retain`. If that isn't what you want, delete the change set with the command below instead of executing it, and ask whoever changed the template.

   ```bash
   aws cloudformation delete-change-set --stack-name voxelis-kiroween --change-set-name <name> --region <your-region>
   ```

6. Otherwise, execute the change set, then wait for the update to finish:

   ```bash
   aws cloudformation execute-change-set --stack-name voxelis-kiroween --change-set-name <name> --region <your-region>
   aws cloudformation wait stack-update-complete --stack-name voxelis-kiroween --region <your-region>
   ```

Never use `aws cloudformation update-stack`, which skips the review. IAM changes can take a few seconds to apply after the update.

Kiro never runs any of these commands.

## Removing the setup

The account owner removes the setup. First, in the EC2 console, terminate every job machine that's still running. Job machines are the instances with the project tag. Then, in this order:

1. In IAM, take every person's user out of the project group, the group that the stack's `GroupName` output names, because CloudFormation can't delete a group that still has members.
2. Note the job bucket's name from the stack's `BucketName` output, on its Outputs tab, because the outputs go with the stack. Then delete the stack in CloudShell, opened with the admin login as in Step 4, with the delete commands:

   ```bash
   aws cloudformation delete-stack --stack-name voxelis-kiroween --region <your-region>
   aws cloudformation wait stack-delete-complete --stack-name voxelis-kiroween --region <your-region>
   ```

3. In the S3 console, empty the job bucket, then delete it. Deleting the stack keeps the bucket and its files, because of the bucket's `DeletionPolicy: RetainExceptOnCreate`, while the bucket policy goes with the stack.

The machine images and snapshots that the runner role made aren't part of the stack, so deleting the stack leaves them. They carry the project tag. Deregister them and delete their snapshots in the EC2 console.

The IAM users, the admin login and the budget aren't part of the stack either, so they stay too.

The website's function, its URL, its two permissions, its role, its policy and its log group go with the stack. Its table is kept, with its accounts, limit counters and showcase entries, because of its `DeletionPolicy: RetainExceptOnCreate`; delete it in the DynamoDB console if you're sure. The bundles under `website/` stay in the kept job bucket.

## Another region or another name

A copy that deploys in another region or under another name changes `[aws].region` or `[aws].stack_name` in `config.toml`, and uses those values in Steps 3, 4, 7 and 8 and in the commands after them.

IAM names come from CloudFormation, so copies in two regions of one account don't clash. Each region needs its own default VPC and its own GPU quota.

Two copies in one region of one account would share the project tag, so a second copy goes in another region.
