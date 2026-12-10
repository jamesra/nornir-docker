# capture-watcher

Watches the microscope drop folder for new TEM captures and turns each one into a section of its lab's Viking volume:
it waits until the capture is fully copied, works out the lab (Identity organization) and target volume, picks the next
free section number, stages symlinks, and writes a job request for the host runner. After the build it registers a new
volume with Identity. It asks people (through the Slack bot) only when the lab or the volume is unclear.

The design, decisions and the interfaces every part builds against are in the nornir umbrella's plan:
[`.cursor/plans/capture_watcher.plan.md`](https://github.com/jamesra/nornir/blob/dev/.cursor/plans/capture_watcher.plan.md).
This folder holds part A (`capture_watcher/`, `tests/`); `deploy/` is part B and `slack-bot/` part C.

## Commands

```
capture-watcher [--config FILE] run              # poll forever (the container's CMD)
capture-watcher [--config FILE] poll-once        # one poll
capture-watcher [--config FILE] status [<id>]    # a line per capture, or one capture's record
capture-watcher [--config FILE] answer <id> --by <slack user_id>
    (--org <org_id> | --new-lab <name> --owner-email <email> [--storage N] |
     --volume <name> [--section N] | --new-volume <name> [--storage N] | --lab <corrected Investigator>)
```

`python -m capture_watcher ...` is the same. `run` and `poll-once` take `<state>/watcher.lock`, so two watchers can't
run at once. `answer` refuses a `--by` that isn't a Slack user id (exit 3; who may answer is the bot's channel check), an unknown capture (4), and any option
combination other than the forms above (2). It writes `<state>/answers/<id>.json`; the next poll applies and deletes it.

## Configuration

Built-in defaults, then an optional JSON file (`--config` or `$CAPTURE_WATCHER_CONFIG`, keys = the names in the
first column), then these environment variables:

| Setting | Environment | Default |
|---|---|---|
| `drop_roots` | `CAPTURE_WATCHER_DROP_FOLDERS` (colon-separated) | `/dropbox/TEMXcopy` |
| `state_dir` | `CAPTURE_WATCHER_STATE` | `/srv/docker/Data/capture-watcher` |
| `staging_dir` | `CAPTURE_WATCHER_STAGING` | `/srv/docker/Work/capture-staging` |
| `poll_interval` | `CAPTURE_WATCHER_POLL_SECONDS` | `300` |
| `default_storage` | `CAPTURE_WATCHER_DEFAULT_STORAGE` | `2` |
| `identity_url` | `VIKING_IDENTITY_URL` (issuer base; token at `<base>/connect/token`) | none |
| `identity_api_url` | `VIKING_IDENTITY_API_URL` (WebApi base) | none |
| `client_id` | `VIKING_CAPTURE_WATCHER_CLIENT_ID` | `capture-watcher` |
| `scope` | `VIKING_CAPTURE_WATCHER_SCOPE` | `identity.volumes.create identity.organizations.create` |
| `mqtt_host`, `mqtt_port` | `NORNIR_MQTT_HOST`, `NORNIR_MQTT_PORT` | off, `1883` |
| `storage_mount_pattern` | (file only) | `/storage{N}` |
| `storage_url_pattern` | (file only) | `https://storage{N}.connectomes.pitt.edu` |

The client secret is read from `VIKING_CAPTURE_WATCHER_CLIENT_SECRET` only when a token is requested; it and the token
are never logged. Without the two Identity URLs the watcher keeps polling; captures wait at the lab step, and the
reason ("VIKING_IDENTITY_API_URL is not set", "token request answered 401", ...) goes into their history once.
Identity endpoint paths and field names are constants at the top of `capture_watcher/identity.py`.
MQTT is best effort: transitions go to `nornir/capture/<id>` when `paho-mqtt` is installed (`pip install .[mqtt]`)
and a host is set; otherwise they are skipped silently.

## What the container needs

- The drop folder (read-only) and the volume shares `/storage<N>` (read-only, for `VolumeData.xml`), at the same
  paths as in nornir-build.
- The staging folder (read-write) at the same path as in nornir-build: job requests and symlinks name it.
- The state folder (read-write), also read by the host runner and the bot session.
- Network access to Identity and to the `storage<N>` web servers (the watcher checks that a new volume's VikingXML
  answers 200 before registering it).

## State folder

| Path | Written by | Contents |
|---|---|---|
| `captures/<id>.json` | watcher | one record per capture (plan: "Capture id and state"); `asked_at` = last time a hold was asked |
| `lab_map.json` | watcher | Investigator → organization (`by` = Slack user id or `exact-match`) |
| `folder_map.json` | watcher | capture parent folder → organization and volume, from a person's answer; checked before the lab map |
| `exclude.json` | people | volume dirs or names never imported into; created empty |
| `answers/<id>.json` | answer CLI | pending answer; deleted once applied |
| `outbox/<seq>-<id>.json` | watcher | Slack events (`arrived`, `needs_org`, `needs_volume`, `queued`, `done`, `failed`) |
| `jobs/<id>.json`, `jobs/<id>.result.json` | watcher, runner | job request and result |
| `first_run` | watcher | marker: captures found before it existed are `ignored` |

Each `choices[].value` in an outbox event is a JSON argv array (e.g. `["--volume", "Marc Lab", "--section", "41"]`)
that the bot appends to `answer <id> --by <user_id>`. `["--new-lab"]` means: collect the lab name and owner email
in the thread, then answer `--new-lab <name> --owner-email <email>`.

## Tests

```
cd nornir-docker/capture-watcher
python -m pytest
```

Temp folders and a fake Identity only; symlink tests skip where the OS user can't create symlinks.
