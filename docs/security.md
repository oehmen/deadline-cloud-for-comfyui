# Security

To report a suspected vulnerability, see [SECURITY.md](../SECURITY.md).

- [The supported setup](#the-supported-setup)
- [Local access](#local-access)
- [How the extension's routes check requests](#how-the-extensions-routes-check-requests)
- [Submissions and confirmations](#submissions-and-confirmations)
- [What the job shares](#what-the-job-shares)
- [Job bundles and the config file](#job-bundles-and-the-config-file)
- [Logs](#logs)

## The supported setup

The extension's `/deadline` routes submit jobs with the Deadline Cloud credentials of the machine
that runs ComfyUI, read files on that machine, and open file dialogs and the Deadline Cloud
monitor login on its desktop. Anyone who can call them acts as that machine's user. The supported
setup is **one artist per ComfyUI server**: on their own machine, or on their own remote
workstation that they reach through remote desktop.

ComfyUI has no login. Unless it's started with `--enable-cors-header`, it refuses requests that
another website's page sends from a browser on the same machine.

## Local access

Use a browser on the machine running ComfyUI and access it through `localhost`. A browser on
another machine gets an error (HTTP 403), even if ComfyUI listens on the network, and there's no
setting that changes this. Don't put a reverse proxy or a port forwarder in front of ComfyUI: one
on this machine that adds no forwarding headers can't be told apart from a local browser.

## How the extension's routes check requests

- The routes require a loopback peer address. A request from another address, or one with a header
  that a reverse proxy adds, such as `Forwarded`, `X-Forwarded-For`, `X-Real-IP` or `Via`, gets a
  403.
- They only accept requests addressed to `localhost` or a loopback address such as `127.0.0.1`, so
  a website that points its own domain name at this machine, with DNS rebinding, can't pass for
  ComfyUI's page. Names under `.localhost`, and names with a trailing dot, are refused too.
- They refuse requests that a browser marks as coming from another website, even when
  `--enable-cors-header` turns off ComfyUI's own check. When an `Origin` header is present, its
  scheme, host and port must match the request's, even without browser fetch metadata.
- They only accept JSON, which a page from another website can't send without the server's
  permission.

## Submissions and confirmations

- Submission progress, confirmation prompts and errors are sent to the browser client ID that
  started them, not to every tab connected to the server. A client ID isn't a secret: ComfyUI lists
  it in the queue and history, and anyone who can reach ComfyUI can connect with it, so this keeps
  tabs apart rather than protecting the messages.
- A submission requires a valid browser client ID. Only that client can confirm or cancel it, and
  confirmation answers are accepted only while a prompt is pending. Once the job is being created,
  Cancel can't stop it, and a job that was created is always reported, even when a later step, such
  as waiting for it, fails.
- Each confirmation prompt has its own random ID, and an answer has to name the prompt that's
  pending now. A late or repeated answer, to a prompt that was already answered or declined, gets a
  409 and doesn't answer a later prompt.
  Only `"accept": true` or `false` is an answer: any other value gets a 400, and the prompt stays
  pending.
- An answer about a queue that's no longer chosen, or one that a newer request for the same queue
  replaced, is ignored. With the panel's waits and checks in
  [Job submission settings](panel.md#job-submission-settings), a job is never submitted with
  another queue's parameters, or without its storage profile because the profiles hadn't loaded
  yet. A storage profile of **None** that you choose stays None, even when the panel reloads your
  defaults.
- What you add and remove under [Attachments](panel.md#attachments) belongs to the workflow tab
  you changed it in, so another workflow's job doesn't get it, and a file dialog that closes after
  you've opened another workflow adds nothing.
- The job template's [hidden paths](job-reference.md#job-parameters) come from the extension, not
  the request, so a request can't point a job's custom nodes at another folder.

## What the job shares

Input files, models and custom node packs are uploaded to the queue's
[job attachments](https://docs.aws.amazon.com/deadline-cloud/latest/userguide/storage-job-attachments.html)
bucket, where **anyone who can use the queue can read them**.

- The submitter only attaches files that the workflow's file inputs and folder loaders name inside
  ComfyUI's input, output and temp folders, and the files you add yourself. It checks them with
  links resolved, so a shared workflow can't attach other files on this machine.
- Custom node packs can hold keys that staging doesn't leave out. See
  [What's left out of a pack](attachments.md#whats-left-out-of-a-pack).
- A custom node pack's code runs on the worker as the job's user. See
  [Custom nodes](attachments.md#custom-nodes).
- The workflow that you submit carries its saved settings, including the **Output Directory**'s
  absolute path. See [Settings saved in the workflow](panel.md#settings-saved-in-the-workflow).

## Job bundles and the config file

[Job bundles](job-reference.md#the-job-bundle) hold your workflows, prompts and file paths. On
Linux and macOS, only the user that runs ComfyUI can open the bundles folder and each bundle in it
(mode `0700`) or read the files the extension writes there (`0600`), whatever the umask. Staged
models and custom nodes are often links that keep your files' permissions, but they can only be
reached through the bundle. On Windows, bundles inherit the permissions of ComfyUI's user folder.

A bundle saved with [Save bundle as](panel.md#save-bundle-as) is in the folder you chose, which
keeps its own permissions and can be on shared storage. On Linux and macOS the bundle's own folder
and its files are still limited to the user that runs ComfyUI. On Windows the bundle inherits that
folder's permissions, so choose a folder that only you can read.

The setup script writes `deadline_cloud_submitter.json` with mode `0600`, since it can name your
studio's conda channel.

## Logs

ComfyUI keeps its server log in memory and serves it to its page. The extension leaves AWS account
IDs, ARNs and access key IDs out of the errors it writes to that log. The browser tab that
submitted still gets the full error.
