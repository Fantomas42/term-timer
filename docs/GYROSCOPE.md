# The gyroscope

A smart cube reports the faces you turn, not the way you hold it. With a
gyroscope, Term Timer also knows which face is above, which one is in front,
and when you rotate the whole cube.

- [What it gives you](#what-it-gives-you)
- [How the hold is found](#how-the-hold-is-found)
- [Reading the status bar](#reading-the-status-bar)
- [What counts as a rotation](#what-counts-as-a-rotation)
- [Settings](#settings)
- [Check your cube](#check-your-cube)
- [When something looks wrong](#when-something-looks-wrong)

Not every cube has one: see the
[features by driver](SMART_CUBES.md#features-by-driver). Without it everything
else works, the cube being supposed to stay in your usual hold.

## What it gives you

- **A faithful reconstruction.** Start a solve in any hold and rotate as you
  like: the moves are written the way you did them, rotations included.
- **The hold, at any time**, in the status bar.
- **Drills with rotations.** In `term-timer drill`, the rotations of an
  algorithm are expected like its other moves. A rotation left out, or one too
  many, ends the session like any wrong move.
- **Saving without the keyboard.** While Term Timer asks whether to keep a
  solve, turn the cube upside down and back within about a second: the solve is
  saved and the session goes on. The keys still work.
- **A cube moving on the screen.** `cube-cast`, one of the
  [clients](../README.md#watching-a-session-from-outside), turns its 3D cube
  along with yours.

## How the hold is found

A hold is named by two faces, the one above then the one in front: `DF` is
yellow above and green in front, on a cube with the usual colors.

- **The face above** is measured: the cube senses gravity, so it knows which way
  is down.
- **The face in front** cannot be measured. It is supposed to be the one of
  your usual hold, `orientation` in the `[cube]` section of the configuration,
  until a scramble proves it: once you have applied its first moves as shown,
  on two different axes, the front is known.

So apply the scramble in your usual hold. After that, turn the cube as you want.
The front is checked again at each scramble.

A drill has no scramble, so nothing proves the front there: start it in your
usual hold.

## Reading the status bar

| Shown | Meaning |
|---|---|
| `gyro` | The gyroscope is on, and has not told the hold yet |
| `gyro DF?` | Held in `DF`, the front being only supposed |
| `gyro DF` | Held in `DF`, your usual hold |
| `gyro ▲ UR` | Held in `UR`, which is not your usual hold |

`▲` is not an error, rotating is part of solving. It reminds you that a
scramble is read from your usual hold.

## What counts as a rotation

Everything you do during a solve is recorded, but the count of rotations, the
one used by the score and the Doctor, only keeps those **done between two moves
and which last**:

- Turning the cube during the inspection does not count: the solve simply opens
  in the hold you chose.
- Turning it to look, then back, does not count.
- Putting it down after the last move does not count.
- A slice or a wide move is one move, not a rotation.
- A half turn, `y2`, counts for one.

## Settings

The gyroscope is on by default. In the configuration file, which
`term-timer config` also edits:

```toml
[bluetooth]
use_gyroscope = true        # for every cube
rotation_threshold = 60.0

[bluetooth.cubes.weilong]
name = "MoYu WeiLong v10 AI"
address = "11:22:33:44:55:77"
use_gyroscope = false       # this cube alone
```

- **`-g` reverses the setting of `[bluetooth]`** for one session. It turns the
  gyroscope off when `use_gyroscope` is `true`, and on when it is `false`.
  `--help` tells which one applies to you. It wins over the setting of the cube,
  so a cube alone in being off is turned back on in the configuration, not by
  `-g`. In `term-timer detail`, `-g` is another option: it leaves the rotations
  out of the analysis.
- **`rotation_threshold`** is how far the cube must turn from its hold, in
  degrees, before it is in another one. Raise it if tilting the cube is taken
  for a rotation. Under 54 it changes nothing more.

## Check your cube

Close your Term Timer session, then run:

```bash
bt-info
```

Each change of hold is told on a line such as
`Hold: UF, U above and F in front (usual one: DF)`. Put each face above in
turn: the one told must always be the right one. The front is only supposed
here, there being no scramble.

## When something looks wrong

- **No `gyro` in the status bar**: the cube has no gyroscope, or it is off. Look
  at the setting of the cube, then at the one of `[bluetooth]`, and check that
  you did not turn it off with `-g`.
- **The front is wrong**: apply the next scramble in your usual hold, it is
  corrected on the way. Check also that `orientation` is really your usual hold.
- **The face above is wrong**: the axes of the cube may not be the expected
  ones. They were checked on GAN Gen2 and on the GAN i4, and are assumed on the
  MoYu.
- **A fast rotation is missed**: some cubes tell their hold only a few times per
  second, [eleven on the GAN i4](SMART_CUBES.md#measured-on-real-cubes). A turn
  and back faster than that may not be seen.
