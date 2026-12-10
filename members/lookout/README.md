# lookout

A Slack alert triager you can point at your own workspace: a watcher on the Mac reads the alert channels you name and types each new alert into one long-lived Claude Code tab. That tab investigates (code, GitHub, your cloud accounts, earlier incidents) and ends with what went wrong, the likely cause, the evidence, urgency and suggested next steps. It never fixes anything. The answer waits in herdr's `lookout` tab until you get to it.

## Configure it

Everything specific to your team lives in `~/.config/lookout/` (`LOOKOUT_CONFIG` points elsewhere), outside the repo:

| File | Holds |
|---|---|
| `config.json` | Required: `slack_team` (the workspace's team id, `T…`), `slack_domain` (the `<domain>.slack.com` part), and `channel_prefixes` and/or `channel_names` (channels you are a member of whose names start with a prefix or equal a name). Optional: `team` (how to describe your team), `repos_dir` and `repos` (local clones to look in), `github_org`. [`config.example.json`](config.example.json) has neutral values. |
| `role-addendum.md` | Optional. Your work context (which cloud accounts and how to sign in, which channels are urgent), appended to `role.md`. [`role-addendum.example.md`](role-addendum.example.md) shows the idea. |

A missing config, or one without `slack_team`, `slack_domain` and a channel list, stops `lookout.py` at start with a message naming the setting and the file.

## How it works

- **Reading Slack:** every 30 s, `lookout.py` runs `slack.js` in your signed-in Slack tab through `browse execute` (the `slack-in-browser` skill's method). No Slack app and no token on disk: the token is read and used inside the page. It needs Chrome open and Slack signed in.
- **What it sends:** every new top-level message in those channels (alerts and their `Resolved:` recoveries alike), and new replies in each alert's thread until nobody has replied for 24 hours. Everything one poll finds goes as one message, sent at once even while the tab is busy. Each batch is also saved in full to `~/.agents/state/lookout/inbox/`.
- **The tab:** opened on demand with `role.md` plus your config's context (Opus, high effort), in herdr's `lookout` workspace. It remembers through its own OptMem diary in `~/.agents/state/lookout/memory`. It closes after 55 idle minutes, but only when you spoke after its latest alert, so an unread diagnosis never disappears.
- **When Slack can't be read** for 10 minutes, the tab is told once, and again when reading works.
- **Read-only by prompt alone:** it runs in bypass mode with whatever write access your accounts have; `role.md` forbids changes.

The first run starts from now; a channel that appears later also starts from when it was found. Channels are those you're a member of (`users.conversations`), refreshed every 10 minutes.

## Using it

| Command | Does |
|---|---|
| `python3 lookout.py watch` | Polls forever (the LaunchAgent runs this) |
| `python3 lookout.py once` | One poll, then exits |
| `python3 lookout.py status` | Channels, watched threads, anything waiting to be sent |
| `python3 test_lookout.py` | The watcher's logic with Slack and herdr faked, on `config.example.json` |

To replay a past alert, set that channel's entry in `state.json`'s `seen` to a timestamp just before it, then run `once`.

## Setup (on the Mac)

```sh
mkdir -p ~/.config/lookout ~/.agents/state/lookout
cp config.example.json ~/.config/lookout/config.json   # then edit it
d=$PWD l=com.r2.lookout
# the PATH must carry herdr, claude and browse (an nvm path: update it when Node moves)
sed -e "s#{home}#$HOME#g" -e "s#{python}#$(command -v python3)#" -e "s#{script}#$d/lookout.py#" \
    -e "s#{path}#$HOME/.local/bin:$(dirname "$(command -v browse)"):/opt/homebrew/bin:/usr/bin:/bin#" daemon/$l.plist > ~/Library/LaunchAgents/$l.plist
launchctl bootstrap gui/$(id -u) ~/Library/LaunchAgents/$l.plist
```

Logs: `log.jsonl` (events and errors) and `run.log` (crashes) in `~/.agents/state/lookout/`.
