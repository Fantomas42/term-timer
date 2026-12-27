# Writing a client of the term-timer daemon

Instructions for a coding agent. This file stands alone: it is meant to be
copied to the root of the repository of a client.

- Protocol version: **2**.
- Original of this file, maybe newer than this copy:
  <https://github.com/Fantomas42/term-timer/blob/develop/docs/protocol/AGENTS.md>
- **The contract**, the only authority on fields:
  <https://github.com/Fantomas42/term-timer/blob/develop/docs/protocol/PROTOCOL_V2.md>
- Working examples, to start from:
  <https://github.com/Fantomas42/term-timer/tree/develop/docs/protocol/examples>

Read the contract before using a field that is not in this file. Do not
guess a name. Its parts about the arena (rooms, matches, players) are about
another server, still changing: do not use them.

## What it is

term-timer is a speedcubing timer. Its daemon runs on the machine of the
user, holds the solves, runs the sessions and computes the statistics.
Clients talk to it in JSON over a WebSocket on `127.0.0.1`. The daemon
decides everything; a client shows, asks, and dates what it sees.

## Choose the role first

| The client has to | Role | `topics` | Starts the daemon |
|---|---|---|---|
| React to what happens, show it, record it | Observer | what it follows | **Never**, it waits |
| Read statistics, solves, sessions | Questioner | `[]` | May: `term-timer daemon start` |
| Run solves itself | Pilot | `[]` | May |
| Send the moves of a cube | Source | `[]` | May |

One connection may have several roles. A pilot receives the events of its
own session whatever its `topics`.

## Connect

1. Directory: `$TERM_TIMER_HOME`, else `~/.term_timer`.
2. Read `daemon.json` in it: `port` (integer), `token` (string). No file
   means no daemon.
3. Connect to `ws://127.0.0.1:<port>/`. No proxy, no compression, no `Origin`
   header, frames up to 16 MiB. The library must answer the pings while the
   client waits for something else.
4. Send the `hello` as the first frame, within 10 seconds.
5. Read the first frame: it must have `"type": "welcome"`.
6. Handle every `snapshot` of the `welcome` as if its topics were events.
7. Read frames until the connection ends. Then go back to step 2: the port
   and the token have changed.

```python
import json
import os
from pathlib import Path

from websockets.sync.client import connect  # websockets >= 16

home = os.getenv('TERM_TIMER_HOME') or Path.home() / '.term_timer'
address = json.loads((Path(home) / 'daemon.json').read_text('utf-8'))

with connect(
    f'ws://127.0.0.1:{address["port"]}/',
    proxy=None, compression=None, max_size=16 * 1024 * 1024,
) as socket:
    socket.send(json.dumps({
        'type': 'hello', 'v': 2,
        'client': {'name': 'my-client', 'version': '1'},
        'token': address['token'],
        'topics': ['session.'],
    }))
    welcome = json.loads(socket.recv(timeout=5))
    for session in welcome['sessions']:
        for topic, data in session['snapshot'].items():
            ...  # state as it is now: show it, do not announce it
    for text in socket:
        frame = json.loads(text)
        if frame['type'] == 'event':
            ...  # frame['topic'], frame['data'], frame['sid'], frame['src']
```

This is the shape, not the whole. The loop ends by raising
`websockets.exceptions.ConnectionClosed` when the daemon stops: catch it. An
observer also needs to wait for the file and to come back: take `observe.py`
from the examples.

## Frames

```json
{"type": "event", "v": 2, "seq": 8, "ts": 1798013550.02, "src": "solve",
 "sid": "58a42257", "topic": "session.state", "data": {"state": "solving"}}
{"type": "request", "id": 1, "command": "stats.get", "args": {}}
{"type": "response", "id": 1, "ok": {}}
{"type": "response", "id": 1, "error": {"code": "bad_request", "message": "…"}}
{"type": "input", "topic": "cube.move", "data": {"move": "R'", "serial": 42, "clock": 81234567890123}}
```

- `src` is the kind of the session: `solve`, `daily`, `ghost`, `train`,
  `drill`. It is `daemon` for the events of the daemon itself.
- `id` is chosen by the client, and unique among its pending requests.
- A `response` whose `id` is `null` is an input that was refused.
- Events may come between a request and its response. `daemon.*` events reach
  every client, whatever its `topics`.
- Answers to queries come in any order. Match them by `id`.
- Answers to other commands come after every event published before them.

## Units

| Value | Unit |
|---|---|
| `time`, `best`, `mean`, `value`, `previous`, `delta` | Nanoseconds, integer |
| `ts`, `date` | Epoch seconds |
| `clock` | Nanoseconds of a monotonic clock of the client |
| an average or a best of `0` | DNF. **But everything is 0 when `total` is 0: test `total` first** |
| an average or a best of `null` | Not enough solves |
| `flag` | `""`, `"+2"` or `"DNF"`. The two seconds of a `+2` are **not** in `time` |

## Recipes

**Announce a record.** Observer, `topics: ["session.record"]`. Fields:
`kind` (`single`, `ao5`, `ao12`…), `scope` (`session`, or `case` in a
training), `value`, `previous`, `delta` (negative). It comes before the
player keeps the solve, and is never taken back.

**Show the scramble.** Observer, `topics: ["session.scramble",
"session.end"]`. Field: `scramble`. It is in the snapshots too. Clear it on
the `session.end` of the same `sid`.

**Show a running clock.** Observer, `topics: ["session.state",
"session.result", "session.cancel", "session.end"]`. Start a local clock when
`state` becomes `solving`, for the display only. Replace it by the `time` of
`session.result`. Clear it on `session.cancel`.

**Record or count the solves.** Observer, `topics: ["session.solve"]`.
Fields: `time`, `flag`, `scramble`, `session`, `cube_size`, `free_play`,
`date`. Skip `free_play` ones to match the files. Use this topic and not
`session.result`, which comes before the decision. A solve is never told
again: what happens while the client is not connected is to be read with
`solves.list`.

**React to the daily.** The same topic. Keep the events whose `src` is
`daily`, `flag` is not `DNF`, and `routine` is not true. `session` is the day,
`YYYY-MM-DD`.

**Read the statistics.** Questioner, `stats.get` with
`{"cube_size": 3, "sessions": ["default"]}`. No `sessions` means all of
them. Fields: `total`, `dnf`, `mean`, `best`, `series` (`kind`, `size`,
`value`, `best`).

**Export the solves.** Questioner. `sessions.list` gives `cube_size` and
`name` of each session. For each, `solves.list` with `{"cube_size": 3,
"session": "default", "offset": 0, "limit": 1000}`, moving `offset` on by the
number of solves received until it reaches `total`.

**Comment or flag a solve.** `solves.edit` with `cube_size`, `session`, `id`,
`date`, and `comment` or `flag`. `id` is `offset` plus the rank in the answer of
`solves.list`, from 1. `date` is the one of that solve. The flag of a solve
that has its moves cannot be changed.

**Show the cube.** Observer, `topics: ["cube.", "session."]`. Start from the
`facelets` of `cube.facelets`, apply each `cube.move`, and either `cube.gyro`
or `cube.rotation`, never both.

**Time solves.** Pilot. Take `pilot.py` from the examples.

1. `session.open` with `{"kind": "solve", "options": {"free_play": true,
   "solves": 1, "countdown": 0}}`. `free_play` writes nothing.
2. After each `session.state`, read `accepts`: an object whose keys are the
   commands taken now. Send one of them, or wait.
3. In order: `attempt.scrambled` with `clock`; `attempt.start` with `clock`
   and `"cause": "key"`; `attempt.stop` with `clock`; without `free_play`,
   `attempt.settle` with `verdict` (one of `accepts`) and `"then": "next"`.
4. `session.end` ends it. Send `session.close` when the user quits earlier.

With a `countdown`, the client times the inspection, and sends
`attempt.start` with `"cause": "timeout"` at its end.

## Rules

MUST:

- Ignore the topics, the fields and the values it does not know.
- Tell the sessions apart by `sid`: several may be open.
- Read `daemon.json` again before each connection.
- Wait longer and longer before trying again an address that failed, up to
  30 seconds, and try at once when the file changes.
- Keep reading: do slow work (network, disk, drawing) out of the reading loop.
- Take the `clock` from a monotonic clock (`time.monotonic_ns()` in Python),
  the same for the whole connection, right when the thing happens.
- Build prompts and buttons from `accepts`.
- Develop and test in a disposable `TERM_TIMER_HOME`.

NEVER:

- Read or write the files of solves, of trainings or the configuration. Ask
  the daemon.
- Compute an official time: show the `time` the daemon gives.
- Send `solves.delete` again when no answer came. Read the session first.
- Print, log, store or send the `token`.
- Start the daemon from an observer.
- Send `daemon.stop` unless the user asked for it, nor `force` on your own.
- Take a hole in `seq` for a loss.
- Announce as news what a snapshot carries.
- Connect from a web page: the daemon answers 403. Put a local program in
  between.

## Errors

| `code` | What to do |
|---|---|
| `bad_request`, `unknown_command` | Bug of the client, or a daemon that is older. Read the `message`, fix it, do not retry |
| `wrong_state` | The attempt moved on. Read the last `accepts` and go on from there |
| `not_allowed` | Never possible here. Tell the user |
| `not_pilot`, `not_source`, `pilot_taken`, `source_taken` | Another client has that role. Tell the user, do not insist |
| `unknown_session` | The session is over. Forget its `sid` |
| `not_found` | No such solve or case. Tell the user |
| `conflict` | The session changed, nothing was written. Read it again, and ask the user again |
| `busy` | A session is open. Try later |
| `invalid_config`, `storage_failed` | Trouble with a file of the user. Show the `message` |
| `too_large` | Narrow the selection, or ask for fewer solves at a time |
| `internal` | Bug of the daemon. Show the `message`, do not loop |

| Closed with | What to do |
|---|---|
| `4400` | The `hello` is wrong, or came too late. Fix the client |
| `4401` | Wrong token. Read `daemon.json` again |
| `4408` | Too slow. Connect again, and read faster |
| `4410` | The daemon stops. An observer waits for the next one |
| `4426` | Another version of the protocol. Stop, and say so |
| anything else | The daemon died. Connect again |

## Try it

```bash
export TERM_TIMER_HOME=$(mktemp -d)   # the same value in every terminal
term-timer daemon start
# run the client here, and in another terminal:
term-timer solve 1
term-timer daemon stop
```

From a clone of term-timer, `term-timer solve 1 --replay
benchmarks/replay.json` plays a solve on a Bluetooth cube, without any cube.

## Before calling it done

- [ ] It ran against a real daemon, in a disposable `TERM_TIMER_HOME`.
- [ ] Started before the daemon, it waits (observer) or says what to do.
- [ ] Started in the middle of a solve, it shows where things stand and
      announces nothing old.
- [ ] After `term-timer daemon restart`, it works again without a restart of
      its own (observer).
- [ ] Two sessions open at once do not mix.
- [ ] DNF, `+2`, `null` and a `total` of 0 are shown properly.
- [ ] A refusal of the daemon is shown, not swallowed.
- [ ] The token appears in no output, no log and no commit.
