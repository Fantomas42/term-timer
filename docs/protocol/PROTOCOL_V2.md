# The term-timer protocol, version 2

> **Spoken by term-timer and by every one of its clients.** This file is
> the only authority. The daemon and the arena implement all of it. The
> daemon knows nothing of `room.*`, `match.*` nor of a session of the kind
> `match`.
>
> New here? Start with the [guide](README.md), and its examples.

The protocol is a conversation. A server decides, any number of clients ask it
things, feed it with what they see, and hear what it decided.

Two servers speak it, and a client never needs to know more than this
document to talk to either of them:

- **the daemon**, on `127.0.0.1`, holds your solves, runs your sessions
  and computes your statistics;
- **the arena**, on the local network, runs the battles and holds no
  personal data.

They never talk to each other. Only a client knows both.

What the daemon says and takes is settled here. So are the rules of a
battle and the messages of the arena, which may still change until
people play with it.

## Vocabulary

One word for one thing, in the code, in the protocol and in the docs.

| Word | Meaning |
|---|---|
| **Client** | A program connected to a server. It sees, shows and dates; it never decides of a result |
| **Server** | The daemon or the arena. It decides; it never talks to a cube, a screen or a speaker |
| **Engine** | The rules of an attempt, shared by both servers. No network, no file, no clock, no screen |
| **Session** | An activity opened by a client, of a given *kind*: `solve`, `train`, `drill`, `ghost`, `daily`. In the arena, `match` |
| **Attempt** | Scramble, inspection, solve, decision. One state machine for every kind |
| **Pilot** | The client commanding a session. One at most |
| **Source** | The client feeding a session with the moves of a cube. One at most, often the pilot |
| **Observer** | Any client listening. No limit |
| **Query** | A question asked outside any session |
| **Room** | In the arena, the people gathered to play together |
| **Match** | In a room, one attempt per player on the same scramble |
| **Battle** | The matches of a room, one after the other, and their ranking |
| **Seat** | The place of a player in a battle. It belongs to a key, not to a connection |
| **GO** | The date the time of a match starts at, the same for everyone |

A session with a source is a **cube** session, one without is a
**manual** session. Nothing else tells them apart.

## Transport

WebSocket, one JSON object per text frame, UTF-8. `data`, `args`, `ok`
and `error` are always objects, never arrays nor scalars. A frame over
16 MiB closes the connection.

### Finding the daemon

One daemon runs per `TERM_TIMER_HOME`. It listens on `127.0.0.1`, on a
port given by the system, and says so in `daemon.json` in that
directory, readable by its owner alone:

```json
{
  "v": 2,
  "pid": 48211,
  "port": 41873,
  "token": "p3Jx0m7Qd2…",
  "version": "2.0.0",
  "started": 1797933600.0
}
```

The file is written once the port is open and removed on a clean stop. A
killed daemon leaves it behind. A client reads it again at every
reconnection: a restarted daemon has another port and another token.

What a client does when it finds no file, or a file nobody answers
behind, depends on what it came for:

- **a client that needs the daemon**, to open a session or to ask a
  question, starts it and waits for the file;
- **an observer waits, and never starts it**: a daemon nobody uses has
  nothing to show, and one somebody stopped stays stopped. It may wait
  for days, so it looks at the file rather than at the port, and leaves
  an address that failed alone for longer and longer until the file
  changes: the port of a dead daemon may belong to another program.

An observer never prevents anything: `daemon.stop` looks at the sessions
and not at the connections, and an observer that leaves, sleeps or falls
behind changes nothing for the others.

A browser cannot read that file. The page is served by
`term-timer serve`, which reads it on its behalf.

Two checks stand at the door, because any web page open in a browser may
try `ws://127.0.0.1`:

- a connection carrying an `Origin` that is not the one of
  `term-timer serve` is refused with an HTTP 403, before any frame. A
  native client sends no `Origin`;
- the `token` of the file is asked for in the `hello`.

### Finding an arena

The arena is a program of its own, started by the client of the host. It
holds one room, and stops two minutes after the last human left, or
when nobody opened its room in that time. It speaks `wss://` with a certificate it signs itself, made again each time
it starts. The invitation carries what is needed to trust it:

```
tt-arena://192.168.1.20:5344/K7QM?fp=9f2c61d07be84a35c1d2f09a6b7e4418
```

`K7QM` is the room, `fp` the first 32 digits of the SHA-256 of the
certificate, in hexadecimal: enough that no other certificate can be made
to match, and short enough for a line of a terminal. A native client
refuses any other certificate. Given an address and a room without `fp`,
it shows the fingerprint and asks its user to compare it with the one the
host sees, before it says anything. A browser cannot be told about a
fingerprint: its user accepts the certificate by hand, once.

An arena says where it listens to the program that started it, and to
nobody else: one line of JSON on its standard output, `port`,
`fingerprint`, the whole one, and `token`.

`5344` is the usual port, not a promise: another one is taken when it is
busy. No web page is let in yet, as with the daemon. The code of a room is made of
letters and digits that cannot be taken for one another: no `0`, `O`,
`1` nor `I`.

## Frames

Every frame says what it is in `type`.

| `type` | Direction | Purpose |
|---|---|---|
| `hello` | client → server | First frame of a connection |
| `challenge`, `proof` | arena → client, client → arena | Identity of a player, arena only |
| `welcome` | server → client | The connection is open, here is where things stand |
| `request` | client → server | Something asked, always answered |
| `response` | server → client | The answer |
| `input` | client → server | Something seen, never answered |
| `event` | server → clients | Something that happened |

Frames of one connection are handled in the order they are sent. A
response is ordered with the events around it: when a client reads the
answer to a request, it has already received every event published
before that answer.

### `hello` and `welcome`

```json
{
  "type": "hello",
  "v": 2,
  "client": {"name": "term-timer", "version": "2.0.0", "build": "577d18b"},
  "token": "p3Jx0m7Qd2…",
  "topics": ["cube.", "session."]
}
```

`topics` are prefixes and select the events received
as an **observer**. A client always receives the events of a session it
pilots, listed or not. An empty list is the way of a client that only
asks questions.

`token` is the one of `daemon.json`. An arena asks for none, but for
opening the room: it gives a token to the program that started it, and to
nobody else. A player shows an [identity](#identity) instead.

`build` is optional: a fingerprint of the code term-timer runs from.
When the one of the client and the one of the server differ, the daemon
outlived an update, and the client proposes a restart. With an arena, the
two computers do not run the same term-timer, and the client says so.

```json
{
  "type": "welcome",
  "v": 2,
  "server": {"role": "daemon", "version": "2.0.0", "build": "577d18b"},
  "cid": "c7",
  "ts": 1797940800.512,
  "seq": 8120,
  "sessions": [
    {
      "sid": "a3f1c8d2",
      "src": "solve",
      "snapshot": {
        "session.info": {"kind": "solve", "name": "default", "…": "…"},
        "session.state": {"state": "scrambled", "…": "…"},
        "session.scramble": {"scramble": "U2 R' L2 F' …", "…": "…"},
        "cube.link": {"connected": true, "reason": "opened"},
        "cube.facelets": {"facelets": "UDBFUDLLL…"}
      }
    }
  ]
}
```

A **snapshot** maps a topic to the `data` of its last event, for every
topic that carries a state (marked ● below). A client handles it with
the very functions handling the events: arriving late and reconnecting
stop being special cases. `cube.facelets` is the one exception to "last
event": the server follows the cube move by move, and gives its state as
it is now.

The snapshots of the `welcome` are whole, whatever the `topics` of the
client. A state in there already happened: a client telling news, a sound
or a flash, keeps quiet on it.

**Several sessions may be open at once**, one per terminal, and a client
showing one cube chooses. The clients of `term-timer-clients` follow the
session with a cube, the last opened when there are several, until that
cube goes. The state of the others is out of date by then: connecting
again is how a client gets a fresh snapshot.

Everything up to `seq` is in the snapshot, everything after it comes as
events. `ts` is the clock of the server, for a client on another machine
to know how far its own is.

The `welcome` of an arena has no session: its client is in no room yet.
The answer to `room.join` carries what stands there.

### `request` and `response`

```json
{"type": "request", "id": 7, "command": "attempt.settle",
 "args": {"verdict": "save", "then": "next"}}

{"type": "response", "id": 7, "ok": {"counter": 129}}

{"type": "response", "id": 7,
 "error": {"code": "wrong_state", "message": "No attempt to settle",
           "state": "solving"}}
```

`id` is chosen by the client and repeated in the answer. An answer
carries either `ok` or `error`, never both. `code` is for programs,
`message` is an English sentence for a log. Answers come in the order of
the requests, those of the queries aside.

### `input`

```json
{"type": "input", "topic": "cube.move",
 "data": {"move": "R'", "serial": 42, "clock": 81234567890123,
          "cube_timestamp": 128734}}
```

An input takes a `sid` next to its `topic` when its client is part of
several sessions, as a command does in its `args`.

Nothing answers an input that is accepted. One that is not — malformed,
or sent by a client that is not the source — is answered by a
`response` whose `id` is `null`, and has no other effect.

### `event`

The same envelope whatever the topic:

```json
{
  "type": "event",
  "v": 2,
  "seq": 8121,
  "ts": 1797940803.118,
  "src": "solve",
  "sid": "a3f1c8d2",
  "topic": "cube.move",
  "data": {"move": "R'", "serial": 42, "clock": 81234567890123,
           "cube_timestamp": 128734}
}
```

| Field | Meaning |
|---|---|
| `seq` | Counter of the server, common to every session and client. **A hole is normal**: another topic, another session, a merged value. It gives the order, not the losses |
| `ts` | Time of publication, epoch seconds, on the clock of the server |
| `src` | Kind of the session. `daemon` or `arena` for an event of the server itself |
| `sid` | The session. Several live side by side in one server: a client following one filters on it. Empty for an event of the server itself |

The server never sends an input back to the client it came from.

## Time

**Whoever sees a thing dates it, and the server subtracts.** Both dates
of a duration come from the same clock, so the network is never part of
a time.

| Field | Clock | Unit |
|---|---|---|
| `clock` | Monotonic clock of the client, any origin | nanoseconds, integer |
| `cube_timestamp` | Clock of the cube, `null` when it did not say | milliseconds |
| `ts` | Wall clock of the server | epoch seconds |
| `time`, `delta`, `value`, `previous` | A duration | nanoseconds, integer |

- Only the difference between two `clock` of **one connection** means
  something. A client reconnecting may start over from another origin.
- Beyond 104 days of uptime, a nanosecond counter no longer fits exactly
  in the numbers of JavaScript. The error is of a few nanoseconds.
- The time of arrival is written down by the server and never used to
  time anything, only to check.
- The engine has no clock. The end of an inspection is therefore told by
  the pilot, as an `attempt.start` whose `cause` is `timeout`. In a match
  nobody tells it: the arena sets the date of the [GO](#the-go).

**When the pilot and the source are two clients**, a key and a move are
dated by two clocks that cannot be compared. The dates of the source
win: a solve started by a key starts at the first move that follows, a
solve stopped by a key stops at the last move received.

**When a solve on the keyboard changes hands**, its pilot lost and
another connection taking the session, the start and the stop would come
from two clocks, and there is no source to fall back on: the attempt is
cancelled, `pilot_lost`.

## The attempt

Nine states. Six are lasting, three are crossed
and announced on the way.

```
configure ─► init ─► scrambling ─► scrambled ─► inspecting ─► inspected ─► solving ─► stop ─► saving ─► init
                                       └──────── no countdown ───────────────►            └─ nothing to decide ─► init
```

| State | Lasting | Meaning |
|---|---|---|
| `configure` | | The session opens |
| `init` | ● | An attempt is prepared. Lasts only while a lost source is waited for |
| `scrambling` | ● | The scramble is known and being applied |
| `scrambled` | ● | Ready to start. Crossed at once when there is a countdown |
| `inspecting` | ● | The countdown runs, on the side of the clients |
| `inspected` | | The inspection is over |
| `solving` | ● | The time runs |
| `stop` | | The time is known, the attempt is saved |
| `saving` | ● | A decision is waited for |

### Transitions

One line per thing that may happen, one column per lasting state. A
cell gives the state that follows and what comes with it. **—** means
nothing changes and nothing is wrong. **✕** is the error `wrong_state`,
**⊘** the error `not_allowed`.

| | `init` | `scrambling` | `scrambled` | `inspecting` | `solving` | `saving` |
|---|---|---|---|---|---|---|
| `cube.move`, `cube.history` | — | `session.progress`; state reached → `scrambled` | → `solving`, at the date of the move | → `solving`, at the date of the move | recorded; goal reached → `stop`, at the date of the move | two moves undoing each other settle the attempt |
| `cube.rotation` | — | `session.progress` | — | — | recorded, at its date | the cube turned upside down and back settles the attempt |
| `cube.hold` | — | — | — | — | — | — |
| `attempt.scrambled` | ✕ | manual: → `scrambled`; cube: ⊘ | ✕ | ✕ | ✕ | ✕ |
| `attempt.skip` | ✕ | cancelled `skipped` → `init`, new scramble | ✕ | ✕ | ✕ | ✕ |
| `attempt.start` | ✕ | ✕ | → `solving` | → `solving` | ✕ | ✕ |
| `attempt.stop` | ✕ | ✕ | ✕ | ✕ | → `stop`; cube without any move: cancelled `misfire` → `init`; by hand, on another connection than the start: cancelled `pilot_lost` → `init` | ✕ |
| `attempt.settle` | ✕ | ✕ | ✕ | ✕ | ✕ | → `init`, or end of the session |
| `source.attach` | → `scrambling` | → `scrambling`, cube, same scramble | cube from the next attempt on | same | same | same |
| `source.detach` | → `scrambling`, manual | → `scrambling`, manual, same scramble | manual, same attempt | same | cancelled `source_lost` → `init` | manual from the next attempt on |
| Source lost | — | → `init`, same scramble | → `init`, same scramble | → `init`, same scramble | cancelled `source_lost` → `init`, new scramble | — |
| Pilot lost | waits | waits | waits | waits | waits | waits, then settled `save` |
| `session.close` | end | end | end | end | cancelled `closed`, end | settled `save`, end |

The cube follows every move in every state, the ones marked —
included: the server always knows how the cube stands. It is kept in the
frame the cube gives itself, the one of `cube.facelets`: a rotation of
the whole cube is part of what is recorded, and changes nothing to its
state.

**A cube takes the attempt still being scrambled.** A session is opened
before its source attaches, and draws its first scramble at once: waiting
for the next attempt would make the first one manual, always. The
scramble is the same, published again since the moves leading to it
depend on the state the cube is in. A cube already in the scrambled state
goes to `scrambled` at once: there is nothing left to turn.

A source that leaves on purpose hands the attempt over to the keyboard as
long as the time does not run: the cube is scrambled all the same.

Only a 3x3x3 session takes a source, `not_allowed` anywhere else.

**The move that starts the solve is part of it**, after an inspection as
well as without one: a reconstruction missing it no longer solves the
cube.

**Every attempt that reached `solving` ends with exactly one** of
`session.solve`, `session.train`, `session.drill` or `session.cancel`.
A cancelled attempt does not move `counter` on. A match is never
cancelled: every player gets exactly one `match.result` in each.

The option `solves` ends the session, `completed`, after that many
attempts: kept, discarded, skipped or misfired. A retry does not count,
nor does an attempt whose source or pilot was lost.

### What ends a solve

| Kind | Goal | Decision |
|---|---|---|
| `solve`, `ghost`, `daily` | The cube is solved | `saving`, unless the session is a free play |
| `train` | The step trained is done | `saving` |
| `drill` | The algorithm is over. A wrong move cancels the attempt, `bad_move`, and ends the session | None |
| `match` | The cube is solved | None, the arena judges. What changes in the table above is in [A battle](#a-battle) |

Stopped by a key on a cube that is not at its goal, an attempt is a
`DNF`. Without a source nothing can be checked, and the flag is the
player's to give.

### Settling

A match has no decision: its time stands as soon as it stops, and only a
[ruling](#verdicts) of the host changes what it is worth.

An attempt is **written the moment it stops**. The decision corrects
what is written, or takes it back. A client that crashes in front of the
prompt loses nothing.

| `verdict` | Effect | Offered |
|---|---|---|
| `save` | Kept as it is | Always |
| `dnf`, `plus_two` | Kept with this flag | Manual session of a kind other than `train` |
| `discard` | Taken back, the next attempt has another scramble | Always |
| `retry` | Taken back, the next attempt has the same scramble | When it differs from `discard` |

`then` is `next` or `close`. `rating`, from 1 (`Again`) to 4 (`Easy`),
goes with `save` in a `train` session, for the ones `ratings` lists in
`session.state`. It replaces the rating the server gave.

A training that failed keeps no time, only its rating, always `Again`.
When the session rates nothing there is nothing to decide of: the next
attempt comes without a `saving`.

The keys and the gestures of term-timer translate one to one. A gesture
is settled by the server itself, from the moves it receives: two moves of
a face undoing each other, or a flip, the cube turned upside down and back
in less than 1.2 seconds, that its rotations tell.

| Decision | Key | Gesture | `verdict`, `then` |
|---|---|---|---|
| `save` | any | `U` `R` `F` `L` `B`, or a flip | `save`, `next` |
| `save_quit` | `q`, Esc | `D` | `save`, `close` |
| `discard` | `z` | `M` `S` | `discard`, `next` |
| `quit` | `k` | `E` | `discard`, `close` |
| `retry` | `r` | | `retry`, `next` |
| `dnf`, `plus_two` | `d`, `2` | | `dnf` or `plus_two`, `next` |
| `rate` | `1` to `4` | | `save`, `next`, with `rating` |

## Losing someone

| What happens | What the server does |
|---|---|
| The source disconnects, or says `cube.link` `connected: false` | The table above. The session stays, and waits in `init` for a source |
| The source sends `source.detach` | A decision, not a loss: the session goes on by hand |
| The pilot disconnects | The session stays 60 seconds. `session.pilot` takes it back, from any client. Past that delay, a pending attempt is settled `save` and the session ends, `abandoned` |
| An observer disconnects | Nothing |
| A client does not answer a WebSocket ping for 10 seconds | It is disconnected |
| A client reads too slowly | See below |
| A player is lost during a match | [Their seat is kept](#absences) for 120 seconds. After the GO, the match is a `DNF` for them: a scramble serves once |

Each client has a bounded queue. `cube.gyro` and `cube.facelets` keep
their last value only, and are the only ones merged. Nothing else is
ever dropped: a client whose queue is full all the same is disconnected,
and finds its place again through the snapshot.

| Close code | Meaning |
|---|---|
| `4400` | The first frame is not a valid `hello` |
| `4401` | Wrong token, or wrong proof |
| `4403` | The host removed this player. A client does not come back by itself. Arena only |
| `4408` | Too slow |
| `4409` | The same player came back on another connection, which took the seat. Arena only |
| `4410` | The server stops. `daemon.stopping` says whether it comes back; an arena never does |
| `4426` | This version of the protocol is not spoken here |

## Commands

Who may send what: **P** the pilot of the session, **S** its source,
**H** the host of the room, **\*** any client. A command about a
session takes its `sid` in `args`, left out below; without one, it is
about the session the client pilots or feeds.

### Sessions

| Command | Who | `args` | `ok` |
|---|---|---|---|
| `session.open` | * | `kind`, `options` | `sid`. The client becomes the pilot |
| `session.pilot` | * | `sid` | Takes a session nobody pilots. `sid` and `snapshot`, as in the `welcome`: a client following no topic heard nothing since |
| `session.release` | P | | Lets go of a session without ending it, for 60 seconds like a lost pilot |
| `session.close` | P | | |
| `source.attach` | * | `device` (`name`, …), `facelets` | The client becomes the source |
| `source.detach` | S, P | | |
| `attempt.scrambled` | P | `clock` | |
| `attempt.skip` | P | | |
| `attempt.start` | P | `clock`, `cause` (`key`, `timeout`) | |
| `attempt.stop` | P | `clock` | `time`, `flag`. Empty when the attempt is cancelled instead, `session.cancel` saying why |
| `attempt.settle` | P | `verdict`, `then`, `rating` | `counter` of the next attempt |

The `options` of a `solve` session: `session`, `cube_size`,
`free_play`, `solves`, `countdown`, `method`, `orientation`,
`show_steps`, and how scrambles are drawn: `scramble`, `scrambles`,
`seed`, `iterations`, `easy_cross`, `x_cross`, `edges_oriented`. All
optional, the configuration of the daemon standing for the missing ones.
`session` names a file: a name reaching out of the directory of the
solves is a `bad_request`. The daemon completes it with
what makes its scrambles special, `seed-<seed>`, `easy-cross`, `x-cross`,
`edges-oriented` or `iterations-<n>`: read the final name in
`session.info`, whose `options` keep the one asked for in `session`.
What only changes a screen or a sound is not in there: it belongs to the
client.

The options of a race, `daily` or `ghost`, are the same without
`session` nor what draws a scramble: every attempt is made on one
scramble, found when the session opens, and is written in a file of its
own. `accepts` never offers a retry: the next attempt is on the same
scramble anyway. Next to them:

| Kind | Option | |
|---|---|---|
| `daily` | `date` | The day, `YYYY-MM-DD`, by default the one the daemon opens the session on. It names the session, and stays when midnight passes. A client sends the day its user sees |
| `ghost` | `reference` | What to race. A number is the rank of a solve in the selection, from 1; a text is the beginning of the key of a scramble already raced, 4 characters at least |
| `ghost` | `sessions`, `excluded`, `devices` | The selection the rank is taken in, as in the queries |

A `reference` naming nothing is `not_found`, and one that cannot be
analysed, a DNF or a solve without its moves, is `not_allowed`. The
session of a `ghost` is named after the key of its scramble. Its
reference is one of its attempts, the first one: it counts in the
averages and in `counter`, and is written along with the first attempt.

The time to beat is the best one on the scramble, penalties included,
whatever it was made with. It is chosen again before each attempt, so an
attempt that wins is the next one to beat. A free play races it too, and
writes nothing.

The options of a `train`, all optional, next to `free_play`, `solves`
and `orientation`. The session is named after its step.

| Option | |
|---|---|
| `step` | `cross`, `xcross`, `ecross`, `ll`, `oll`, `pll`, `f2l` or `af2l` |
| `cases` | Codes of the cases. They are then drawn at random, still rated. Not with `filter` |
| `filter` | Families and groups |
| `state` | States of the cards: `new`, `learning`, `relearning`, `review`, `stable`. A case leaving them leaves the session, which is `completed` without any left |
| `oldest`, `slowest` | How many of the least practiced, or slowest, cases to keep |
| `random` | How many cases to keep at random, -1 for all. Nothing is scheduled |
| `new_cases` | How many cases never seen may be introduced, 5 by default |
| `fsrs` | Whether the attempts are rated |
| `rating` | `auto`, or `manual` to leave it to the player |
| `seed` | The same cases and setups every time |

No case matching is `not_found`, a case unknown or without a setup is
`not_allowed`. The cube need not be solved before a scramble: its step
being done is enough.

The options of a `drill`, next to `solves`, `countdown` and
`orientation`. Nothing is written, `free_play` is not one of them.

| Option | |
|---|---|
| `algorithm` | Required, two quarter turns at least. The moves to repeat, as the solver reads them: `orientation` is what the moves of the cube are turned with before being compared |
| `duration` | Seconds the session lasts from its opening, 0 for no limit. It is then `completed`, a repetition under way being cancelled, `closed` |

There is no `session.scramble` in a drill, and no decision: whatever the
state of the cube, a repetition is ready, `scrambled`, as soon as the one
before it is over, and `accepts` never offers `attempt.settle`. The next
repetition starts at its first move, so no move is lost in between. With a
`countdown`, `attempt.start` goes to `inspecting` first, and a second one
to `solving`. A rotation found in the gyroscope counts as a move.

One option is common to every kind: `routine`, a boolean, says that the
session is the step of a routine. It comes back in `session.info` and
`session.solve`, for whoever tells the two apart. The only thing it
changes is the `counter` of a `solve`, which starts from 1.

### Queries

The daemon computes and answers with data, the
client draws: never a color, a table nor a formatted time. Durations are
nanoseconds, dates epoch seconds, `0` as an average or a best is a DNF,
`null` is not enough solves to tell.

| Command | Serves | `args`, next to the selection |
|---|---|---|
| `sessions.list` | `index` | `cube_size` only, every cube without it |
| `solves.list` | end of a session | `cube_size`, `kind` (`solve` by default, `daily`, `ghost`, `match`), `session`, `offset`, `limit` only |
| `solves.find` | `list` | `limit`, `sort`, `filters` |
| `solves.get` | `detail` | `kind`, `id`, `method`, `orientation`, `disable_rotations` |
| `stats.get` | `stats` | `trim`, `series`, `distribution` |
| `graph.get` | `graph` | `trim`, `series` |
| `cfop.get` | `cfop` | `orientation`, `trim` |
| `doctor.get` | `doctor` | `kind`, `method`, `orientation`, `window`, `trend` |
| `dailies.list` | `daily --summary` | `cube_size` only |
| `ghosts.list` | `ghost` | |
| `ghosts.get` | `ghost --summary` | `reference`, as in `session.open` |
| `trainings.list` | `train --list` | The options of a `train`, instead of the selection |

**The selection** says which solves a question is about: `cube_size` (3),
`sessions` (names, all of them when empty), `excluded` (sessions left out
when `sessions` is empty) and `devices` (names of cubes, any when empty).
Solves of several sessions are put together, oldest first, two with the
same `date` counting once. A session without a file has no solve: a
selection may be empty, `total` is then 0 and it is no error.

The solves are the ones of `solve`. `solves.get` and `doctor.get` take a
`kind` as well, `solve` by default, `daily`, `ghost` or `match`: the
selection is then made among the solves of that kind, `sessions` naming
a day (`YYYY-MM-DD`) for a `daily` and the key of a scramble for a
`ghost`. The first solve of a `ghost` is its reference.

What is not said is what the daemon is set to: `method`, `orientation`
(two faces, or `auto`), `trim` (`p5`, `m`, `2`), `series` (`mo3`, `ao5`;
also `mb3` and `mw3` for `graph.get`), `distribution` (seconds of a
slice, 0 to choose one).

**Answers come when they are ready**, not in the order of the questions:
`id` tells which is which, and a move sent after a question does not wait
for it. A few questions are computed at once, the others wait. Those of a
client that leaves are given up, and so are all of them when the daemon
stops: the connection closes without an answer. Nothing is cached: an
answer is about the files as they are when it is computed.

| Command | Answer |
|---|---|
| `sessions.list` | `sessions`: `cube_size`, `name`, `total`, `advanced` (solves with their moves), `last` (a date), `best` |
| `solves.list` | `total`, `solves` |
| `solves.find` | `cube_size`, `total` of the selection, `matched` by the filters, `best`, `worst`, `solves`: `rank` in the selection, `session`, `id` in it, `date`, `time`, `final_time`, `flag`, `scramble`, `comment`, `device` |
| `solves.get` | `total`, `solve` as it is stored, `cube_size`, `session`, `id` in it, `analysis`. With no such solve, `total` and a `null` `solve` |
| `stats.get` | `cube_size`, `total`, `dnf`, `time`, `mean`, `median`, `stdev`, `best`, `worst`, `mb3`, `mw3`, `series` (`kind`, `size`, `value`, `best`), `distribution` (`count`, `edge`) |
| `graph.get` | `cube_size`, `total`, `times`, `series` (`kind`, `size`, `values`, as long as `times`) |
| `cfop.get` | `total`, `analysed`, `mean` score, `cases` by step: `case`, `count`, `frequency`, `probability`, `recognition`, `execution`, `time`, `ao5`, `ao12`, `qtm`, `tps`, `etps` |
| `doctor.get` | `analysable`, `report` (`total`, `findings`, `pairs`), `previous`: the same for the window before, `null` without `trend` or without solves; `report` is `null` when nothing is analysable. `sessions` and `previous_sessions`: how many solves each session gave to these windows, by name, the largest first |
| `dailies.list` | `total` attempts, `days`: `date` (`YYYY-MM-DD`), `times`, oldest day first |
| `ghosts.list` | `ghosts`: `key`, `id` of the reference in the selection or `null`, its `date`, `scramble`, `attempts`, `best` to beat. The fastest first, the ones without a time last |
| `ghosts.get` | `key`, `label` to show (`#12`, or the beginning of the key), `solve`, the reference as it is stored, `analysable`, `solves`, the attempts stored, none when it was never raced |
| `trainings.list` | `cases`: the codes a session would take, in their order, `matching`, `total`, `trainings`: the ones trained, by code, as they are stored |

- **`solves.list`** gives the solves as they are stored, oldest first, so
  the `id` of a solve is `offset` plus its rank in the answer, from 1.
  `limit` is 1000 at most, and by default: a client wanting more asks for
  the next page.
- **`solves.find`** sorts by `date`, the latest first, or by `time`. A
  positive `limit` keeps the first ones, a negative one the last ones, 0
  all of them. `filters` holds flags, `with_comments`,
  `without_comments`, `connected`, `unconnected`, `dnf`, `plus_two`,
  `no_penalty`, texts, `search_comment`, `search_scramble`, and bounds,
  `min_time`, `max_time`.
- **`solves.get`** takes as `id` the rank in the selection, 1 being the
  oldest; 0 and below count from the end, 0 being the latest. `analysis`
  is `null` for a solve without its moves. Otherwise it holds `method`,
  `orientation`, `orientation_moves`, `reconstruction`, the figures of
  the solve (`score`, `tps`, `fluency`, `recognition_time`…), `metrics`,
  `steps`, `highlights` (sentences) and `diagnostics`. A step carries its
  moves four times, as text: `moves`, `moves_reoriented`,
  `moves_humanized` and `moves_prettified`.
- **`doctor.get`** diagnoses the last `window` solves that can be, 50 by
  default. A `finding` has the fields of a diagnostic and `count`,
  `frequency`, `impact_per_solve` (seconds) and `impact_deviation`, the
  standard deviation of that impact from a solve to another, one without
  the diagnostic counting for 0. Its `expected_value` is a number, or two
  for a range. The pauses, in a diagnostic as in a finding, have a
  `breakdown`: the seconds lost in them by step, the costliest first,
  averaged over the window in a finding.
  `pairs` holds the pairs of the F2L slower than the others by more than
  chance explains, most often none: `pair`, 1 for the first one solved,
  `phase`, `recognition` or `execution`, and `gap`, in seconds.
  `trainings` tells, by `command` of a finding, what the trainer knows of
  what it trains: `step`, `case`, empty for the whole step, `due`, when the
  card of that case is to be reviewed, in epoch seconds or `null`, and
  `overdue`, how many cards of the step are due. A step never trained is
  left out.

A file that cannot be read is `storage_failed`, its name being in the
message, and an answer over 16 MiB is `too_large`: narrow the selection.

### Writings

The daemon is the only one to write solves and
trainings. A session writes its own attempts. A client changes a solve
already written, or adds the one of a battle, with three commands:

| Command | Serves | `args` | `ok` |
|---|---|---|---|
| `solves.add` | `battle` | `cube_size` (3), `kind` (`match`, required), `session`, `solve` | `total`, the solves of the session |
| `solves.edit` | `edit`, web | `cube_size` (3), `kind` (`solve` by default, `daily`, `ghost`, `match`), `session`, `id`, `date`, and `flag`, `comment` or both | `total`, the solves of the session |
| `solves.delete` | `delete`, web | `cube_size`, `kind`, `session`, `id`, `date` | `total`, the solves left |

An arena keeps nothing: `solves.add` is how a player keeps their own
solve, `match` being the kind of what is made there. Any other kind is
`not_allowed`. Those solves stay apart, in a directory of their own: only
the questions that take a `kind` read them, `solves.list`, `solves.get`
and `doctor.get`. `solve` holds:

- `date`, in epoch seconds, `time`, in nanoseconds from the GO, and the
  `scramble` that was drawn;
- `moves`, each with the milliseconds since the first one: `R@0 U'@150`;
- `device`, the name of the cube, optional.

It has no flag: the daemon applies the moves to the scramble, and writes a
`DNF` unless they solve the cube. What the arena or its host made of the
result does not count. A solve whose `time`, `scramble` and `moves` are
already in the session is not written again: a client without an answer may
send it again, unlike a deletion.

The `id` of a solve is its rank in its session, from 1, as `solves.list`
gives it, and a deletion shifts the ones after it. The `date` of the
solve therefore goes with its `id`: when the two do not designate the
same solve, the answer is `conflict`, and `not_found` when the session
has no such rank. Either way nothing is written, and the client reads
the session again. `id` and `date` are both required.

`flag` is `""`, `DNF` or `+2`; an empty `flag` or `comment` removes it.
The flag of a solve with its moves is refused, `not_allowed`: the moves
are authoritative. A file that cannot be read is `storage_failed` and is
never written over; so is a disk that is full. The file is then the one
it was: it is replaced whole, or not at all.

A client that gets no answer, the daemon having died, does not know
whether the change is written. It must not send a deletion again by
itself: it says so, or reads the session first.

A change is allowed at any time, on the session being solved in as well.
A solve waiting for its decision may be edited, and its comment outlives
the decision; deleted, the decision writes nothing. No event tells the
others of a change.

### Conversions

Two questions, answered as the queries are. **They write nothing**: the
command prints the solves, and the user keeps them where they want.

| Command | Serves | `args` | `ok` |
|---|---|---|---|
| `solves.import` | `import` | `path`, `offset` | `recognised`, `total`, `digest`, `solves` |
| `sessions.merge` | `merge` | `paths`, `offset` | `missing`, `total`, `digest`, `solves` |

The files are named, not sent: an export may weigh more than a frame. A
path is absolute, the daemon not being where its client is.
`recognised` is false for an export of an unknown kind, `missing` holds
the positions, from 0, of the files that are not there. Merged, the
solves are sorted by `date`, the last one read staying when two have the
same.

An answer holds as many solves as fit in about 2 MiB, from `offset`:
while there are fewer than `total`, ask for the next ones. The files are
read again each time. When `digest` is not the one of the first answer
they changed in between, and the client starts over.

### The daemon

| Command | `args` | `ok` |
|---|---|---|
| `daemon.status` | | `version`, `build`, `pid`, `started`, `sessions`, `clients` |
| `daemon.reload` | | `changed`: the names of the settings that changed |
| `daemon.stop` | `force`, `restart` | |

In a status, a session has its `sid`, `kind`, `name` and `state`, and the
`pilot` and `source` of its `session.info`, null when there is none. A
client has its `cid`, the `name` and `version` of its `hello`, the date
it `connected`, in seconds as `started` is, and the `topics` it follows.
An older daemon tells only the `cid` and the `name` of a client, and
neither the `pilot` nor the `source` of a session.

`daemon.stop` is refused with `busy` while a session is open, unless
`force` is true. `restart` only announces what comes next, the program
that asked is the one starting the daemon again. An opening or a
connection coming in the meantime is refused, `busy` or `4410`. A reload that cannot
read the configuration answers `invalid_config` and keeps the former
one.

A signal cannot be refused: `systemctl --user stop` stops the daemon
even during a session, as `force` does. An attempt already stopped is
written, a running one is lost.

### The arena

| Command | Who | `args` | `ok` |
|---|---|---|---|
| `room.open` | * | `name`, `rules`, `role` (`player` by default, `spectator`), `options` | `invitation`, and what `room.join` answers. The client becomes the host |
| `room.join` | * | `room`, `role`, `options` | `room`, `sid` of the session of the player, `null` for a spectator, `snapshot` of the room, `results` and `steps` of the match, `sessions` of the players, as in a `welcome` |
| `room.ready` | player | `ready` | |
| `room.leave` | * | | |
| `room.judge` | H | `match`, `player`, `ruling` (`accept`, `refuse`) | |
| `room.remove` | H | `player` | |

`rules`, all optional, are the same for everyone and never change once
the room is open:

| Rule | Default | |
|---|---|---|
| `cube_size` | 3 | The only one: a player needs a cube |
| `matches` | 5 | How many a battle has |
| `countdown` | 15 | Seconds of the inspection, 3 at least: the GO is told ahead |
| `start_within` | 30 | Seconds left to scramble once a first human is done |
| `finish_within` | 60 | Seconds left to solve once a first human is done |
| `solve_within` | 300 | Seconds a scramble, or a solve, lasts at most |
| `pause` | 10 | Seconds between two matches |

- `options` are those of the player alone: `orientation` and `method`, as
  in `session.open`. An arena reads no configuration: a client sends its
  own, and the missing ones are `UF` and `cf4op`. A player taking their
  seat back keeps those they came with, and a spectator has none.
- A rule is 3600 at most, and one an arena does not know is ignored.
- `results` has the `match.result` told so far of the match shown in the
  `snapshot`, in their order: they come one by one, and no snapshot has
  them. It is empty before a first match.
- `steps` has the `session.step` told so far in that same match, in their
  order, each with the `sid` it is of. It is empty until the first one.
- `room.join` from a client already in the room answers the same, and
  changes nothing: its cube stays. A spectator may ask to play that way.
- `room.open` takes the token the arena gave to who started it,
  `not_allowed` without. A second one is `busy`: an arena has one room.
- `room.join` with a code that is not the one of the room is `not_found`.
  A new player coming while a battle runs is `wrong_state`, and may watch
  it; one who has a seat takes it back, whatever the phase.
- `room.ready` is `not_allowed` to a player without a source, or whose
  client never told [its time](#telling-the-time).
- In the session of a match, a player may only send `source.attach`,
  `source.detach` and `attempt.stop`. The others are `not_allowed`.
- `room.judge` on a result there is nothing to [rule](#verdicts) about is
  `not_allowed`, and `not_found` on a match or a player that has none.
- `room.remove` works in any phase, on a bot, a spectator or a player who
  is away too. Someone who is not in the room is `not_found`, and the host
  is `not_allowed`: they use `room.leave`. See [Absences](#absences).

#### Telling the time

`arena.clock` is an event sent to one client, whatever its `topics`. It
is answered at once, by an input:

```json
{"type": "event", "v": 2, "seq": 412, "ts": 1797940803.118,
 "src": "arena", "sid": "", "topic": "arena.clock", "data": {"ping": 7}}

{"type": "input", "topic": "clock.tell",
 "data": {"ping": 7, "clock": 81234567890123}}
```

| Input | Who | `data` |
|---|---|---|
| `clock.tell` | * | `ping`, the one received, and `clock`, read when it was |

The arena asks 8 times when a client joins, then every 5 seconds. It
takes the clock of the client for read halfway between the question and
the answer, and believes the fastest exchange of the last minute: the
error is at most half of it.

### Errors

| `code` | Meaning |
|---|---|
| `bad_request` | Malformed, or an argument is missing or invalid |
| `unknown_command` | Not known by this server |
| `wrong_state` | Not in this state. `state` says which one it is |
| `not_allowed` | Never in this session: a flag on a cube, a skip in a match, a race against a DNF |
| `not_pilot`, `not_source`, `not_host` | Someone else's to do |
| `pilot_taken`, `source_taken` | There is one already |
| `unknown_session`, `not_found` | No such session, no such solve to race or to write on, no such room |
| `conflict` | The solve is not the one designated any more |
| `busy` | A session is open, or the room of an arena |
| `invalid_config` | The configuration cannot be read |
| `storage_failed` | Nothing could be written, and the attempt stays in `saving`; or a file could not be read |
| `too_large` | The answer does not fit in a frame |
| `internal` | A bug of the server |

## Events

● marks what a snapshot carries. No topic is the prefix of another: that
is why the moves told after the fact are `cube.history`, and not
`cube.move_history`, which a client asking for `cube.move` would get.

### `cube.*` — what the hardware produces

A source sends these as inputs, the server passes them on to the
observers as events, as they are: the events of the drivers, a replay
feeding the very same ones as a real cube. `clock` and `timestamp`, epoch
seconds, travel with every one of them. A field a cube does not report is
absent.

| Topic | | `data` |
|---|---|---|
| `cube.link` | ● | `connected`, `reason`: `opened`, `closed`, `lost`, `scanning`, `failed` |
| `cube.hardware` | ● | `hardware_name`, `hardware_version`, `software_version`, … |
| `cube.battery` | ● | `level`, `charging_state` |
| `cube.config` | ● | `gyroscope_enabled`, `gyroscope_ready` |
| `cube.facelets` | ● | `facelets`, `serial`, `state` |
| `cube.move` | | `move`, `serial`, `face`, `direction`, `cube_timestamp`, `local_timestamp` |
| `cube.history` | | Same: a move the cube reports after the fact, to fill a gap |
| `cube.rotation` | | `move`: `x`, `y`, `z` and their inverses, found by the source in its gyroscope |
| `cube.hold` | ● | `up`, `front`: the faces above and in front, `sure`, `clock` |
| `cube.gyro` | | `quaternion` `{w,x,y,z}`, `velocity` `{x,y,z}`, `yaw` |
| `cube.solved` | | `cube_timestamp` |
| `cube.reset` | | `result` |

`serial` is the counter of the cube, on eight bits: it goes from 255
back to 0.

`cube.gyro` is already in the frame of a renderer, right-handed, `+X = R`,
`+Y = U`, `+Z = F`, whatever the sensor of the cube: no client has an axis
left to correct. The vertical is the real one, thanks to gravity, but the
front is the one of the sensor, which is anywhere. `yaw` tells where, in
degrees around `+Y`, from the front of the sensor to the one of whoever
holds the cube: turning the `quaternion` by `-yaw` around `+Y`, on its left,
gives the cube as they see it. It is found by the source like the front of
`cube.hold`, supposed as long as that one is not `sure`, and follows the
drift of the sensor. A source that does not find it leaves it out.

`cube.solved` tells a state, not the end of a solve: a GAN cube says it
whenever it comes back to solved, while scrambling or in idle hands too,
with the `cube_timestamp` of the move that got it there.

`cube.reset` is what the cube answered when it was asked to consider
itself solved. `result` is raw, its meaning belongs to the cube, and a
refusal is told like the rest: a client showing successes only would make
a refused reset look like a lost message.

`cube.link` `closed` is a decision, `lost` an observation. `closed` is
said when the cube is let go, not once the radio is done with it, which
takes seconds, and nothing of `cube.*` follows it.

`source.attach` carries the `facelets` of the cube, and the server
publishes them as a `cube.facelets` holding that field alone, before
the `cube.link` that follows: an observer already connected knows how
the cube stands without waiting for the cube to say it again.

Looking for a cube comes before having one: as long as a session has no
source, its pilot may send `cube.link` too, for `scanning`, `failed` or
`opened`. When a source leaves without a word, the server publishes
`cube.link` itself, `connected: false`, and the snapshot forgets all it
knew of that cube.

`cube.hold` tells how the cube is held, found by the source in the same
gyroscope: `DF` is `up` `D` and `front` `F`. The gravity gives the face
above. The one in front is supposed, and `sure` is false, until the moves
of a scramble prove it. It comes at each change, and once the cube is
attached.

A rotation is found once the cube has turned enough, hence told late, and
its `clock` is the date it was done at: earlier than the moves told just
before. The server writes it down at that date, behind the two moves of a
slice when it is the one of a slice. **What is done before the first move
is not recorded**: it is the inspection going on. The rotations leading
from the `orientation` of the session to the hold of the cube open the
moves of the solve instead, dated like its first move. The gestures of
`saving` are read from the real hold too.

Finding rotations stays with the source, which knows the settings of its
cube. A client drawing the cube applies `cube.gyro` **or**
`cube.rotation`: both would turn the cube twice.

### `session.*` — what the server decides

| Topic | | `data` |
|---|---|---|
| `session.info` | ● | `kind`, `name`, `cube_size`, `free_play`, `routine` (when true), `race` (of a race only), `pool` (of a `train` only), `drill` (of a `drill` only), `options`, `pilot`, `source`. Published again when a pilot or a source comes or goes, and when the time to beat changes |
| `session.state` | ● | `state`, `previous`, `at`, `counter`, `accepts`, `countdown`, `ratings` (`train`) |
| `session.scramble` | ● | `scramble`, `oriented`, `rotation`, `facelets`, `cube_size`, `index`, `total`, `case`, `card`, `focus` (`train`), `splits` (`ghost`) |
| `session.progress` | ● | `applied`, `next`, `done`, `total`, `status`: `on_track`, `wrong_direction`, `wrong_face`, `complete`. With `complete`, `time` and `qtm` |
| `session.step` | | `name`, `index`, `time`, `delta`, `htm`, `ghost` |
| `session.result` | ● | `counter`, `time`, `flag`, `saved`, `solve` (but for a `drill`), `rating` (`train`) |
| `session.record` | | `kind`, `scope`, `value`, `previous`, `delta`, `counter`, `case` |
| `session.stats` | ● | `count`, `best`, `mean`, `ao5`, `ao12`, `ao100`, `delta`, `series`, `projections` |
| `session.solve` | | The solve as it is stored, plus `counter`, `session`, `cube_size`, `free_play`, `steps`, and `routine` (when true). See below |
| `session.train` | | See below |
| `session.drill` | | See below |
| `session.cancel` | | `counter`, `reason`: `discarded`, `retried`, `skipped`, `misfire`, `bad_move`, `source_lost`, `pilot_lost`, `closed`, `deleted`. With `bad_move`, the `move` made and the one `expected`, both as the solver reads them |
| `session.end` | | `reason`: `closed`, `interrupted`, `crashed` (a bug of the server), `completed`, `abandoned`, `stopped` |

- `accepts` lists the commands the current state takes, and for
  `attempt.settle` the verdicts it takes:
  `{"attempt.settle": ["save", "discard", "retry"], "session.close": []}`.
  A client builds its prompt and its buttons from it, and never guesses.
- `at` is the `clock` of whatever caused the change, absent when nothing
  dated did. It is on the clock of the client that sent it.
- `session.result` comes at the stop, before the decision. It is what a
  screen shows. `session.solve` comes after the decision. It is what a
  client writes down.
- `solve`, in `session.result`, is the attempt as it is stored, moves
  included: a client shows its analysis before the decision, and one
  taking back a session shows it as well. An arena leaves it out, the
  moves being held back until everyone is done.
- The order at the end of a solve: `session.state` `stop`,
  `session.result`, `session.record` if any, `session.stats`,
  `session.state` `saving`. At the end of a repetition: `session.state`
  `stop`, `session.result`, `session.stats`, `session.drill`,
  `session.state` `init` then `scrambled`.
- `session.stats` is also published when the session opens. A figure is
  `null` when there are not enough solves for it, and 0 for an average
  counting as a DNF. `delta` is the time of the last solve minus the one
  before, `null` for a first solve. `series` has the averages the
  configuration shows after each solve, the ones reached only: `kind`
  (`mo`, `ao`, `mb`, `mw`), `size`, `value`. `projections` has one entry per average followed:
  `size`, `best` and `worst`, what the next solve can make of it, and
  `target`, the time to beat for a new best: `null` when no time does it,
  `"any"` when any time does.
- `session.record` has the `kind` of what was beaten, `single`, `ao5`,
  `ao12`…, and its `scope`: `session`, against the solves of the session,
  or `case`, against every time the trained `case` ever got.
- A record is announced before the decision and never taken back: an
  attempt discarded, then made again, may announce the same one twice.
  `session.stats` is published again when the decision changes
  what is written: a flag, or an attempt taken back.
- `session.progress` counts in `done` the moves matching the scramble.
  The first half of a double move is `on_track`, `done` waiting for the
  second one. A `session.scramble` erases the progress of the former one,
  in the snapshot as on a screen.
- `time`, in `session.progress`, is the nanoseconds from the first move
  of the scramble to its last one, and `qtm` the quarter turns made
  meanwhile: every move counts, a mistake corrected and a false start
  undone included, but no rotation. Both are only there once the scramble
  is `complete`, and absent when no time went by: a cube already
  scrambled, or a single move.
- `race`, in `session.info`, has the `scramble` of every attempt, the
  `label` of the reference, empty for a daily, and `time`, the one to
  beat, `null` when nothing was timed yet.
- `splits`, in `session.scramble`, is there when the time to beat has its
  moves: one list per group of steps, of nanoseconds since the start.
  The steps of one group, the pairs of a F2L, are done in any order, so
  they are raced by rank: `ghost`, in `session.step`, is the time the
  ghost did as many steps at, `null` without one.
- `pool`, in `session.info`, counts `cases`, the ones the session goes
  through, `matching`, before `oldest`, `slowest` or `random`, and
  `total`, all those of the step.
- `case`, in `session.scramble`, has `code`, `name`, `family`,
  `solution`, the turn of the last layer it needs included, and
  `attempt`, its rank among the times of the case. `card` is the FSRS
  card before the attempt, as it is stored, `null` without one. `focus`
  has the `name` and the `detail` of what the schedule is about, and is
  only there when there is a schedule.
- `rating`, in `session.result`, is what the attempt deserves: `name`,
  `applied`, false when it is only a proposal waiting for the player,
  `card`, the one it makes, and `breakdown`, the figures it comes from,
  `null` for a failure. It is absent when nothing can be said.
- The `session.stats` of a `train` are those of the case under way, with
  `peak_ratio`, the last `ao5` over the best `ao12`, `null` without
  enough times, and `trend`, what it means: `up`, `flat`, `down`, or
  empty. A record has the scope `case`.
- `drill`, in `session.info`, has the `algorithm` as it is executed, and
  its length, `htm` and `qtm`.
- `index`, in `session.step`, is the rank of the step from 0, in the order
  they are done.
- `session.end` ends one session. The connection stays, and so do the
  other sessions.

#### What is written down: `session.solve`, `session.train`, `session.drill`

These three are what a client keeps, or counts. None of their fields may
be missing.

`session.solve`, for `solve`, `ghost` and `daily`:

| Field | Type | |
|---|---|---|
| `date`, `time`, `scramble`, `timer`, `device`, `moves`, … | | The solve as the session file spells it. `time` in nanoseconds, never corrected: the two seconds of a `+2` are the client's to add |
| `flag` | string | `""`, `"+2"` or `"DNF"`. **Always there**, even empty |
| `counter` | integer | Rank of the attempt in the session |
| `session` | string | Name of the session, the `name` of `session.info`. **For a daily, the day of its scramble, `YYYY-MM-DD`** |
| `cube_size` | integer | |
| `free_play` | boolean | Nothing is written when it is true |
| `steps` | array | The analysis, one object per step, `[]` when there is none |
| `routine` | boolean | Only there when true |

It is published once the attempt is settled, however it is: by a key, by
a gesture, or by the server when the session closes or its pilot is lost
in front of the decision. An attempt taken back publishes none.

It is read from the file again: what another client changed before the
decision, a flag or a comment, is in it. An attempt another client
deleted meanwhile publishes a `session.cancel` with the reason `deleted`
instead, whatever the decision was. `session.stats` follows either one
when the file changed.

A daily therefore reads, for whoever counts them: `src` is `daily`,
`session` is the day, `flag` is not `DNF`, and `free_play` is not true.
This is the whole of what `tt-polaris` looks at: the daily of a routine
counts as any other.

`session.train`, one per trained case kept:

| Field | Type | |
|---|---|---|
| `step`, `family`, `case`, `name` | string | |
| `algorithm` | string | The one executed |
| `time` | integer | Nanoseconds |
| `dnf` | boolean | |
| `counter` | integer | |
| `free_play` | boolean | |
| `rating` | string | Name of the FSRS rating given, `""` without one |
| `state` | string | Name of the state of the card, `""` without a card |
| `due` | number or `null` | Next review, epoch seconds |
| `card` | object or `null` | The whole card, as it is stored |

`session.drill`, one per repetition: `algorithm` (string), `htm`
(integer), `time` (nanoseconds), `tps` (number), `fluency` (integer, out
of 100, 0 when the repetition was typed rather than turned) and `counter`
(integer). A drill writes no file: this is the only trace it leaves. One
given up on a bad move publishes none.

### `daemon.*` — the daemon itself

Sent to every client, whatever its `topics`.

| Topic | `data` |
|---|---|
| `daemon.stopping` | `restart`: whether it comes back |
| `daemon.reloaded` | `changed` |

### `room.*` and `match.*` — the arena

Told to whoever is in the room and follows them, `arena.clock` and
`session.countdown` aside.

| Topic | | `data` |
|---|---|---|
| `arena.clock` | | `ping`. See [Telling the time](#telling-the-time) |
| `room.state` | ● | `room`, `name`, `phase` (`waiting`, `running`, `closed`), `host`, `rules`, `players`: `player`, `name`, `kind`, `role`, `ready`, `sid`, `away` |
| `room.result` | ● | `standings`, `reason` (`completed`, `abandoned`). The battle is over |
| `match.start` | ● | `match`, `number`, `total` |
| `match.state` | ● | `match`, `phase` (`scrambling`, `inspecting`, `solving`, `over`), `until`, `waiting` |
| `match.result` | | `match`, `player`, `time`, `flag`, `cause`, `verdict`, `reasons`, `ruling` |
| `match.end` | ● | `match`, `ranking`, `standings`, `solves`: the moves of everyone, with their dates |
| `match.ruling` | | `match`, `player`, `ruling`, `ranking`, `standings` |
| `session.countdown` | | `seconds`, `at`. Sent to the player alone |

- `player` is the first 16 digits of the SHA-256 of the key of a player,
  in hexadecimal. Two players may bear the same name, never the same
  `player`. A spectator is in `players` too, by its `role`.
- `away` is until when the seat of a lost player is kept, `null` for one
  who is there.
- `until` is when the phase ends if nothing ends it before, `null` when
  no limit runs. Like `away`, it is on the clock of `ts`, good enough for
  seconds counted down on a screen. `waiting` lists the players the phase
  waits for.
- `session.countdown` gives the GO on the clock of the player who
  receives it. `at` is `null` when it is put off. No snapshot has it, a
  new connection having another clock: it is sent again once that one is
  measured.
- `cause` is how the attempt ended: `solved`, `stopped` (by a key, on a
  cube the arena does not see solved), `not_scrambled`, `too_long`,
  `lost`, `left`. `time` is 0 for the last four.
- `ruling`, in `match.result`, is `null` as long as the host did not rule:
  it is there for the `results` of `room.join`, told again to whoever
  comes back.
- `match.ruling` gives the `ranking` of its match and the `standings` of its
  battle as they are from now on, and so do the snapshots that follow. The
  match may not be the last one, nor of the battle under way.
- `ranking` lists the players from the fastest, without the `DNF` nor the
  refused ones. `standings` is the battle so far, the first one first:
  `player`, `name`, `rank`, `average`, `best`, `wins`, `times`. An
  `average` is 0 for a DNF, `null` when there is [none yet](#who-wins).
  Someone who left is still in there, and no longer in `players`: hence
  the `name`.
- `solves` has, for each player, `player`, `at`, the GO on their clock,
  `facelets`, the state their cube started from, and `moves`: `move`,
  `clock`, `cube_timestamp`, `serial`, and `history`, true for one told
  after the fact. `at` and `moves` are absent without a start.

Each player has a session in the arena, of kind `match`, publishing the
same `session.*` events as at home, to the whole room. That is how an
opponent is followed: scrambling, solving, cross done. There is no
`session.stats`, `session.record` nor `session.solve`: the standings and
`match.end` say it all.

**The moves of a player are held back until everyone is done.** Every
player has the same scramble, and moves shown live would be a solution
given to whoever has not started. Of `cube.*`, only `cube.link` reaches
the others, in the snapshots too. `match.end` gives all the moves at
once, and any client can then check the results for itself.

## A battle

```
waiting ─► scrambling ─► inspecting ─► GO ─► solving ─► over ─► next match
 (ready)       ▲             │                            └─ after the last one ─► waiting
               └─ a move ────┘
```

A battle starts once **every player is ready**, two at least, bots
included. Then the matches follow one another without a key to press.

1. **Scrambling.** Everyone gets the scramble together. Once a first
   human is done, every player still scrambling uses up seconds of their
   own, `start_within` for the whole match. Without any left, it is a
   `DNF`, `not_scrambled`, and the others go on.
2. **Inspecting.** It starts for everyone at once, when all are
   scrambled: whoever scrambles fast does not inspect for longer.
3. **GO.** The time starts for everyone, reaction included.
4. **Solving.** The time stops when the cube is solved. Once a first
   human is done, the others have `finish_within` seconds. Whoever is
   late is a `DNF`, `too_long`.
5. **Over.** The moves are published, and the next match starts after
   `pause` seconds. A player who is not `ready` any more holds it, for
   120 seconds at most. This is worth one match: everyone is `ready` again
   when it starts.

**Bots start no limit**: they scramble in no time, and may be asked to be
as fast as one likes. `solve_within` bounds what nobody else does, the
scramble included.

After the last match comes `room.result`, and the room is `waiting`
again, nobody being ready: being ready once more is a return match.

### The states of a match

A match goes through the states of an [attempt](#the-attempt), with other
rules.

| | In a match |
|---|---|
| `scrambled` | Lasts until everyone is, even with a countdown |
| A move in `scrambled` or `inspecting` | Back to `scrambling`: `session.scramble` gives the way back to the same scramble. The countdown is put off for everyone, and goes on from where it was, 3 seconds at least. Only the one who turned uses up `start_within`, from where it was |
| `attempt.start`, `attempt.skip`, `attempt.settle`, `attempt.scrambled` | `not_allowed` |
| `attempt.stop` | On a cube the arena does not see solved, a `DNF`, `stopped`, whose `time` is the one of the last move. It is the way out when a move got lost on the radio: the host may accept it. `wrong_state` before a first move |
| Source lost or detached before the GO | `init`: the player is waited for, and their seconds run |
| Source lost or detached after the GO | `DNF`, `lost` |
| `saving` | Never. After `stop` comes `init`, until the next match |

### The GO

The arena sets it when the inspection starts, `countdown` seconds ahead,
and tells it to each player on the clock of that player. The network is
long done when it comes: a client shows the GO by itself, at that date,
and waits for nobody.

The time of a match is the `clock` of the last move minus `at`: the same
clock, as everywhere else. The arena compares it with its own.

A move dated before the GO that arrives before it is a false start. One
that arrives after it was on its way: it is kept, the time counting from
the GO. It is a head start all the same: dated more than half a second
before the GO, it is an [`arrival_drift`](#verdicts).

### Who wins

A match is won by its shortest time, a battle by its **best average**:

- from 5 matches on, the best and the worst times are left out, one of
  each, and a `DNF` is the worst. Two of them make the average a `DNF`;
- under 5, it is the plain mean, and one `DNF` makes it a `DNF`;
- before the last match, the same rule runs on the matches played. In a
  battle of 5 or more, there is no average before the third one: nothing
  would be left once the best and the worst are out;
- two equal averages, two `DNF`, or none yet, are parted by the best time;
- the matches won are shown, and decide nothing.

### Absences

**Nothing waits without a limit, and someone absent costs a match, never
the battle.**

- A player whose connection is lost keeps their seat for 120 seconds.
  Before the GO they are waited for as anyone late is. After it, the match
  is a `DNF`, `lost`.
- The same key joining again takes the seat back, at any time, with the
  whole state of the room. When the arena still believes in the former
  connection, that one is closed, `4409`.
- A cable pulled out is seen after 22 seconds at most, by the arena and
  by a client looking at its connection the same way.
- A client whose connection closes with neither `4403`, `4409` nor `4410`
  comes back by itself, as long as its seat may be kept. It stops at once
  when the machine of the arena refuses the connection, or shows another
  certificate: an arena that ended never comes back.
- Past the delay, or on a `room.leave`, the seat is given up: the matches
  left are `DNF`, `left`, for that player. With a single player left the
  battle ends, `abandoned`, its averages being those of the matches
  played. The match under way is one of them: whoever is left finishes it
  first.
- The host may remove someone, who would never be ready for instance. It
  is a `room.leave` they did not ask for: the seat is given up at once,
  and their connection closed, `4403`. If everyone left is ready, two
  players at least, what was waiting for them starts. Nobody is banned:
  they may join again, as a new player.
- When the host is gone, on purpose or past the delay, the human who has
  been there the longest becomes the host.
- Without any human left for 120 seconds, the room is `closed`, and the
  arena stops.

## Playing without cheating

### Identity

A player is a key (Ed25519), made once and kept by the client. No
account, no password.

```json
{"type": "hello", "v": 2, "client": {"name": "term-timer"},
 "identity": {"key": "MCowBQYDK2Vw…", "name": "Fantomas", "kind": "human"},
 "topics": ["room.", "match.", "session."]}

{"type": "challenge", "nonce": "u8Zk1f…"}

{"type": "proof", "signature": "m0Xv9a…"}
```

What is signed is `term-timer/2`, the `nonce` and the whole SHA-256 of
the certificate, in hexadecimal, one per line, the last one without an
end of line. With the fingerprint in
it, a dishonest arena cannot forward the challenge of another one and
play under your name. `kind` is `human` or `bot`, and is declared:
nothing proves it. `key` is the public key, DER in base64, and `name` has
1 to 24 characters. What a client says of itself is shown on the screen
of the others: an arena takes out of a name, and of the one of a cube,
whatever could drive a terminal, and passes on nothing else of the cube.

A source connected to an arena removes `mac_address` and `serial` from
`cube.hardware`: they identify a cube, and nobody there needs them.

### Verdicts

**A client never announces a time.** It sends dated moves, the arena
computes. Each result carries a verdict everyone sees.

| `verdict` | Meaning |
|---|---|
| `verified` | Every check passed |
| `suspect` | At least one of the `reasons` below. Ranked all the same, the host decides |
| `unverifiable` | Solved on the keyboard: nothing to check. Not given yet, a player needing a cube |
| `refused` | Impossible. Not ranked, unless the host accepts it |

The host may rule on a result that is `suspect`, `refused`, or `stopped`
by its player, and has a time, as long as the room is open. They may
change their mind, and the battle waits for nobody: a result is worth what
its verdict says until then. `accept` ranks it, with its
time, `refuse` makes it worth a `DNF`. Its verdict stays, and
`match.ruling` tells everyone, the ranking and the standings with it.

| `reasons` | Verdict | What is seen |
|---|---|---|
| `serial_gap` | `refused` | A move is missing from the counter of the cube, and no `cube.history` filled it |
| `clock_backwards` | `refused` | A `clock` smaller than the one before, the moves of `cube.history` left out |
| `late_batch` | `refused` | Moves dated more than 5 seconds apart, received together |
| `clock_drift` | `suspect` | The clock of the cube and the one of the client disagree by more than 2 %, and half a second |
| `arrival_drift` | `suspect` | The dates of the client and the arrivals disagree: a last move received more than a second after its date, or a move dated more than half a second before the GO |
| `regular_cadence` | `suspect` | A rhythm no hand has: the time between two moves varies by less than 30 % of its mean |
| `tps_out_of_range` | `suspect` | A speed no hand has: more than 20 quarter turns a second, over the whole solve |
| `solver_like` | `suspect` | 25 turns at most, and no cross on any side before the last 12 |

- Moves that do not solve the scramble need no check: the server follows
  the cube, and the time only stops by itself once it is solved.
- 2 % because the worst clock measured on a cube is wrong by 1.7 %. The
  other thresholds are set on some 1500 recorded solves of a single player,
  and may change: `python -m benchmarks.match_checks` measures them again.
  Honest solves must never come out as suspect.
- A move told by `cube.history` is dated when it is told, later than the
  ones that follow it. A cube recovering one also holds back those: they
  came up to 4.7 seconds late on the recorded solves, hence the 5 seconds.
- The last three look at a solved cube only, and at 15 moves at least: the
  end of a solve is a formula, turned fast and evenly.
- A bot is exempt from `regular_cadence`, `tps_out_of_range` and
  `solver_like`: it is shown as a bot, and is all that by nature.
- A move without a `cube_timestamp` is left out of `clock_drift`, never
  held against its player.
- Several moves reported by one notification share one `clock`: they
  arrive together because they are dated together, and are no
  `late_batch`.

**What this does not stop**: cubes sign nothing. A modified client
inventing a credible solve live, on three consistent clocks, passes.

## Evolution rules

1. Adding a topic, a command, an error code or a field breaks nobody.
   Ignoring what it does not know is an obligation of a client.
2. Renaming or removing one breaks everybody, and bumps `v`. In practice
   a new field is added next to the old one, which stays.
3. A server closes with `4426` on a version it does not speak.
