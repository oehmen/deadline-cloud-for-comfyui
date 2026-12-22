# Models from Hugging Face

> **ODS fork only.** Upstream (`aws-deadline`) doesn't accept code that downloads models. See
> [AGENTS.md](../AGENTS.md) for why this fork has it.

With matching enabled, a model that is public on Hugging Face doesn't have to travel from your workstation. The submitter
skips its upload, and the worker downloads it from Hugging Face to the fleet's persistent volume.
Later jobs on the same fleet reuse the file.

- [How it works](#how-it-works)
- [Matching setting](#matching-setting)
- [Store the token once](#store-the-token-once)
- [Let the queue role read the secret](#let-the-queue-role-read-the-secret)
- [The fleet's persistent volume](#the-fleets-persistent-volume)
- [Where the token comes from for gated repos](#where-the-token-comes-from-for-gated-repos)
- [What the token is protected from](#what-the-token-is-protected-from)
- [Troubleshooting](#troubleshooting)

## How it works

1. A workflow node names a model's download URL in its properties, for example
   `https://huggingface.co/Comfy-Org/Flux-1-Schnell/resolve/main/vae/ae.safetensors`. ComfyUI's
   template workflows do this.
2. With matching enabled, the submitter checks each local model with such a URL using a
   `HEAD` request to Hugging Face. It returns the file's size, its SHA-256 and the commit of the
   revision, without a download.
3. When the local file matches (see [Matching setting](#matching-setting)), the submitter leaves
   the file out of the job attachments and adds it to a list in the job template. Each item has
   `directory`, `name`, `repo`, `path`, `revision`, `size` and `sha256`. `revision` is the
   commit, not `main`, so a later change on Hugging Face doesn't change the job.
4. The job template gets a `HuggingFaceModels` job environment that runs before ComfyUI starts.
   The worker verifies size and, when available, SHA-256. It stores verified bytes under
   `$DEADLINE_PERSISTENT_MOUNT/hf-models/.sha256/<digest>` and hard-links each revision to
   that file. A verification record tracks the inode, size and modification time. A missing
   or changed record triggers a new hash check. Files without a digest use size-only reuse
   within a revision.
5. It links each file as `<folder>/<name>` in the session and writes `hf_model_paths.yaml`, which
   the ComfyUI server environment passes to ComfyUI with `--extra-model-paths-config`, next to the
   `extra_model_paths.yaml` of the attached models. The workflow loads the models by the names it
   already uses.

The panel lists planned downloads separately. Remove a model from either list to skip both
upload and download. Add it back if the worker needs it to run the workflow.

Other selected models stay attached: a model that doesn't have a Hugging Face URL, that differs
from the file on Hugging Face, that Hugging Face doesn't answer for, or whose URL is on another
host. So does a model in a folder that another folder type registers inside its own, such as
Impact Subpack's `ultralytics/bbox`, which it lists as `ultralytics_bbox`: attached, its folder
is mapped for both folder types on the worker, while a download is only in its own folder type.
Civitai and other hosts aren't supported. A job template that doesn't have the
`COMFYUI_HF_MODEL_PATHS` hook in its server environment, such as an old studio copy, keeps
attaching its models.

A fleet without a persistent volume still downloads the models, to the session folder, but
nothing is reused.

## Matching setting

| Mode | The local file matches when |
|---|---|
| `off` | Default, including unknown modes. Selected local models are attached. |
| `size` | It has the size that Hugging Face reports. |
| `sha256` | It has that size and the SHA-256 that Hugging Face reports. The submitter reads the whole file once, and keeps the result for the file's path, size and modification time. A file that Hugging Face holds outside LFS has no SHA-256, so it never matches. |

Set it with the environment variable `COMFYUI_DEADLINE_HF_MATCH`, or `huggingface_match` in
`deadline_cloud_submitter.json`. See [Configuration](configuration.md).

A file of the same size that differs is rare for a model file, but a retrained model can keep the
size. Use `sha256` when that matters. The worker checks the SHA-256 when available whichever
mode you use, so the job always gets the file at the pinned commit.

## Store the token once

The token is a Hugging Face access token with read access. Store it in AWS Secrets Manager once for
each account and region of a farm:

```powershell
$token = Read-Host "Hugging Face token" -AsSecureString
$plain = [System.Net.NetworkCredential]::new("", $token).Password
$file = New-TemporaryFile
[IO.File]::WriteAllText($file, (@{ HF_TOKEN = $plain } | ConvertTo-Json -Compress), [Text.UTF8Encoding]::new($false))
aws secretsmanager create-secret --region <farm-region> `
  --name deadline-cloud/comfyui/huggingface `
  --secret-string file://$file
Remove-Item $file
```

With Bash, set `AWS_REGION` to the farm region first. The CLI accepts a plain token file.

```bash
(
  set -e
  set +x
  umask 077
  file=$(mktemp)
  trap 'rm -f -- "$file"' EXIT
  read -r -s -p 'Hugging Face token: ' token
  printf '\n'
  test -n "$token"
  printf '%s' "$token" > "$file"
  unset token
  aws secretsmanager create-secret --region "${AWS_REGION:?Set AWS_REGION}" \
    --name deadline-cloud/comfyui/huggingface \
    --secret-string "file://$file"
)
```

To rotate the token, run the same Bash block with the final `aws` command replaced by
the following lines, inside the parentheses so the cleanup trap still runs.

```bash
  aws secretsmanager put-secret-value --region "${AWS_REGION:?Set AWS_REGION}" \
    --secret-id deadline-cloud/comfyui/huggingface \
    --secret-string "file://$file"
```

The secret holds JSON with the key `HF_TOKEN`. A plain string also works. Create the token at
<https://huggingface.co/settings/tokens>: a fine-grained token with read access to the repos that the
jobs need is enough.

The default secret name is `deadline-cloud/comfyui/huggingface`. To use another name, or an ARN, set
`COMFYUI_HF_SECRET_NAME` in a queue environment (see
[Another secret name](#another-secret-name)). The secret name isn't a job parameter.

Without the secret, or when the queue role can't read it, the worker downloads without a token. That
works for public repos, and the job log says `Models download without a token`.

## Where the token comes from for gated repos

Enable matching and set `COMFYUI_DEADLINE_HF_GATED=1` only after the queue role can read
the worker secret. Checks start anonymously. Only this setting allows a retry with the
workstation token. Panel checks use a three-second timeout and cache failures for 30 seconds.
Submission makes a fresh check. Workstation access does not guarantee worker access.

The worker takes the token from the secret above. With gated retries enabled, the request from
your workstation needs a token too for a gated or private repo, because Hugging Face doesn't report
the size of a file you can't read. The submitter reads it on the workstation, from the environment
variable `HF_TOKEN` or `HUGGING_FACE_HUB_TOKEN`, or from the file that `hf auth login` writes
(`~/.cache/huggingface/token`, or under `HF_HOME`). It sends it to `huggingface.co` only, and never
puts it in the job. Without a token, a gated model stays attached and is uploaded as before.

Use the same Hugging Face account for both, and accept the gated repo's terms with that account.

## Let the queue role read the secret

The worker reads the secret with the queue role. Allow `secretsmanager:GetSecretValue` on that one
secret. The six characters at the end of a secret's ARN are random, so the policy ends with `-??????`:

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Sid": "ReadHuggingFaceToken",
      "Effect": "Allow",
      "Action": "secretsmanager:GetSecretValue",
      "Resource": "arn:aws:secretsmanager:<farm-region>:<account-id>:secret:deadline-cloud/comfyui/huggingface-??????"
    }
  ]
}
```

On a console-managed farm, attach it to the queue role as an inline policy:

```bash
aws iam put-role-policy --role-name <queue-role-name> \
  --policy-name ComfyUIHuggingFaceSecret --policy-document file://policy.json
```

For a managed deployment, add this permission to the queue role in your infrastructure code.

If the secret uses a customer-managed KMS key, the queue role also needs `kms:Decrypt` on that
key. The default `aws/secretsmanager` key needs nothing more.

Everyone who can submit jobs to a queue runs code as the queue role, so they can read this secret
too. Use a read-only token, and don't give the queue access to a token with more rights than the
models need.

### Another secret name

A queue environment sets variables for every job in the queue. Add one with these variables to use
another secret, or a secret in another region:

| Variable | Default | Description |
|---|---|---|
| `COMFYUI_HF_SECRET_NAME` | `deadline-cloud/comfyui/huggingface` | The secret's name or ARN. Empty turns the token off. |
| `COMFYUI_HF_SECRET_REGION` | The queue role's region | The secret's region. An ARN decides it by itself. |
| `COMFYUI_HF_CACHE_DIR` | `$DEADLINE_PERSISTENT_MOUNT/hf-models` | Where the models are kept. |

A secret lives in one region. A worker in another region reads it only with the secret's ARN, or
`COMFYUI_HF_SECRET_REGION`, and only if the queue role's policy allows that ARN. For many regions,
store the secret in each region, or replicate it with a
[multi-Region secret](https://docs.aws.amazon.com/secretsmanager/latest/userguide/create-manage-multi-region-secrets.html).
A secret in another AWS account also needs a resource policy on the secret.

## The fleet's persistent volume

Add a persistent volume to the fleet that runs ComfyUI, for example 200 GiB gp3 mounted at
`/mnt/persistent` and kept 12 hours after its last use. Deadline Cloud sets
`DEADLINE_PERSISTENT_MOUNT` to the mount path, and the job reads it from there.

- Size the volume's throughput for the models. A worker that starts with the files already on the
  volume still has to read them, and the volume's throughput is the limit: measured with direct
  reads, a volume at 125 MiB/s gave 132 MiB/s, so a 26.7 GB set of models took about 3.3 minutes to
  load, longer than the download that the volume saved. At `throughputMiB: 500` (with `iops` at
  least four times that, such as 3000 for 500) the same reads ran at 569 MiB/s. After you change the
  value, a new attachment shows it in `get-volume` at once, but the speed came 20 to 30 minutes
  later in a throughput test.
- A volume is attached to one worker at a time, so two workers never write the same files, and a
  download doesn't need a lock between workers. The download still takes a lock on each file, in
  case a second session on the same worker asks for the same model.
- A volume belongs to one Availability Zone, and a Spot fleet places a new worker in any of them.
  A worker that lands in another zone than the free volumes gets a new, empty volume, so its first
  job downloads the models again. After each zone's volume has
  run one job, a new worker reuses the models whichever zone it lands in, until the volume is
  deleted after its time to live. A worker also doesn't always get the volume it had before.
- The home directory of the job user is on the volume too, so the conda environment of the `comfy`
  package is reused as well.
- Before starting parallel downloads the worker checks that all distinct missing files fit
  with 1 GiB to spare. It checks space again for each transfer. No files are evicted. Make
  the volume bigger in the fleet's configuration, or delete old files in a job that runs on the
  fleet. Deadline Cloud deletes a whole unused volume after the time you set, and a new one starts
  empty.

## What the token is protected from

The token is read in the download process with the queue role. It is never:

- a job parameter, an environment variable of the job, or a `openjd_env` line,
- on a command line (the `aws` CLI gets the secret's name, not its value),
- in a log: the script prints no token, and replaces it with `***` if it would appear in a message,
- sent to any host but `huggingface.co`: Hugging Face redirects a download to its CDN, and the
  script follows that redirect without the token.

The job's list holds the repo, the commit, the path, the size and the SHA-256 of each file, which
aren't secret.

## Troubleshooting

| Log line | Meaning |
|---|---|
| `Models download without a token` | The secret couldn't be read: it doesn't exist, the queue role isn't allowed, or the worker has neither boto3 nor the `aws` CLI. A public repo still works. |
| `Hugging Face refused the download (HTTP 401)` | The repo is gated or private, and there is no token or it has no access. Accept the repo's terms with the token's account. |
| `Hugging Face refused the download (HTTP 403)` | The token is valid, but its account hasn't accepted the gated repo's terms ("not in the authorized list"). Log in to Hugging Face as that account, accept the terms on the model page, and resubmit. The token needs no change. |
| `Not enough free space` | The persistent volume is full. See [The fleet's persistent volume](#the-fleets-persistent-volume). |
| `The fleet has no writable persistent volume` | The fleet has no persistent volume. The models download to the session, and the next job downloads them again. |
