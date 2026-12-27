# Write a client for term-timer

A small daemon runs behind term-timer. It holds the solves, runs the
sessions and computes the statistics. Any program of the same machine may
talk to it, in any language, over a WebSocket: a scoreboard, an overlay for
a stream, a recorder, a script announcing records, or another timer
altogether.

- **This page** gets you started.
- **[PROTOCOL_V2.md](PROTOCOL_V2.md)** is the contract: every message, every
  field, every error. When this page and the contract disagree, the contract
  is right.
- **[AGENTS.md](AGENTS.md)** is for the coding agent helping you. It stands
  alone: copy it to the root of your own repository.

## Four roles

| Role | What it does | Example |
|---|---|---|
| **Observer** | Listens to the sessions of others | [observe.py](examples/observe.py) |
| **Questioner** | Asks for statistics, solves, sessions | [ask.py](examples/ask.py) |
| **Pilot** | Opens a session and commands it | [pilot.py](examples/pilot.py) |
| **Source** | Feeds a session with the moves of a cube | [see below](#feeding-a-cube) |

One program may take several of them, on one connection. `term-timer solve`
is a pilot and a source.

In every role, the daemon decides. A client shows things and says when they
happened. It does not compute times, nor read or write the files of solves.

## Your first client in five minutes

You need term-timer, Python 3.12 and `websockets` 16 or later, which
term-timer already brings with it.

**First, leave your real solves alone.** `TERM_TIMER_HOME` moves everything
term-timer keeps, its daemon included, to another directory. Set it in every
terminal you use here:

```bash
mkdir -p ~/tt-sandbox
export TERM_TIMER_HOME=~/tt-sandbox
```

A sandbox has its own daemon, next to the one of your real solves. Neither
knows of the other.

In a first terminal, start the daemon and the observer:

```bash
term-timer daemon start
python docs/protocol/examples/observe.py
```

In a second one, do a solve:

```bash
term-timer solve 1
```

The first terminal tells it as it happens:

```
Waiting for the daemon
Connected
3a5ef364 solve: configure
3a5ef364 solve: init
3a5ef364 solve: scrambling
3a5ef364 solve: scrambled
3a5ef364 solve: solving
3a5ef364 solve: stop
3a5ef364 solve: saving
3a5ef364 solve: solve #1 of default: 27.30 s
3a5ef364 solve: end of the session, completed
```

No Bluetooth cube at hand? From the root of the repository, this one plays a
recorded solve, moves and gyroscope included, in about thirty seconds:

```bash
term-timer solve 1 --replay benchmarks/replay.json
```

When you are done:

```bash
term-timer daemon stop
rm -r ~/tt-sandbox
unset TERM_TIMER_HOME
```

## Connecting

Whatever the role, a connection opens the same way:

1. Read `daemon.json` in `TERM_TIMER_HOME`, or in `~/.term_timer` when the
   variable is not set. It gives the `port` and the `token`.
2. Open `ws://127.0.0.1:<port>/`.
3. Send a `hello`, and read the `welcome`.

```json
{"type": "hello", "v": 2, "client": {"name": "observe", "version": "1"},
 "token": "h9CloRkT…", "topics": ["session."]}

{"type": "welcome", "v": 2,
 "server": {"role": "daemon", "version": "0.1.0", "build": "6631a2e776"},
 "cid": "c2", "ts": 1798013548.188, "seq": 0, "sessions": []}
```

`topics` are prefixes: `session.` for all that is about sessions,
`session.record` for the records alone, `cube.` for the cube.

After that, frames are of three kinds: `event`, what happens; `request` and
`response`, what you ask and its answer; `input`, what a source sees.

## Observing: `observe.py`

[observe.py](examples/observe.py) follows `session.` and prints a line per
change of state and per solve. Three parts of it are worth keeping in a
client of yours.

**Arriving late.** The `welcome` carries a `snapshot` of each open session:
the last `data` of every topic describing a state. The example turns them
back into events and handles them with the same function. If your client
plays a sound or sends a notification, keep it quiet for those: they
happened before you came.

**Coming back.** The daemon may stop, or restart with another port and
another token. The example reads `daemon.json` again before each connection,
and tries an address that failed less and less often.

**Never starting the daemon.** An observer has nothing to watch when nobody
uses it.

`session.result` and `session.solve` look alike, and do not mean the same
thing. The first comes when the time stops, the second once the player has
kept the solve. Show the first, count or store the second.

## Asking: `ask.py`

[ask.py](examples/ask.py) asks one question and leaves. It follows nothing,
so its `topics` are empty.

```bash
python docs/protocol/examples/ask.py            # every session
python docs/protocol/examples/ask.py default    # this one
```

```json
{"type": "request", "id": 1, "command": "stats.get",
 "args": {"sessions": ["example"]}}

{"type": "response", "id": 1,
 "ok": {"cube_size": 3, "total": 1, "dnf": 0, "mean": 701334502,
        "best": 701334502, "mb3": null, "series": [], "…": "…"}}
```

Reading the answer:

- a duration is in nanoseconds;
- `null` means that there are not enough solves;
- `0` means DNF, **unless `total` is 0**: without any solve, the mean and
  the best are 0 too. Look at `total` first;
- a refusal has an `error` instead of the `ok`:

```json
{"type": "response", "id": 1,
 "error": {"code": "bad_request",
           "message": "No session can be named '../x'"}}
```

Answers come when they are ready. If you ask several questions at once, `id`
tells which one is answered.

The [queries](PROTOCOL_V2.md#queries) of the contract cover all that the
commands of term-timer show: sessions, solves, graphs, CFOP cases, dailies,
trainings.

A client that needs the daemon may start it, with `term-timer daemon start`.
The example only tells its user to.

## Piloting: `pilot.py`

[pilot.py](examples/pilot.py) opens a session of one solve, and goes through
it with the Enter key:

```
Scramble: F2 U F' D F' B2 U2 L' F2 R F2 B2 R2 B2 R2 D F2 U B2 R2
Scramble the cube, then press Enter
Press Enter to start
Press Enter to stop
Time: 12.48 s
End of the session, completed
```

It is a free play: nothing is written. With `--save`, the solve goes to a
session named `example`, and the daemon asks for a decision first.

Here is the start of that solve on the wire. The events are shortened:

```json
{"type": "request", "id": 3, "command": "attempt.start",
 "args": {"clock": 3262160021484668, "cause": "key"}}

{"type": "event", "seq": 8, "src": "solve", "sid": "58a42257",
 "topic": "session.state",
 "data": {"state": "solving", "previous": "scrambled", "counter": 1,
          "accepts": {"attempt.stop": [], "session.close": []}}}

{"type": "response", "id": 3, "ok": {}}
```

**`accepts` says what comes next.** It lists the commands the current state
takes, and for `attempt.settle` the verdicts. Build the prompts and the
buttons from it, and your client needs no rule of its own.

**The answer comes last.** Every event published before it has been received
by then. Once a request is answered, what you know is up to date.

**`clock` is yours.** Read a monotonic clock as soon as the key is pressed.
The daemon subtracts two of your dates, so the network is never part of a
time. Use a single clock for the whole connection.

**Leave properly.** Send `session.close` when the user quits. Without it the
session waits a minute for a pilot to take it back, which is what saves the
solve when a client crashes.

Enter waits for a whole line, which is fine for an example. A real timer
reads single keys.

## Feeding a cube

There is no example for this role, since it takes a Bluetooth cube and its
driver. This is how it goes:

1. A pilot opens a session, of a 3x3x3.
2. The source sends `source.attach`, with the name of the cube and its
   `facelets`. A client that is both does it on the same connection.
3. The source sends each thing the cube says as an `input`: `cube.move`
   above all, with its `clock`. An accepted input gets no answer.
4. From there the moves lead the attempt: the daemon sees the scramble being
   done, starts the time at the first move, and stops it when the cube is
   solved.
5. The source leaves with `source.detach`. If it vanishes, the daemon tells
   the others with a `cube.link`.

The [cube topics](PROTOCOL_V2.md#events) are in the contract. The source of
term-timer is [client/cube.py](../../term_timer/client/cube.py), and its
drivers are in [bluetooth/drivers](../../term_timer/bluetooth/drivers).

## Pitfalls

- **Holes in `seq` are normal.** The counter is shared by every session and
  every topic, the ones you do not follow included. It gives the order, not
  the losses.
- **Several sessions may be open at once**, one per terminal. Follow the
  `sid`, or two solves will be mixed on your screen.
- **The port and the token change** each time the daemon starts. Never keep
  them in a configuration.
- **`cube.gyro` or `cube.rotation`, not both**, when you draw a cube: they
  are the same rotation, told twice.
- **A `+2` is not in the `time`.** Add the two seconds yourself, from the
  `flag`.
- **Read all the time.** A client that stops reading is disconnected, with
  the code `4408` when its queue is full. Do slow work elsewhere than in the
  loop that reads. Connect again: the `welcome` says how things stand.
- **A browser is refused**, with an HTTP 403. The daemon only takes the pages
  served by `term-timer serve`. For a web overlay, write a small program that
  talks to the daemon on one side and to your page on the other.
- **`solves.delete` is never sent twice.** When the connection ends before
  the answer, read the session again to know what happened.
- **The token opens everything**, deletions included. Do not print it, log it
  or send it anywhere.

## In another language

Anything with a WebSocket client and JSON will do. Check four things:

- frames are text, not binary, and may weigh up to 16 MiB;
- the library answers the pings, or it is disconnected after ten seconds;
- it sends no `Origin` header, as some do by default;
- it does not go through the proxy of the environment.

In JavaScript, a `clock` in nanoseconds goes beyond the exact integers after
104 days of uptime. The error is a few nanoseconds.

The examples are tested on Linux. On Windows nothing here has been tried.

## Clients to read

They are in [term-timer-clients][clients], in Python:

- `tt-tail` prints every event. Keep it open while you write yours.
- `tt-polaris` reacts to one precise solve, the daily of the day, and calls
  a web service.
- `cube-cast` draws the cube in 3D, from the moves and the gyroscope.

[clients]: https://github.com/Fantomas42/term-timer-clients

## Changing the protocol

A field or a topic is missing? Open an issue, or a pull request changing
these together:

1. the contract, `PROTOCOL_V2.md`;
2. the code, in `term_timer/protocol/`, `term_timer/hosting/`,
   `term_timer/daemon/` or `term_timer/engine/`;
3. the tests. `term_timer/tests/test_protocol_documents.py` compares the
   names of the contract with the ones of the code, and runs the examples.

Adding breaks nobody, since a client ignores what it does not know. Renaming
or removing breaks everybody and asks for another version: add the new field
next to the old one instead. The [evolution
rules](PROTOCOL_V2.md#evolution-rules) say it in full.
